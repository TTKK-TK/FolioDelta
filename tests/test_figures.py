"""Word picture extraction and comparison against original generated fixtures."""

import hashlib
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.make_figure_examples import (
    PIC,
    chart_png,
    document,
    example_documents,
    picture,
    write_examples,
)

if __name__ == "__main__" and len(sys.argv) == 3 and sys.argv[1] == "--write-examples":
    write_examples(sys.argv[2])
    raise SystemExit(0)

from foliodelta import ooxml
from foliodelta.compare import compare_documents
from foliodelta.report import render_html


def figures(data, story="body"):
    return [
        token
        for block in ooxml.read_docx(data)["stories"][story]
        for token in block["tokens"]
        if token["type"] == "figure"
    ]


class FigureTests(unittest.TestCase):
    def test_replaced_embedded_png_and_alt_only_edit_leave_paragraph_text_unchanged(
        self,
    ):
        old, new = chart_png(), chart_png(33)
        a = document(picture(), {"word/media/chart.png": old})
        b = document(picture(), {"word/media/chart.png": new})
        c = document(
            picture(alt="Accessible description", title="New title"),
            {"word/media/chart.png": old},
        )
        ta, tb, tc = (figures(d)[0] for d in (a, b, c))
        self.assertEqual(
            ta,
            dict(
                type="figure",
                text="[图片]",
                sha256=hashlib.sha256(old).hexdigest(),
                content_type="image/png",
                alt="第二组为 25",
                title="两组观测",
                placement="inline",
                width_emu=1828800,
                height_emu=914400,
            ),
        )
        self.assertNotEqual(ta["sha256"], tb["sha256"])
        self.assertEqual(ta["sha256"], tc["sha256"])
        self.assertEqual({key for key in ta if ta[key] != tc[key]}, {"alt", "title"})
        self.assertEqual(
            {ooxml.read_docx(d)["stories"]["body"][0]["text"] for d in (a, b, c)},
            {"两组观测结果[图片]"},
        )

    def test_part_name_relationship_id_and_drawing_id_are_incidental(self):
        png = chart_png()
        a = document(picture(), {"word/media/chart.png": png})
        b = document(
            picture("rDifferent", object_id=99),
            {"art/renamed.bin": png},
            rels=[("rDifferent", "image", "../art/renamed.bin")],
            types={"bin": "application/octet-stream"},
            overrides={"art/renamed.bin": "image/png"},
        )
        self.assertEqual(figures(a), figures(b))
        text = json.dumps(ooxml.read_docx(b), ensure_ascii=False)
        for private in (
            "renamed.bin",
            "rDifferent",
            "Drawing 99",
            "base64",
            "89504e47",
        ):
            self.assertNotIn(private, text)

    def test_header_uses_its_own_relationships_and_anchor_dimensions(self):
        first, second = chart_png(), chart_png(14)
        data = document(
            picture(),
            {"word/media/chart.png": first, "art/other.png": second},
            header=(
                picture(
                    floating=True,
                    size=("609600", "304800"),
                    alt=None,
                    inner_alt="Header chart",
                ),
                [("image1", "image", "../art/other.png")],
            ),
        )
        token = figures(data, "header:s1:default")[0]
        self.assertEqual(
            (token["placement"], token["width_emu"], token["height_emu"], token["alt"]),
            ("anchor", 609600, 304800, "Header chart"),
        )
        self.assertEqual(token["sha256"], hashlib.sha256(second).hexdigest())
        self.assertNotEqual(token["sha256"], figures(data)[0]["sha256"])
        self.assertIn(
            "figure-anchor-layout",
            [d["code"] for d in ooxml.read_docx(data)["diagnostics"]],
        )

    def test_revision_view_only_opens_visible_picture(self):
        old, new = chart_png(), chart_png(9)
        data = document(
            "<w:del>" + picture() + "</w:del><w:ins>" + picture("new") + "</w:ins>",
            {"word/media/chart.png": old, "word/media/new.png": new},
            rels=[
                ("image1", "image", "media/chart.png"),
                ("new", "image", "media/new.png"),
            ],
        )
        for view, expected in [("accepted", new), ("original", old)]:
            tokens = ooxml.read_docx(data, revision_view=view)["stories"]["body"][0][
                "tokens"
            ]
            self.assertEqual(
                [t["sha256"] for t in tokens if t["type"] == "figure"],
                [hashlib.sha256(expected).hexdigest()],
            )

    def test_orphans_are_not_hashed_and_reused_image_is_charged_once(self):
        png = chart_png()
        data = document(
            picture() + picture("alias", alt="Repeated"),
            {
                "word/media/chart.png": png,
                "word/media/unreferenced.png": b"ignored" * 8192,
            },
            rels=[
                ("image1", "image", "media/chart.png"),
                ("alias", "image", "./media/chart.png"),
            ],
        )
        with (
            patch.object(ooxml, "MAX_TOTAL_IMAGES", len(png)),
            patch.object(ooxml, "MAX_UNIQUE_IMAGES", 1),
        ):
            tokens = figures(data)
        self.assertEqual(len(tokens), 2)
        self.assertEqual(tokens[0]["sha256"], tokens[1]["sha256"])
        self.assertNotEqual(tokens[0]["alt"], tokens[1]["alt"])

    def test_unique_and_byte_limits_apply_to_referenced_rasters(self):
        png = chart_png()
        d = document(
            picture() + picture("second"),
            {"word/media/chart.png": png, "word/media/s.png": png},
            rels=[
                ("image1", "image", "media/chart.png"),
                ("second", "image", "media/s.png"),
            ],
        )
        for constant, limit in [
            ("MAX_UNIQUE_IMAGES", 1),
            ("MAX_IMAGE_PART", len(png) - 1),
            ("MAX_TOTAL_IMAGES", len(png)),
        ]:
            with (
                self.subTest(constant=constant),
                patch.object(ooxml, constant, limit),
                self.assertRaises(ooxml.DocxError),
            ):
                ooxml.read_docx(d)

    def test_external_missing_vector_and_mislabeled_images_have_specific_diagnostics(
        self,
    ):
        samples = [
            (
                document(
                    picture(),
                    {},
                    rels=[("image1", "image", "https://example.invalid/private", True)],
                ),
                "external-figure",
            ),
            (document(picture(), {}, rels=[]), "invalid-figure-relationship"),
            (document(picture(), {}), "unavailable-figure-part"),
            (
                document(picture(), {"word/media/chart.png": b"x"}, types={}),
                "missing-figure-content-type",
            ),
            (
                document(
                    picture(),
                    {"word/media/chart.png": b"<svg/>"},
                    types={"png": "image/svg+xml"},
                ),
                "unsupported-figure-content-type",
            ),
            (
                document(picture(), {"word/media/chart.png": b"not an image"}),
                "figure-signature-mismatch",
            ),
            (document(picture(None, link="external"), {}, rels=[]), "linked-figure"),
            (
                document(picture().replace(f'uri="{PIC}"', 'uri="unknown:chart"'), {}),
                "unsupported-drawing-graphic",
            ),
        ]
        for data, code in samples:
            with self.subTest(code=code):
                result = ooxml.read_docx(data)
                self.assertIn(code, [d["code"] for d in result["diagnostics"]])
                self.assertFalse(figures(data))
                self.assertNotIn("example.invalid", json.dumps(result))

    def test_missing_extent_and_fallback_artwork_are_reported(self):
        svg_blip = '<svg:svgBlip xmlns:svg="http://schemas.microsoft.com/office/drawing/2016/SVG/main" r:embed="vector"/>'
        p = picture(size=None, link="linked").replace(
            "/><a:stretch>",
            '><a:extLst><a:ext uri="alternate">'
            + svg_blip
            + "</a:ext></a:extLst></a:blip><a:stretch>",
        )
        data = document(p, {"word/media/chart.png": chart_png()})
        token = figures(data)[0]
        self.assertIsNone(token["width_emu"])
        self.assertIsNone(token["height_emu"])
        self.assertTrue(
            {"linked-figure", "unknown-figure-extent", "figure-rendering-not-compared"}
            <= {d["code"] for d in ooxml.read_docx(data)["diagnostics"]}
        )

    def test_public_fixture_reports_both_replacement_and_description_only(self):
        docs = {
            name: ooxml.read_docx(data) for name, data in example_documents().items()
        }
        baseline = docs["figure-before.docx"]
        report = compare_documents(baseline, docs["figure-after.docx"])
        self.assertEqual(
            report["summary"],
            {"modified": 2, "added": 0, "removed": 0, "moved": 0, "equal": 0},
        )
        self.assertTrue(
            all(
                row["changes"] == ["figure"] and row["figure_changed"]
                for row in report["rows"]
            )
        )
        self.assertEqual(
            [row["figure_fields"] for row in report["rows"]],
            [["sha256", "alt"], ["alt"]],
        )
        self.assertTrue(
            all(
                not row["text_changed"] and not row["structure_changed"]
                for row in report["rows"]
            )
        )
        alt_report = compare_documents(baseline, docs["figure-alt-only.docx"])
        self.assertEqual(
            (alt_report["summary"]["modified"], alt_report["summary"]["equal"]), (1, 1)
        )
        html = render_html(report)
        self.assertIn('<option value="figure">图片</option>', html)
        self.assertIn("图片文件已换", html)
        self.assertIn("只改图片替代文字", html)
        self.assertEqual(html.count('data-aspects="figure"'), 2)
        self.assertEqual(html.count('class="figure-record"'), 4)
        self.assertIn("复核组中绿色柱为 16，橙色柱为 25。", html)
        self.assertNotIn("data:image/", html)
        self.assertNotIn("<img", html)
        self.assertIn("914400 EMU", html)

    def test_size_title_and_added_or_removed_images_are_flagged_as_figures(self):
        media = {"word/media/chart.png": chart_png()}
        doc = lambda placement: ooxml.read_docx(document(placement, media))
        first = doc(picture())
        for changed in [
            picture(size=("914400", "914400")),
            picture(title="改动标题"),
            picture(floating=True),
        ]:
            (row,) = compare_documents(first, doc(changed))["rows"]
            self.assertEqual(row["changes"], ["figure"])
        for before, after in [(first, doc("")), (doc(""), first)]:
            (row,) = compare_documents(before, after)["rows"]
            self.assertEqual(row["changes"], ["figure"])
            self.assertFalse(row["text_changed"])
        empty = {"revision_view": "accepted", "stories": {"body": []}}
        for before, after in [(first, empty), (empty, first)]:
            (row,) = compare_documents(before, after)["rows"]
            self.assertTrue(row["figure_changed"])
            self.assertIn(
                'class="figure-record"', render_html(compare_documents(before, after))
            )

    def test_hostile_author_text_is_escaped_and_never_an_image_url(self):
        media = {"word/media/chart.png": chart_png()}
        before = ooxml.read_docx(document(picture(), media))
        after = ooxml.read_docx(
            document(
                picture(alt='<img src=x onerror="alert(1)">', title="</script>"), media
            )
        )
        html = render_html(compare_documents(before, after))
        self.assertIn("&lt;img src=x onerror=&quot;alert(1)&quot;&gt;", html)
        self.assertIn("&lt;/script&gt;", html)
        self.assertNotIn("<img", html)

    def test_picture_moving_between_same_words_is_not_mistaken_for_no_change(self):
        media = {"word/media/chart.png": chart_png()}
        word = "<w:r><w:t>字</w:t></w:r>"
        before = ooxml.read_docx(
            document("", media, paragraphs=[word + picture() + word])
        )
        after = ooxml.read_docx(
            document("", media, paragraphs=[word + word + picture()])
        )
        (row,) = compare_documents(before, after)["rows"]
        self.assertEqual(row["changes"], ["figure"])
        self.assertEqual(row["figure_fields"], ["position"])


if __name__ == "__main__":
    unittest.main()
