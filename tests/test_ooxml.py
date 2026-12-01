"""Small, hand-built packages; no installed Office application or personal files."""
import io
import tempfile
import unittest
import zipfile
from pathlib import Path

from foliodelta.ooxml import DocxError, MAX_XML, read_docx


W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
M = "http://schemas.openxmlformats.org/officeDocument/2006/math"
P = "http://schemas.openxmlformats.org/package/2006/relationships"
NS = f'xmlns:w="{W}" xmlns:r="{R}" xmlns:m="{M}"'


def rels(*entries):
    parts = []
    for id_, kind, target, *mode in entries:
        extra = ' TargetMode="External"' if mode else ""
        parts.append(f'<Relationship Id="{id_}" Type="{R}/{kind}" Target="{target}"{extra}/>')
    return f'<Relationships xmlns="{P}">' + "".join(parts) + "</Relationships>"


def doc(body, relationships=(), extra=None):
    files = {
        "_rels/.rels": rels(("first", "officeDocument", "custom/report.xml")),
        "custom/report.xml": f'<w:document {NS}><w:body>{body}</w:body></w:document>',
        "custom/_rels/report.xml.rels": rels(*relationships),
    }
    files.update(extra or {})
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, text in files.items():
            archive.writestr(name, text)
    return buffer.getvalue()


def rt(text):
    return "<w:r><w:t>" + text + "</w:t></w:r>"


def p(text):
    return "<w:p>" + rt(text) + "</w:p>"


class ReaderTests(unittest.TestCase):
    def test_body_order_cells_and_run_splits(self):
        table = ("<w:tbl><w:tr><w:tc><w:tcPr><w:gridSpan w:val='2'/></w:tcPr>" + p("A") +
                 "<w:tbl><w:tr><w:tc>" + p("inner") + "</w:tc></w:tr></w:tbl>" + p("") +
                 "</w:tc><w:tc>" + p("A") + "</w:tc></w:tr></w:tbl>")
        content = doc("<w:p><w:pPr><w:pStyle w:val='Title'/></w:pPr>" + rt("目") + rt("录") + "</w:p>" + table + p("A"))
        records = read_docx(content)["stories"]["body"]
        self.assertEqual(records[0], dict(kind="paragraph", locator="p[1]", style="Title", text="目录",
                                          tokens=[{"type": "text", "value": "目录"}]))
        self.assertEqual([v["text"] for v in records if v["kind"] == "paragraph"], ["目录", "A", "inner", "", "A", "A"])
        self.assertIn("tbl[1]/tr[1]/tc[1]/tbl[1]/tr[1]/tc[1]/p[1]", [v["locator"] for v in records])
        self.assertEqual(records[3]["tokens"], [{"type": "gridSpan", "columns": "2"}])
        self.assertEqual(records[-1]["locator"], "p[2]")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "example.docx")
            path.write_bytes(content)
            self.assertEqual(read_docx(path), read_docx(content))

    def test_controls_and_link_target(self):
        body = ("<w:p>" + rt("a") + "<w:r><w:tab/><w:br/><w:br w:type='page'/></w:r>" +
                "<w:hyperlink r:id='link'>" + rt("链接") + "</w:hyperlink></w:p>")
        record = read_docx(doc(body, [("link", "hyperlink", "https://example.invalid/", True)]))["stories"]["body"][0]
        self.assertEqual(record["text"], "a\t\n\n链接")
        self.assertIn({"type": "break", "kind": "page", "value": "\n"}, record["tokens"])
        self.assertEqual(next(t["target"] for t in record["tokens"] if t["type"] == "link-start"), "https://example.invalid/")

    def test_visible_revisions_styles_and_deleted_paragraph_mark(self):
        body = ("<w:p><w:pPr><w:pStyle w:val='Current'/><w:pPrChange><w:pPr><w:pStyle w:val='Old'/></w:pPr>"
                "</w:pPrChange></w:pPr><w:del><w:r><w:delText>before</w:delText></w:r></w:del>"
                "<w:ins>" + rt("after") + "</w:ins><w:moveFrom>" + rt("left") +
                "</w:moveFrom><w:moveTo>" + rt("right") + "</w:moveTo></w:p>"
                "<w:p><w:pPr><w:rPr><w:del/></w:rPr></w:pPr>" + rt("first") + "</w:p>" + p("second"))
        data = doc(body)
        new = read_docx(data)["stories"]["body"]
        old = read_docx(data, revision_view="original")["stories"]["body"]
        self.assertEqual([(b["style"], b["text"]) for b in new], [("Current", "afterright"), ("", "firstsecond")])
        self.assertEqual([(b["style"], b["text"]) for b in old], [("Old", "beforeleft"), ("", "first"), ("", "second")])
        with self.assertRaises(ValueError):
            read_docx(data, revision_view="both")

    def test_row_and_cell_revisions(self):
        cell = lambda t: "<w:tc>" + p(t) + "</w:tc>"
        body = ("<w:tbl><w:tr><w:trPr><w:del/></w:trPr>" + cell("removed") +
                "</w:tr><w:tr>" + cell("still") + "<w:tc><w:tcPr><w:cellIns/></w:tcPr>" + p("added") +
                "</w:tc></w:tr></w:tbl>")
        content = doc(body)
        visible = lambda v: [x["text"] for x in read_docx(content, revision_view=v)["stories"]["body"] if x["kind"] == "paragraph"]
        self.assertEqual(visible("accepted"), ["still", "added"])
        self.assertEqual(visible("original"), ["removed", "still"])

    def test_complex_nested_and_simple_fields_only_show_results(self):
        def field(kind):
            return f'<w:r><w:fldChar w:fldCharType="{kind}"/></w:r>'
        body = ("<w:p>" + field("begin") + rt("hidden") + "<w:r><w:instrText>DATE</w:instrText></w:r>" +
                field("begin") + field("separate") + rt("nested hidden") + field("end") + "</w:p><w:p>" +
                field("separate") + rt("shown") + field("end") +
                "<w:fldSimple w:instr='PAGE'>" + rt("12") + "</w:fldSimple></w:p>")
        result = read_docx(doc(body))
        self.assertEqual([x["text"] for x in result["stories"]["body"]], ["", "shown12"])
        self.assertIn("cached-field", [d["code"] for d in result["diagnostics"]])

    def test_referenced_sections_inheritance_and_inactive_or_orphan_parts(self):
        header = lambda t: f'<w:hdr {NS}>' + p(t) + "</w:hdr>"
        references = ("<w:headerReference w:type='default' r:id='h'/><w:headerReference w:type='first' r:id='h1'/>"
                      "<w:headerReference w:type='even' r:id='he'/><w:footerReference w:type='default' r:id='f'/>")
        body = ("<w:p><w:pPr><w:sectPr>" + references + "</w:sectPr></w:pPr></w:p>" +
                "<w:sectPr><w:titlePg/></w:sectPr>")
        records = [("h", "header", "../pieces/arbitrary.xml"), ("f", "footer", "../pieces/end.xml"),
                   ("h1", "header", "../pieces/first.xml"), ("he", "header", "../pieces/even.xml"),
                   ("stale", "header", "../pieces/old.xml"), ("cfg", "settings", "settings.xml")]
        extra = {"pieces/arbitrary.xml": header("usual"), "pieces/first.xml": header("opening"),
                 "pieces/even.xml": header("even"), "pieces/end.xml": f'<w:ftr {NS}>' + p("footer") + "</w:ftr>",
                 "pieces/old.xml": "this invalid orphan must never be parsed",
                 "custom/settings.xml": f'<w:settings {NS}><w:evenAndOddHeaders/></w:settings>'}
        stories = read_docx(doc(body, records, extra))["stories"]
        self.assertEqual(stories["header:s1:default"][0]["text"], "usual")
        self.assertEqual(stories["header:s2:default"], stories["header:s1:default"])
        self.assertEqual(stories["footer:s2:default"][0]["text"], "footer")
        self.assertEqual(stories["header:s2:first"][0]["text"], "opening")
        self.assertEqual(stories["header:s1:even"][0]["text"], "even")
        self.assertNotIn("header:s1:first", stories)
        self.assertFalse(any("old" in k for k in stories))

    def test_note_references_ignore_orphans_and_ignore_physical_ids(self):
        def fixture(id_):
            body = ("<w:p><w:r><w:footnoteReference w:id='" + id_ + "'/><w:endnoteReference w:id='72'/></w:r>"
                    "<w:del><w:r><w:footnoteReference w:id='11'/></w:r></w:del></w:p>")
            notes = f'<w:footnotes {NS}><w:footnote w:id="{id_}">' + p("note") + "</w:footnote>"
            notes += "<w:footnote w:id='11'>" + p("deleted") + "</w:footnote><w:footnote w:id='99'>" + p("unused") + "</w:footnote></w:footnotes>"
            ends = f'<w:endnotes {NS}><w:endnote w:id="72">' + p("end") + "</w:endnote></w:endnotes>"
            return doc(body, [("n", "footnotes", "n.xml"), ("e", "endnotes", "last.xml")],
                       {"custom/n.xml": notes, "custom/last.xml": ends})
        accepted = read_docx(fixture("45"))["stories"]
        self.assertEqual(accepted, read_docx(fixture("78"))["stories"])
        self.assertEqual(set(accepted), {"body", "footnote:1", "endnote:1"})
        self.assertEqual(accepted["footnote:1"][0]["text"], "note")
        self.assertEqual(read_docx(fixture("45"), revision_view="original")["stories"]["footnote:2"][0]["text"], "deleted")

    def test_equations_preserve_structure_but_ignore_run_splitting_and_prefix_names(self):
        def math(content):
            return read_docx(doc("<w:p><m:oMath>" + content + "</m:oMath></w:p>"))["stories"]["body"][0]["tokens"][0]
        def run(s):
            return "<m:r><m:t>" + s + "</m:t></m:r>"
        one = math("<m:f><m:num>" + run("xy") + "</m:num><m:den>" + run("z") + "</m:den></m:f>")
        two = math("<m:f><m:num>" + run("x") + run("y") + "</m:num><m:den>" + run("z") + "</m:den></m:f>")
        self.assertEqual(one, two)
        self.assertEqual(one["text"], "(xy)/(z)")
        self.assertNotEqual(one["fingerprint"], math(run("xyz"))["fingerprint"])
        self.assertNotEqual(one["fingerprint"], math("<m:f><m:num>" + run("x") + "</m:num><m:den>" + run("yz") + "</m:den></m:f>")["fingerprint"])
        self.assertEqual(math(run("n").replace("m:", "x:").replace("<x:r>", f'<x:r xmlns:x="{M}">')), math(run("n")))

    def test_safe_failure_and_specific_diagnostics(self):
        xml = "<w:sectPr><w:headerReference w:type='default' r:id='bad'/></w:sectPr>"
        r = read_docx(doc(p("ok") + "<w:p><w:r><w:drawing/></w:r></w:p><w:altChunk r:id='unused'/>" + xml,
                          [("bad", "header", "https://example.invalid/h.xml", True)]))
        self.assertEqual(set(r["stories"]), {"body"})
        self.assertTrue({"external-story", "unsupported-drawing", "unsupported-altChunk"} <= {d["code"] for d in r["diagnostics"]})
        for bad in [b"not a zip", doc("", extra={"custom/report.xml": "<broken>"}),
                    doc("", extra={"custom/report.xml": '<!DOCTYPE doc><doc/>'}),
                    doc("", extra={"custom/report.xml": b" " * (MAX_XML + 1)})]:
            with self.assertRaises(DocxError):
                read_docx(bad)
        traversal = read_docx(doc(xml, [("bad", "header", "../../outside.xml")], {"outside.xml": "invalid"}))
        self.assertIn("unavailable-story-part", [d["code"] for d in traversal["diagnostics"]])

    def test_strict_office_relationships_and_xml_namespaces(self):
        strict_w = "http://purl.oclc.org/ooxml/wordprocessingml/main"
        strict_r = "http://purl.oclc.org/ooxml/officeDocument/relationships"
        raw = doc("<w:p/>", extra={
            "_rels/.rels": rels(("x", "officeDocument", "/custom/report.xml")).replace(R, strict_r),
            "custom/report.xml": f'<d:document xmlns:d="{strict_w}"><d:body><d:p><d:r><d:t>strict</d:t>'
                                 "</d:r></d:p></d:body></d:document>",
        })
        self.assertEqual(read_docx(raw)["stories"]["body"][0]["text"], "strict")

    def test_semantic_math_styles_and_large_operator(self):
        def token(xml):
            return read_docx(doc("<w:p><m:oMath>" + xml + "</m:oMath></w:p>"))["stories"]["body"][0]["tokens"][0]
        def double_struck(text):
            return "<m:r><m:rPr><m:scr m:val='double-struck'/></m:rPr><m:t>" + text + "</m:t></m:r>"
        self.assertEqual(token(double_struck("XY")), token(double_struck("X") + double_struck("Y")))
        self.assertNotEqual(token(double_struck("R"))["fingerprint"], token("<m:r><m:t>R</m:t></m:r>")["fingerprint"])
        expression = ("<m:nary><m:naryPr><m:chr m:val='∑'/></m:naryPr><m:sub><m:r><m:t>i</m:t></m:r></m:sub>"
                      "<m:sup><m:r><m:t>n</m:t></m:r></m:sup><m:e><m:r><m:t>x</m:t></m:r></m:e></m:nary>")
        self.assertEqual(token(expression)["text"], "∑_(i)^(n)(x)")

    def test_alternate_fallback_and_direct_formatting_emit_diagnostics(self):
        mc = "http://schemas.openxmlformats.org/markup-compatibility/2006"
        content = (f'<mc:AlternateContent xmlns:mc="{mc}"><mc:Choice Requires="w14">' + p("choice") +
                   "</mc:Choice><mc:Fallback>" + p("fallback") + "</mc:Fallback></mc:AlternateContent>" +
                   "<w:p><w:r><w:rPr><w:b/></w:rPr><w:t>bold</w:t></w:r></w:p>")
        result = read_docx(doc(content))
        self.assertEqual([b["text"] for b in result["stories"]["body"]], ["fallback", "bold"])
        self.assertTrue({"alternate-content", "run-formatting-not-compared"} <= {d["code"] for d in result["diagnostics"]})


if __name__ == "__main__":
    unittest.main()
