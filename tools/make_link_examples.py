"""Make the fictional tide-station reading list using reserved .invalid domains."""

from xml.sax.saxutils import escape, quoteattr

from make_figure_examples import document


def text(value, linked=False):
    paint = '<w:rPr><w:color w:val="186657"/><w:u w:val="single"/></w:rPr>' if linked else ""
    return "<w:r>" + paint + "<w:t>" + escape(value) + "</w:t></w:r>"


def hyperlink(label, *, rid="", anchor=""):
    attributes = (" r:id=" + quoteattr(rid) if rid else "") + (" w:anchor=" + quoteattr(anchor) if anchor else "")
    return "<w:hyperlink" + attributes + ">" + text(label, linked=True) + "</w:hyperlink>"


def link_documents():
    result = {}
    for amended in (False, True):
        shared = "r81" if amended else "r5"
        stable = "r99" if amended else "r8"
        address = "https://resources.example.invalid/tides/" + ("v2" if amended else "v1") + "?sheet=A&unit=cm"
        header_address = "https://header.example.invalid/" + ("field" if amended else "desk")
        entries = [(shared, "hyperlink", address, True), (stable, "hyperlink", "https://notes.example.invalid/log", True)]
        rows = [
            text("河口观测资料索引"),
            text("采样记录：") + hyperlink("下载观测表", rid=shared),
            text("当日集合：") + hyperlink("查看集合说明", anchor="PierEast" if amended else "PierWest"),
            text("长期记录：") + hyperlink("观测日志", rid=stable),
            text("记录说明：") + hyperlink("完整日志" if amended else "日志", rid=stable),
        ]
        for i, (bookmark, name) in enumerate((("PierWest", "西栈道，09:00 集合。"), ("PierEast", "东栈道，09:30 集合。"))):
            rows.append(f'<w:bookmarkStart w:id="{i}" w:name="{bookmark}"/>' + text(name) + f'<w:bookmarkEnd w:id="{i}"/>')
        header = (hyperlink("资料入口", rid=shared), [(shared, "hyperlink", header_address, True)])
        result["links-after.docx" if amended else "links-before.docx"] = document(
            [], {}, rels=entries, types={}, header=header, paragraphs=rows
        )
    return result
