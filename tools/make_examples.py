"""Generate original, reproducible Word fixtures for the public FolioDelta demo."""

from pathlib import Path
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
M = "http://schemas.openxmlformats.org/officeDocument/2006/math"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
P = "http://schemas.openxmlformats.org/package/2006/relationships"
T = "http://schemas.openxmlformats.org/package/2006/content-types"
TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml."
XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
HERE = Path(__file__).resolve().parents[1]


def run(text, *, deleted=False):
    tag = "delText" if deleted else "t"
    return f'<w:r><w:{tag} xml:space="preserve">{escape(text)}</w:{tag}></w:r>'


def paragraph(contents, style="Normal"):
    return f'<w:p><w:pPr><w:pStyle w:val="{style}"/></w:pPr>{contents}</w:p>'


def text_para(text, style="Normal"):
    return paragraph(run(text), style)


def styles():
    def style(key, name, size, before, after, bold=False, color="202522"):
        return (
            f'<w:style w:type="paragraph" w:styleId="{key}"><w:name w:val="{name}"/>'
            f'<w:pPr><w:spacing w:before="{before}" w:after="{after}" w:line="280" w:lineRule="auto"/></w:pPr>'
            '<w:rPr><w:rFonts w:ascii="Calibri" w:eastAsia="Microsoft YaHei" w:hAnsi="Calibri"/>'
            + ("<w:b/>" if bold else "")
            + f'<w:color w:val="{color}"/><w:sz w:val="{size}"/></w:rPr></w:style>'
        )

    return (
        f'<w:styles xmlns:w="{W}">'
        + style("Normal", "Normal", 22, 0, 85)
        + style("Title", "Title", 44, 0, 160, True, "151715")
        + style("Heading1", "heading 1", 28, 175, 80, True)
        + style("Small", "Small note", 18, 30, 60, color="46594D")
        + "</w:styles>"
    )


def table(revised):
    rows = [
        ["观察点", "停留时间", "记录项目"],
        ["石桥", "18 分钟" if revised else "12 分钟", "记录水面反光"],
        ["木栈道", "15 分钟", "记录岸线植被"],
    ]
    if revised:
        rows.insert(2, ["柳树湾", "8 分钟", "记录鸟类活动"])
    widths = [2000, 1850, 3950]
    borders = "".join(
        f'<w:{side} w:val="single" w:sz="5" w:color="C2CFC7"/>'
        for side in ("top", "left", "bottom", "right", "insideH", "insideV")
    )
    xml = (
        '<w:tbl><w:tblPr><w:tblW w:w="7800" w:type="dxa"/><w:tblBorders>'
        + borders
        + "</w:tblBorders>"
    )
    xml += (
        "<w:tblCellMar>"
        + "".join(
            f'<w:{side} w:w="85" w:type="dxa"/>'
            for side in ("top", "left", "bottom", "right")
        )
        + "</w:tblCellMar></w:tblPr>"
    )
    xml += (
        "<w:tblGrid>"
        + "".join(f'<w:gridCol w:w="{width}"/>' for width in widths)
        + "</w:tblGrid>"
    )
    for i, row in enumerate(rows):
        xml += "<w:tr>"
        for width, value in zip(widths, row):
            fill = '<w:shd w:fill="E9F0EB"/>' if not i else ""
            xml += f'<w:tc><w:tcPr><w:tcW w:w="{width}" w:type="dxa"/>{fill}</w:tcPr>{text_para(value)}</w:tc>'
        xml += "</w:tr>"
    return xml + "</w:tbl>"


def formula(revised):
    def math_run(text):
        return "<m:r><m:t>" + escape(text) + "</m:t></m:r>"

    denominator = "n+1" if revised else "n"
    return paragraph(
        "<m:oMath>"
        + math_run("a=")
        + "<m:f><m:num>"
        + math_run("T")
        + "</m:num><m:den>"
        + math_run(denominator)
        + "</m:den></m:f></m:oMath>"
    )


def make(path, revised):
    header_name = "header4.xml" if revised else "header1.xml"
    footer_name = "footer1.xml"
    meeting = (
        (
            run("周六 ")
            + '<w:del w:id="1" w:author="FolioDelta"><w:r><w:delText>08:30</w:delText></w:r></w:del>'
            + '<w:ins w:id="2" w:author="FolioDelta">'
            + run("09:00")
            + "</w:ins>"
            + run(" 在东门集合。")
        )
        if revised
        else run("周六 08:30 在东门集合。")
    )
    body = [
        text_para("河岸观察活动安排", "Title"),
        text_para(
            "本文件是虚构的教学样稿，供比较集合时间、观察点和计算式使用。", "Small"
        ),
        text_para("集合和记录", "Heading1"),
        paragraph(meeting),
        text_para("每组领取一张记录表，结束后交回集合点。"),
    ]
    reminder = text_para("记录时给每个观察点拍一张全景照。")
    if not revised:
        body.append(reminder)
    body += [text_para("观察点和停留时间", "Heading1"), table(revised)]
    if revised:
        body.append(reminder)
    body += [
        text_para("平均停留时间", "Heading1"),
        text_para("T 为各观察点的停留总分钟数，n 为观察点数。"),
        formula(revised),
    ]
    if revised:
        body.append(text_para("修订稿另计一个集合点，将它计入平均值的分母。", "Small"))
    body.append(
        '<w:sectPr><w:headerReference w:type="default" r:id="rHeader"/>'
        '<w:footerReference w:type="default" r:id="rFooter"/><w:pgSz w:w="12240" w:h="15840"/>'
        '<w:pgMar w:top="1300" w:right="1450" w:bottom="1200" w:left="1450" w:header="560" w:footer="560"/></w:sectPr>'
    )
    parts = {
        "word/document.xml": f'<w:document xmlns:w="{W}" xmlns:m="{M}" xmlns:r="{R}"><w:body>'
        + "".join(body)
        + "</w:body></w:document>",
        "word/styles.xml": styles(),
        "word/" + header_name: f'<w:hdr xmlns:w="{W}">'
        + text_para("河岸观察组  /  活动记录", "Small")
        + "</w:hdr>",
        "word/" + footer_name: f'<w:ftr xmlns:w="{W}">'
        + text_para("示例文件  ·  " + ("修订稿" if revised else "初稿"), "Small")
        + "</w:ftr>",
        "_rels/.rels": f'<Relationships xmlns="{P}"><Relationship Id="doc" Type="{R}/officeDocument" Target="word/document.xml"/></Relationships>',
    }
    relations = [
        ("rStyles", "styles", "styles.xml"),
        ("rHeader", "header", header_name),
        ("rFooter", "footer", footer_name),
    ]
    parts["word/_rels/document.xml.rels"] = (
        f'<Relationships xmlns="{P}">'
        + "".join(
            f'<Relationship Id="{i}" Type="{R}/{kind}" Target="{target}"/>'
            for i, kind, target in relations
        )
        + "</Relationships>"
    )
    kinds = {
        "word/document.xml": TYPE + "document.main+xml",
        "word/styles.xml": TYPE + "styles+xml",
        "word/" + header_name: TYPE + "header+xml",
        "word/" + footer_name: TYPE + "footer+xml",
    }
    parts["[Content_Types].xml"] = (
        f'<Types xmlns="{T}"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
        + "".join(
            f'<Override PartName="/{key}" ContentType="{kind}"/>'
            for key, kind in kinds.items()
        )
        + "</Types>"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(path, "w") as package:
        for name, xml in sorted(parts.items()):
            info = ZipInfo(name, (2024, 1, 1, 0, 0, 0))
            info.compress_type = ZIP_DEFLATED
            package.writestr(info, (XML + xml).encode("utf-8"))


if __name__ == "__main__":
    for filename, revised in [("before.docx", False), ("after.docx", True)]:
        make(HERE / "examples" / filename, revised)
