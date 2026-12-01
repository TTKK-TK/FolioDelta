import base64
import hashlib
import re
import unittest
from html.parser import HTMLParser

from foliodelta.report import render_html


def part(text, locator="p[1]", style="", tokens=None):
    return {"kind": "paragraph", "text": text, "style": style, "locator": locator, "tokens": tokens or []}


def sample_report():
    math_a = [{"type": "math", "text": "x+y", "fingerprint": "aa" * 32}]
    math_b = [{"type": "math", "text": "x+y", "fingerprint": "bb" * 32}]
    rows = [
        {"story": "正文", "kind": "paragraph", "change": "modified",
         "before": part("片段🌊旧稿 & 海风"), "after": part("片段🌊新稿 & 海风"), "changes": ["text"],
         "highlights": {"before": [[3, 4]], "after": [[3, 4]], "truncated": False}},
        {"story": "正文", "kind": "paragraph", "change": "modified",
         "before": part("x+y", "p[2]", "Formula", math_a), "after": part("x+y", "p[2]", "Equation", math_b),
         "changes": ["style", "math"], "highlights": {}},
        {"story": "表 1", "kind": "paragraph", "change": "moved", "move_ambiguous": True,
         "before": part("测量条件", "tbl[1]/tr[1]/tc[2]/p[1]"), "after": part("测量条件", "p[4]")},
        {"story": "正文", "kind": "paragraph", "change": "removed", "before": part("旧的附注", "p[5]"), "after": None},
        {"story": "正文", "kind": "paragraph", "change": "added", "before": None, "after": part("新增附注", "p[5]")},
        {"story": "页眉", "kind": "paragraph", "change": "equal", "before": part("实验记录"), "after": part("实验记录")},
    ]
    return {"format": "foliodelta-comparison", "version": 1, "revision_views": {"before": "original", "after": "accepted"},
            "rows": rows, "summary": {"added": 1, "removed": 1, "modified": 2, "moved": 1, "equal": 1},
            "diagnostics": {"before": [{"code": "sample-note", "story": "正文", "locator": "p[3]", "message": "演示提示"}],
                            "after": [], "comparison": []}}


class Parsed(HTMLParser):
    def __init__(self, document):
        super().__init__(convert_charrefs=True)
        self.elements = []
        self.text = []
        self.feed(document)
        self.close()

    def handle_starttag(self, tag, attrs):
        self.elements.append((tag, dict(attrs)))

    def handle_data(self, data):
        self.text.append(data)


class ReportTests(unittest.TestCase):
    def test_contains_detached_static_rows_text_math_style_and_move_locations(self):
        doc = render_html(sample_report(), before_name="before.docx", after_name="after.docx")
        markup = Parsed(doc)
        articles = [el for tag, el in markup.elements if tag == "article"]
        self.assertEqual([el["id"] for el in articles], [f"row-{i}" for i in range(1, 7)])
        self.assertTrue(all("hidden" not in el for el in articles))
        for expected in ["before.docx", "after.docx", "修订前的内容", "接受修订后的内容", "tbl[1]/tr[1]/tc[2]/p[1]",
                         "Formula", "Equation", "aa" * 32, "bb" * 32, "移动位置的对应关系", "演示提示", "此稿无对应内容"]:
            self.assertIn(expected, doc)
        self.assertIn("片段🌊<del>旧</del>稿 &amp; 海风", doc)
        self.assertIn("片段🌊<ins>新</ins>稿 &amp; 海风", doc)

    def test_controls_have_reachable_labels_and_safe_fixed_script_and_style_hashes(self):
        doc = render_html(sample_report())
        parsed = Parsed(doc)
        ids = [attrs["id"] for _, attrs in parsed.elements if "id" in attrs]
        self.assertEqual(len(ids), len(set(ids)))
        for control in ["print", "filter-kind", "filter-aspect", "search", "clear", "previous", "next", "count"]:
            self.assertIn(control, ids)
        for tag in ["script", "style"]:
            payload = re.findall(rf"<{tag}>(.*?)</{tag}>", doc, flags=re.S)
            self.assertEqual(len(payload), 1)
            fingerprint = base64.b64encode(hashlib.sha256(payload[0].encode("utf-8")).digest()).decode("ascii")
            self.assertIn(f"{tag}-src 'sha256-{fingerprint}'", doc)
        self.assertTrue(all(value.startswith("#") for _, attrs in parsed.elements for key, value in attrs.items()
                            if key in {"href", "src"}))

    def test_document_strings_remain_inert_across_filenames_locators_math_titles_and_diagnostics(self):
        hostile = '</script><img src="https://example.invalid/x" onerror="bad()">&'
        data = sample_report()
        row = data["rows"][1]
        row["story"] = row["kind"] = hostile
        for side in ("before", "after"):
            block = row[side]
            block.update(text=hostile, style=hostile, locator=hostile)
            block["tokens"][0].update(text=hostile, fingerprint=hostile)
        data["diagnostics"]["before"][0] = dict.fromkeys(["code", "story", "locator", "message"], hostile)
        doc = render_html(data, before_name=hostile, after_name=hostile, title=hostile)
        parsed = Parsed(doc)
        self.assertNotIn("<img", doc)
        self.assertIn(hostile, "".join(parsed.text))
        self.assertEqual(sum(tag == "script" for tag, _ in parsed.elements), 1)
        self.assertFalse(any(key.startswith("on") for _, attrs in parsed.elements for key in attrs))
        self.assertFalse(any(tag in {"img", "iframe", "link", "object"} for tag, _ in parsed.elements))
        self.assertNotIn(hostile, re.search(r"<script>(.*?)</script>", doc, re.S)[1])

    def test_highlights_clamp_merge_and_escape_before_html_but_after_unicode_slicing(self):
        data = sample_report()
        row = data["rows"][0]
        row["before"]["text"] = "a🐈<b>&z"
        row["highlights"]["before"] = [[2, 4], [3, 5], [4, 4], [-2, 1], [99, 100], ["2", 9], [True, 3]]
        row["highlights"]["truncated"] = True
        doc = render_html(data)
        self.assertIn("<del>a</del>🐈<del>&lt;b&gt;</del>&amp;z", doc)
        self.assertIn("逐字高亮已受限", doc)

    def test_empty_comparison_and_token_only_math_render_without_script(self):
        data = sample_report()
        data["rows"] = []; data["summary"] = {}; data["diagnostics"] = {}
        doc = render_html(data)
        self.assertRegex(doc, r'<p class="empty-result" id="empty" data-empty-message="[^"]+">')
        self.assertNotIn('class="difference ', doc)
        self.assertNotIn('class="diagnostics"', doc)
        data = sample_report()
        data["rows"][1]["before"]["text"] = ""
        self.assertIn('<div class="excerpt" dir="auto">x+y</div>', render_html(data))

    def test_omitted_unchanged_rows_and_structural_changes_are_identified(self):
        data = sample_report()
        data["rows"] = [dict(story="body", kind="cell", change="modified", structure_changed=True,
                             before={"kind": "cell", "locator": "tc[1]", "tokens": []},
                             after={"kind": "cell", "locator": "tc[1]", "tokens": [{"type":"gridSpan","columns":"2"}]})]
        data["summary"]["equal"] = 29
        doc = render_html(data)
        self.assertIn("另有 29 条相同内容未列入逐条对照", doc)
        self.assertNotIn('<option value="equal">', doc)
        self.assertIn("表格单元格结构", doc)
        self.assertIn("横跨列数 2", doc)

    def test_rejects_unrecognized_schema_or_row_kind(self):
        for value in [{}, {"format": "other", "version": 1, "rows": []},
                      {"format": "foliodelta-comparison", "version": 2, "rows": []}]:
            with self.assertRaises(ValueError):
                render_html(value)
        data = sample_report()
        data["rows"][0]["change"] = '<span onclick="x()">'
        with self.assertRaises(ValueError):
            render_html(data)
        data["rows"] = {}
        with self.assertRaises(TypeError):
            render_html(data)


if __name__ == "__main__":
    unittest.main()
