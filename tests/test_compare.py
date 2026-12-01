import json
from pathlib import Path
import random
import unittest

from foliodelta.compare import compare_documents


def block(kind, locator, text="", style="", tokens=None):
    if tokens is None:
        tokens = [{"type": "text", "value": text}] if text else []
    return dict(kind=kind, locator=locator, text=text, style=style, tokens=tokens)


def paragraphs(*texts):
    return [block("paragraph", f"p[{i}]", text) for i, text in enumerate(texts, 1)]


def document(body, **stories):
    return {"stories": {"body": body, **stories}, "revision_view": "accepted", "diagnostics": []}


def table(rows, prefix="tbl[1]"):
    out = [block("table", prefix)]
    for i, cells in enumerate(rows, 1):
        row = f"{prefix}/tr[{i}]"
        out.append(block("row", row))
        for j, text in enumerate(cells, 1):
            cell = f"{row}/tc[{j}]"
            out.extend([block("cell", cell), block("paragraph", cell + "/p[1]", text)])
    return out


class ComparisonTests(unittest.TestCase):
    def test_middle_table_insertion_preserves_multicolumn_row_identity(self):
        before = document(table([["station", "time"], ["东门", "10"], ["西门", "20"]]))
        after = document(table([["station", "time"], ["南门", "15"], ["东门", "10"], ["西门", "20"]]))
        result = compare_documents(before, after, include_equal=True)
        self.assertEqual(result["summary"], {"added": 5, "removed": 0, "modified": 0, "moved": 0, "equal": 16})
        for row in result["rows"]:
            if row["change"] == "added":
                self.assertTrue(row["after"]["locator"].startswith("tbl[1]/tr[2]"))
        matched = next(r for r in result["rows"] if r["before"] and r["before"]["text"] == "西门")
        self.assertEqual(matched["before"]["locator"], "tbl[1]/tr[3]/tc[1]/p[1]")
        self.assertEqual(matched["after"]["locator"], "tbl[1]/tr[4]/tc[1]/p[1]")

    def test_nested_table_row_edit_keeps_surrounding_cell_context(self):
        outer = table([["outer A", "outer B"]])
        nested = "tbl[1]/tr[1]/tc[1]/tbl[1]"
        before = document(outer[:4] + table([["one"], ["two"]], nested) + outer[4:])
        after = document(outer[:4] + table([["zero"], ["one"], ["two revised"]], nested) + outer[4:])
        result = compare_documents(before, after)
        changed = [r for r in result["rows"] if r["change"] == "modified"]
        self.assertEqual(len(changed), 1)
        self.assertEqual(changed[0]["before"]["locator"], nested + "/tr[2]/tc[1]/p[1]")
        self.assertEqual(changed[0]["after"]["locator"], nested + "/tr[3]/tc[1]/p[1]")
        self.assertFalse(any((r["after"] or r["before"])["text"] in ("outer A", "outer B") for r in result["rows"]))

    def test_same_visible_equation_changed_structure_and_unchanged_split_runs(self):
        def make(fingerprint, start):
            return block("paragraph", "p[1]", "".join(start) + "a/b", "Body", [
                *({"type": "text", "value": s} for s in start),
                {"type": "math", "text": "a/b", "fingerprint": fingerprint},
            ])
        a = document([make("fraction", ["é"])])
        equivalent = document([make("fraction", ["e", "\u0301"])])
        self.assertFalse(compare_documents(a, equivalent)["rows"])
        b = document([make("flat-slash", ["é"])])
        row, = compare_documents(a, b)["rows"]
        self.assertEqual(row["changes"], ["math"])
        self.assertFalse(row["text_changed"])
        self.assertTrue(row["math_changed"])
        self.assertEqual(row["highlights"], {"before": [], "after": [], "truncated": False})

    def test_style_placement_and_cell_geometry_are_distinguished(self):
        t = {"type": "text", "value": "x"}
        m = {"type": "math", "text": "x", "fingerprint": "x"}
        a = document([block("paragraph", "p[1]", "xx", "Normal", [m, t])])
        b = document([block("paragraph", "p[1]", "xx", "Heading1", [t, m])])
        row, = compare_documents(a, b)["rows"]
        self.assertEqual(row["changes"], ["style", "math"])
        a = document(table([["same"]]))
        b = document(table([["same"]]))
        b["stories"]["body"][2]["tokens"] = [{"type": "gridSpan", "columns": "2"}]
        row, = compare_documents(a, b)["rows"]
        self.assertEqual((row["kind"], row["changes"]), ("cell", ["structure"]))

    def test_move_crosses_multiple_anchors_and_insertions_alone_do_not_move_text(self):
        a = document(paragraphs("start", "moved", "B", "C", "end"))
        b = document(paragraphs("new", "start", "B", "C", "moved", "end"))
        result = compare_documents(a, b)
        self.assertEqual(result["summary"]["moved"], 1)
        row = next(r for r in result["rows"] if r["change"] == "moved")
        self.assertEqual((row["before"]["locator"], row["after"]["locator"]), ("p[2]", "p[5]"))
        self.assertFalse(row["move_ambiguous"])
        self.assertFalse(row["changes"])
        self.assertEqual(result["summary"]["added"], 1)
        shifted = compare_documents(a, document(paragraphs("new", "start", "moved", "B", "C", "end")))
        self.assertEqual(shifted["summary"]["moved"], 0)
        self.assertEqual(shifted["summary"]["added"], 1)

    def test_adjacent_swap_and_repeated_paragraph_have_no_asserted_move(self):
        swap = compare_documents(document(paragraphs("first", "second")), document(paragraphs("second", "first")))
        self.assertEqual(swap["summary"]["moved"], 0)
        self.assertTrue(all(row["move_ambiguous"] for row in swap["rows"]))
        a = document(paragraphs("repeat", "A", "repeat", "B", "C"))
        b = document(paragraphs("A", "B", "C", "repeat", "repeat"))
        result = compare_documents(a, b)
        self.assertEqual(result["summary"]["moved"], 0)
        self.assertEqual(result["summary"]["added"], 2)
        self.assertEqual(result["summary"]["removed"], 2)
        self.assertTrue(all(row["move_ambiguous"] for row in result["rows"]))

    def test_header_body_and_footnote_remain_separate_and_json_order_is_stable(self):
        a = document(paragraphs("same words"), **{"header:s1:default": paragraphs("old title"), "footnote:1": []})
        b = document([], **{"header:s1:default": paragraphs("new title"), "footnote:1": paragraphs("same words")})
        b["revision_view"] = "original"
        a["diagnostics"].append({"code": "sample-note"})
        result = compare_documents(a, b)
        self.assertEqual(result["revision_views"], {"before": "accepted", "after": "original"})
        self.assertEqual(result["diagnostics"]["before"], [{"code": "sample-note"}])
        self.assertEqual([(r["story"], r["change"]) for r in result["rows"]],
                         [("body", "removed"), ("footnote:1", "added"), ("header:s1:default", "modified")])
        b["stories"] = dict(reversed(list(b["stories"].items())))
        self.assertEqual(json.dumps(result), json.dumps(compare_documents(a, b)))

    def test_character_ranges_refer_to_source_strings_and_long_replacements_are_bounded(self):
        a = document(paragraphs("🚲 北门 08:30", "prefix " + "a"*700 + " tail"))
        b = document(paragraphs("🚲 北门 09:30", "prefix " + "b"*700 + " tail"))
        one, two = compare_documents(a, b)["rows"]
        before = one["before"]["text"]
        first, last = one["highlights"]["before"][0]
        self.assertEqual(before[first:last], "8")
        self.assertFalse(one["highlights"]["truncated"])
        self.assertEqual(two["highlights"], {"before": [[7, 707]], "after": [[7, 707]], "truncated": True})

    def test_anchor_poor_large_gap_has_a_bounded_fallback_with_diagnostics(self):
        a = document(paragraphs(*(f"row {i:04d} before" for i in range(400))))
        b = document(paragraphs(*(f"row {i:04d} after" for i in range(400))))
        result = compare_documents(a, b)
        self.assertEqual(result["summary"]["modified"], 400)
        self.assertEqual(result["diagnostics"]["comparison"][0]["code"], "bounded-alignment")

    def test_every_source_and_target_block_is_accounted_for_once_under_random_reordering(self):
        rng = random.Random(626)
        for _ in range(100):
            left = [rng.choice(("same", "same", "A", "B", "C", "D", "E", "F")) for _ in range(18)]
            right = list(left)
            rng.shuffle(right)
            right[3:5] = ["replacement", "new", "extra"]
            a, b = document(paragraphs(*left)), document(paragraphs(*right))
            report = compare_documents(a, b, include_equal=True)
            for side, doc in (("before", a), ("after", b)):
                seen = [r[side]["locator"] for r in report["rows"] if r[side] is not None]
                self.assertEqual(sorted(seen), sorted(p["locator"] for p in doc["stories"]["body"]))

    def test_packaged_examples_include_an_independent_table_edit_move_and_equation(self):
        from foliodelta.ooxml import read_docx
        sample = Path(__file__).resolve().parents[1] / "examples"
        a, b = (read_docx(sample / filename) for filename in ("before.docx", "after.docx"))
        result = compare_documents(a, b)
        moves = [r for r in result["rows"] if r["change"] == "moved"]
        self.assertEqual([r["after"]["text"] for r in moves], ["记录时给每个观察点拍一张全景照。"])
        self.assertTrue(any(r["math_changed"] for r in result["rows"]))
        self.assertTrue(any(r["kind"] == "row" and r["change"] == "added" for r in result["rows"]))


if __name__ == "__main__":
    unittest.main()
