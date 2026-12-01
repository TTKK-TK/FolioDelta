import copy
import hashlib
import io
from pathlib import Path
import unittest
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from foliodelta.compare import compare_documents
from foliodelta.ooxml import read_docx
from foliodelta.review_docx import MAX_ROWS, render_review_docx

ROOT = Path(__file__).resolve().parents[1]
NS = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
W = "{" + NS["w"] + "}"


def model(before="before.docx", after="after.docx", equal=True):
    return compare_documents(
        read_docx(ROOT / "examples" / before), read_docx(ROOT / "examples" / after), include_equal=equal
    )


def body(data):
    with ZipFile(io.BytesIO(data)) as package:
        return ET.fromstring(package.read("word/document.xml"))


def text(data):
    return "".join(node.text or "" for node in body(data).findall(".//w:t", NS))


class WordReviewTests(unittest.TestCase):
    def test_original_files_model_and_report_reproduce(self):
        files = [ROOT / "examples" / filename for filename in ("before.docx", "after.docx")]
        hashes = [hashlib.sha256(p.read_bytes()).hexdigest() for p in files]
        report = model()
        snapshot = copy.deepcopy(report)
        params = {"before_name": "before.docx", "after_name": "after.docx"}
        packet = render_review_docx(report, **params)
        self.assertEqual(packet, (ROOT / "examples" / "review.docx").read_bytes())
        self.assertEqual(packet, render_review_docx(model(equal=False), **params))
        self.assertEqual(snapshot, report)
        self.assertEqual(hashes, [hashlib.sha256(p.read_bytes()).hexdigest() for p in files])
        self.assertIn("body", read_docx(packet)["stories"])

    def test_package_has_required_parts_native_outline_and_no_source_parts(self):
        data = render_review_docx(model())
        with ZipFile(io.BytesIO(data)) as package:
            self.assertIsNone(package.testzip())
            self.assertEqual(set(package.namelist()), {
                "[Content_Types].xml", "_rels/.rels", "word/document.xml", "word/styles.xml",
                "word/footer1.xml", "word/_rels/document.xml.rels",
            })
            for name in package.namelist():
                root = ET.fromstring(package.read(name))
                for relationship in root:
                    self.assertNotEqual(relationship.get("TargetMode"), "External")
            styles = ET.fromstring(package.read("word/styles.xml"))
            for key, level in (("Heading1", "0"), ("Heading2", "1")):
                outline = styles.find(f".//w:style[@w:styleId='{key}']/w:pPr/w:outlineLvl", NS)
                self.assertEqual(outline.get(W + "val"), level)
            footer = ET.fromstring(package.read("word/footer1.xml"))
            self.assertEqual(footer.find(".//w:fldSimple", NS).get(W + "instr").strip(), "PAGE")
        doc = body(data)
        self.assertEqual(len(doc.findall(".//w:pStyle[@w:val='Heading2']", NS)), 13)
        self.assertIsNotNone(doc.find(".//w:strike", NS))
        self.assertIsNotNone(doc.find(".//w:u", NS))
        for tag in ("ins", "del", "commentRangeStart", "object", "drawing"):
            self.assertIsNone(doc.find(".//w:" + tag, NS))

    def test_figures_and_formula_include_full_fingerprints(self):
        formula = model(equal=False)
        figures = model("figures/figure-before.docx", "figures/figure-after.docx", equal=False)
        for comparison, field, kind in ((formula, "fingerprint", "math"), (figures, "sha256", "figure")):
            contents = text(render_review_docx(comparison))
            fingerprints = {token[field] for row in comparison["rows"] for side in ("before", "after")
                            for token in (row.get(side) or {}).get("tokens", []) if token["type"] == kind}
            self.assertGreaterEqual(len(fingerprints), 2)
            for identity in fingerprints:
                self.assertEqual(len(identity), 64)
                self.assertIn(identity, contents)
        contents = text(render_review_docx(figures))
        for expected in ("图片文件已换", "替代文字", "采样计数", "image/png", "1828800 × 914400 EMU", "复核组"):
            self.assertIn(expected, contents)

    def test_bounds_keep_first_difference_and_disclose_skipped_rows(self):
        comparison = model(equal=False)
        row = next(r for r in comparison["rows"] if r["text_changed"] and r["before"] and r["after"])
        for side in ("before", "after"):
            row[side]["text"] = "x" * 2600 + "🌊changed" + "y" * 1300
            row["highlights"][side] = [[2600, 2608]]
        comparison["rows"] = [row] * (MAX_ROWS + 5)
        comparison["summary"] = dict(added=0, removed=0, modified=len(comparison["rows"]), moved=0, equal=0)
        data = render_review_docx(comparison, before_name="C:/private/location/a.docx")
        contents = text(data)
        self.assertIn("🌊changed", contents)
        self.assertIn("前略", contents)
        self.assertIn("后略", contents)
        self.assertNotIn("private/location", contents)
        self.assertIn("另有 5 条未展开", contents)
        self.assertLess(len(data), 2300000)

    def test_no_changes_and_xml_escape_or_control_characters(self):
        comparison = model("before.docx", "before.docx")
        packet = render_review_docx(comparison, before_name="a<&\x00.docx")
        self.assertIn("a<&�.docx", text(packet))
        self.assertIn("没有检测到内容改动", text(packet))
        self.assertNotIn("\x00", text(packet))

    def test_detail_and_byte_budgets_report_each_omission(self):
        comparison = model("figures/figure-before.docx", "figures/figure-after.docx", equal=False)
        row = comparison["rows"][0]
        for side in ("before", "after"):
            image = next(t for t in row[side]["tokens"] if t["type"] == "figure")
            image["alt"] = "&" * 800
            row[side]["tokens"] = [image] * 10
        comparison["rows"] = [row] * 230
        comparison["summary"]["modified"] = 230
        comparison["diagnostics"]["before"] = [{"code": "example", "message": "test"}] * 23
        packet = render_review_docx(comparison)
        content = text(packet)
        self.assertIn("另有 4 个公式、图片或结构标记", content)
        self.assertIn("另有", content)
        self.assertIn("条未展开", content)
        self.assertIn("其余 3 条提示", content)
        self.assertLess(len(packet), 2300000)


if __name__ == "__main__":
    unittest.main()
