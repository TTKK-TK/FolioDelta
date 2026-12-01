import io
from html.parser import HTMLParser
from pathlib import Path
import unittest
from xml.etree import ElementTree as ET
from xml.sax.saxutils import quoteattr
from zipfile import ZipFile

from foliodelta.compare import compare_documents
from foliodelta.links import records
from foliodelta.ooxml import read_docx
from foliodelta.report import render_html
from foliodelta.review_docx import render_review_docx
from test_ooxml import NS, W, doc, rels, rt

ROOT = Path(__file__).resolve().parents[1]


def tagged(label, rid=None, anchor=None, extra=""):
    ident = " r:id=" + quoteattr(rid) if rid else ""
    dest = " w:anchor=" + quoteattr(anchor) if anchor else ""
    return f"<w:hyperlink{ident}{dest}{extra}>" + rt(label) + "</w:hyperlink>"


def fixture(inner, name="link", target="https://sample.example.invalid/"):
    return doc("<w:p>" + inner + "</w:p>", [(name, "hyperlink", target, True)])


def compare(a, b, **kwargs):
    return compare_documents(read_docx(a), read_docx(b), include_equal=True, **kwargs)


class AnchorAudit(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.urls = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        for key, value in attrs:
            if key in ("href", "src", "action", "poster"):
                self.urls.append(value)


class LinkTests(unittest.TestCase):
    def test_public_examples_scoped_records_and_renumbering(self):
        base = ROOT / "examples" / "links"
        report = compare(base / "links-before.docx", base / "links-after.docx")
        self.assertEqual(report["summary"], {"added": 0, "removed": 0, "modified": 4, "moved": 0, "equal": 4})
        changed = [r for r in report["rows"] if r["link_changed"]]
        self.assertEqual(len(changed), 4)
        self.assertEqual(sum(r["text_changed"] for r in changed), 1)
        self.assertFalse(any(r["structure_changed"] for r in changed))
        external, bookmark, label, header = changed
        self.assertEqual(external["link_details"]["after"][0]["label"], "下载观测表")
        self.assertIn("v2?sheet=A&unit=cm", external["link_details"]["after"][0]["destination"])
        self.assertEqual(bookmark["link_details"]["after"][0]["destination"], "#PierEast")
        self.assertEqual(label["link_fields"], ["label"])
        self.assertTrue(header["story"].startswith("header:"))
        self.assertEqual(header["link_details"]["before"][0]["destination"], "https://header.example.invalid/desk")
        stable = next(r for r in report["rows"] if (r["before"] or {}).get("locator") == "p[4]")
        self.assertFalse(stable["link_changed"])

    def test_same_target_encodings_and_split_caption(self):
        url = "https://notes.example.invalid/read"
        a = fixture(tagged("é", "first", "section"), "first", url)
        b = fixture('<w:hyperlink r:id="second">' + rt("é") + '</w:hyperlink>', "second", url + "#section")
        self.assertEqual(compare(a, b)["rows"][0]["change"], "equal")
        c = fixture(tagged("ab", "a"), "a", url)
        d = fixture('<w:hyperlink r:id="b">' + rt("a") + rt("b") + "</w:hyperlink>", "b", url)
        self.assertEqual(compare(c, d)["rows"][0]["change"], "equal")

    def test_same_paragraph_different_span_and_unrelated_prefix(self):
        a = fixture(tagged("X", "link") + rt("X"))
        b = fixture(rt("X") + tagged("X", "link"))
        row = compare(a, b)["rows"][0]
        self.assertEqual(row["link_fields"], ["span"])
        self.assertFalse(row["text_changed"])
        c = fixture(rt("extra") + tagged("X", "link") + rt("X"))
        shifted = compare(a, c)["rows"][0]
        self.assertTrue(shifted["text_changed"])
        self.assertFalse(shifted["link_changed"])

    def test_document_location_and_target_mode_are_independent_of_label(self):
        a = fixture(tagged("表", "link", extra=' w:docLocation="r1"'))
        b = fixture(tagged("表", "link", extra=' w:docLocation="r2"'))
        self.assertEqual(compare(a, b)["rows"][0]["link_fields"], ["doc_location"])
        inner = "<w:p>" + tagged("资料", "ref") + "</w:p>"
        ext = doc(inner, [("ref", "hyperlink", "annex.docx", True)])
        part = doc(inner, [("ref", "hyperlink", "annex.docx")])
        self.assertEqual(compare(ext, part)["rows"][0]["link_fields"], ["mode"])

    def test_footer_uses_its_own_relationship_and_broken_reference_has_no_wrong_target(self):
        base = '<w:p>' + tagged("body", "same") + '</w:p><w:sectPr><w:footerReference w:type="default" r:id="f"/></w:sectPr>'
        links = [("same", "hyperlink", "https://body.example.invalid/", True), ("f", "footer", "foot.xml")]
        extra = {"custom/foot.xml": f'<w:ftr {NS}><w:p>{tagged("footer", "same")}</w:p></w:ftr>',
                 "custom/_rels/foot.xml.rels": rels(("same", "hyperlink", "https://foot.example.invalid/", True))}
        result = read_docx(doc(base, links, extra))
        self.assertEqual(records(result["stories"]["footer:s1:default"][0])[0]["destination"], "https://foot.example.invalid/")
        wrong = read_docx(doc("<w:p>" + tagged("caption", "a") + "</w:p>", [("a", "image", "not-a-link.png")]))
        rec = records(wrong["stories"]["body"][0])[0]
        self.assertEqual((rec["mode"], rec["destination"]), ("unresolved", ""))
        self.assertIn("invalid-hyperlink", [d["code"] for d in wrong["diagnostics"]])

    def test_literal_simple_fields_complex_and_nested_link_limitations(self):
        instruction = ' HYPERLINK "https://sample.example.invalid/path" \\l "chapter" '
        inner = '<w:fldSimple w:instr=' + quoteattr(instruction) + '>' + rt("read") + '</w:fldSimple>'
        literal = fixture(inner)
        direct = fixture(tagged("read", "id", "chapter"), "id", "https://sample.example.invalid/path")
        self.assertEqual(compare(literal, direct)["rows"][0]["change"], "equal")
        local = '<w:fldSimple w:instr=' + quoteattr('HYPERLINK \\l "Guide"') + '>' + rt("页内") + '</w:fldSimple>'
        self.assertEqual(records(read_docx(fixture(local))["stories"]["body"][0])[0]["destination"], "#Guide")
        unhandled = '<w:fldSimple w:instr=' + quoteattr('HYPERLINK { MERGEFIELD source }') + '>' + rt("old") + '</w:fldSimple>'
        self.assertIn("unsupported-hyperlink-field", [d["code"] for d in read_docx(fixture(unhandled))["diagnostics"]])
        complex_field = ('<w:r><w:fldChar w:fldCharType="begin"/><w:instrText> HYPER</w:instrText>'
                         '<w:instrText>LINK "record"</w:instrText><w:fldChar w:fldCharType="separate"/></w:r>'
                         + rt("cached name") + '<w:r><w:fldChar w:fldCharType="end"/></w:r>')
        complex_result = read_docx(fixture(complex_field))
        self.assertEqual(complex_result["stories"]["body"][0]["text"], "cached name")
        self.assertIn("complex-hyperlink-field", [d["code"] for d in complex_result["diagnostics"]])
        nested = read_docx(fixture('<w:hyperlink w:anchor="A">' + tagged("x", anchor="B") + "</w:hyperlink>"))
        self.assertIn("nested-hyperlink", [d["code"] for d in nested["diagnostics"]])
        self.assertEqual(records(nested["stories"]["body"][0])[0]["destination"], "#A")

    def test_inert_report_links_and_revision_visibility(self):
        addr = "https://never-fetch.example.invalid/a?left=1&amp;right=2"
        a = fixture(rt("入口"))
        b = doc('<w:p><w:ins>' + tagged("入口", "x") + '</w:ins><w:del><w:r><w:delText>入口</w:delText></w:r></w:del></w:p>',
                [("x", "hyperlink", addr, True)])
        rec = read_docx(b, revision_view="original")
        self.assertFalse(records(rec["stories"]["body"][0]))
        report = compare(a, b)
        self.assertEqual(report["rows"][0]["link_fields"], ["count"])
        html = render_html(report)
        self.assertIn("left=1&amp;right=2", html)
        self.assertTrue(all(url.startswith("#") for url in AnchorAudit(html).urls))
        with ZipFile(io.BytesIO(render_review_docx(report))) as packet:
            contents = ET.fromstring(packet.read("word/document.xml"))
            self.assertIn("left=1&right=2", "".join(t.text or "" for t in contents.iter("{" + W + "}t")))
            self.assertFalse(list(contents.iter("{" + W + "}hyperlink")))
            self.assertNotIn(b"never-fetch", packet.read("word/_rels/document.xml.rels"))

    def test_invisible_target_characters_are_visible_in_reports_and_literal_in_json(self):
        a = fixture(tagged("资料", "link"))
        url = "https://sample.example.invalid/a\u202eb"
        result = compare(a, fixture(tagged("资料", "link"), target=url))
        self.assertEqual(result["rows"][0]["link_details"]["after"][0]["destination"], url)
        html = render_html(result)
        self.assertIn("⟦U+202E⟧", html)
        self.assertNotIn("\u202e", html)


if __name__ == "__main__":
    unittest.main()
