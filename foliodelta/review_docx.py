"""Create a standalone Word review packet from a FolioDelta comparison."""

import io
import re
from xml.etree import ElementTree as ET
from zipfile import ZIP_STORED, ZipFile, ZipInfo
from .links import MODES as LINK_MODES, records as link_records, target_text

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
XML = "http://www.w3.org/XML/1998/namespace"
ET.register_namespace("w", W)
ET.register_namespace("r", R)

MAX_ROWS = 240
MAX_BODY = 2 * 1024 * 1024
MAX_SNIPPET = 1200
MAX_DETAILS = 6
MAX_HIGHLIGHTS = 48
KINDS = {"added": "新增", "removed": "删除", "modified": "修改", "moved": "移动", "equal": "相同"}
BLOCKS = {"paragraph": "段落", "table": "表格", "row": "表格行", "cell": "单元格"}
SIDES = {"before": "原稿", "after": "修订稿", "comparison": "对比"}
VIEWS = {"accepted": "接受修订后的内容", "original": "修订前的内容"}
ASPECTS = {"text": "文字", "style": "样式", "structure": "结构", "math": "公式", "figure": "图片", "link": "超链接"}
STRUCTURE = {"gridBefore": "行首空列", "gridAfter": "行尾空列", "gridSpan": "横跨列数",
             "vMerge": "纵向合并", "hMerge": "横向合并", "tab": "制表符", "break": "换行或分页", "note": "注释引用"}
INVALID_XML = re.compile(r"[^\x09\x0a\x0d\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


def tag(name):
    return f"{{{W}}}{name}"


def add(parent, name, **attrs):
    return ET.SubElement(parent, tag(name), {tag(k): str(v) for k, v in attrs.items()})


def xml(node):
    return ET.tostring(node, encoding="utf-8", xml_declaration=True)


def clip(value, limit=200):
    value = str(value or "")
    if len(value) > limit:
        return value[:limit] + f"…〔省略 {len(value) - limit} 字符〕"
    return value


def label_name(value):
    return clip(str(value).replace("\\", "/").rsplit("/", 1)[-1], 180)


def add_run(p, text, effect=None):
    run = add(p, "r")
    if effect:
        props = add(run, "rPr")
        if effect == "bold":
            add(props, "b")
        elif effect == "before":
            add(props, "strike")
            add(props, "color", val="783C2C")
        elif effect == "after":
            add(props, "color", val="215441")
            add(props, "u", val="single")
    clean = INVALID_XML.sub("�", text).replace("\r\n", "\n").replace("\r", "\n")
    for part in re.split(r"([\n\t])", clean):
        if part == "\n":
            add(run, "br")
        elif part == "\t":
            add(run, "tab")
        elif part:
            leaf = add(run, "t")
            leaf.set(f"{{{XML}}}space", "preserve")
            leaf.text = part


def paragraph(parent, style="Normal", text="", *, keep_next=False):
    p = add(parent, "p")
    props = add(p, "pPr")
    add(props, "pStyle", val=style)
    if keep_next:
        add(props, "keepNext")
    if text:
        add_run(p, text)
    return p


def labeled(parent, label, text, style="Normal", **kwargs):
    p = paragraph(parent, style, **kwargs)
    add_run(p, label + "　", "bold")
    add_run(p, text)
    return p


def story_title(key):
    key = clip(key, 90)
    if key in ("body", ""):
        return "正文"
    kind = key.split(":")[0]
    name = {"header": "页眉", "footer": "页脚", "footnote": "脚注", "endnote": "尾注"}.get(kind)
    return name + "　" + key if name else key


def excerpt(p, text, ranges, side):
    full = len(text)
    # Centre a long excerpt on the first edit when a paragraph has a long shared prefix.
    start = 0
    if ranges and full > MAX_SNIPPET:
        start = min(max(0, ranges[0][0] - 160), full - MAX_SNIPPET)
    end = min(full, start + MAX_SNIPPET)
    if start:
        add_run(p, f"〔前略 {start} 字符〕…")
    cursor = start
    shown = 0
    for left, right in ranges:
        if left >= end:
            break
        left, right = max(left, cursor), min(right, end)
        if left >= right:
            continue
        if shown == MAX_HIGHLIGHTS:
            break
        add_run(p, text[cursor:left])
        add_run(p, text[left:right], side)
        cursor = right
        shown += 1
    add_run(p, text[cursor:end])
    if full > end:
        add_run(p, f"…〔后略 {full - end} 字符〕")
    return shown == MAX_HIGHLIGHTS and len(ranges) > MAX_HIGHLIGHTS


def token_detail(parent, token, number):
    if token["type"] == "math":
        labeled(parent, f"公式 {number} 文字", clip(token.get("text"), 320) or "无文字表示", "Detail", keep_next=True)
        labeled(parent, "结构 SHA-256", clip(token.get("fingerprint"), 64) or "未记录", "Digest")
        return
    size = token.get("width_emu"), token.get("height_emu")
    extent = f"{size[0]} × {size[1]} EMU" if all(type(v) is int for v in size) else "尺寸未记录"
    place = {"inline": "行内", "anchor": "浮动"}.get(token.get("placement"), "位置未记录")
    title = clip(token.get("title"), 200) or "未填写"
    labeled(parent, f"图片 {number} 标题", f"{title}　·　{clip(token.get('content_type'), 70)}　{place}　{extent}", "Detail", keep_next=True)
    labeled(parent, "文件 SHA-256", clip(token.get("sha256"), 64) or "未记录", "Digest", keep_next=True)
    labeled(parent, "替代文字", clip(token.get("alt"), 350) or "未填写", "Detail")


def change_card(row, number):
    wrapper = ET.Element("fragment")
    change = KINDS[row["change"]]
    kind = BLOCKS.get(row.get("kind"), clip(row.get("kind"), 60))
    aspects = [ASPECTS[k] for k in ASPECTS if k in row.get("changes", ())]
    if row.get("figure_fields") == ["alt"]:
        aspects = ["替代文字" if a == "图片" else a for a in aspects]
    elif "sha256" in row.get("figure_fields", []):
        aspects = ["图片文件已换" if a == "图片" else a for a in aspects]
    title = f"{number:03d}　{change}　{kind}"
    if aspects:
        title += "　" + "、".join(aspects)
    paragraph(wrapper, "Heading2", title)
    before, after = row.get("before"), row.get("after")
    left, right = [clip(b.get("locator"), 160) if b else "无对应项" for b in (before, after)]
    location = left if left == right else "原稿 " + left + "　→　修订稿 " + right
    present = [block for block in (before, after) if block]
    structure_only = all(b.get("kind") in ("row", "cell", "table") and not b.get("text") and not b.get("tokens")
                         for b in present) and not row.get("changes")
    labeled(wrapper, "位置", location, "Locator", keep_next=not structure_only)
    if structure_only:
        return list(wrapper)
    high = row.get("highlights") or {}
    abbreviated = high.get("truncated", False)
    for side, block in (("before", before), ("after", after)):
        if not block:
            continue
        compact = side == "before" and all(not b or len(b.get("text", "")) < 180 for b in (before, after))
        side_links = link_records(block) if row.get("link_changed") else []
        p = paragraph(wrapper, keep_next=bool(compact and after) or bool(side_links))
        add_run(p, SIDES[side] + "　", "bold")
        text = block.get("text") or ""
        if text:
            limited = excerpt(p, text, high.get(side) or [], side)
            abbreviated = abbreviated or limited
        else:
            add_run(p, {"row": "表格行结构", "cell": "单元格结构", "table": "表格结构"}.get(block.get("kind"), "空段落"))
        if "style" in row.get("changes", ()):
            labeled(wrapper, "段落样式", clip(block.get("style")) or "默认", "Detail")
        count = 0
        if row.get("link_changed"):
            links = side_links
            if not links:
                paragraph(wrapper, "Detail", "此稿无对应链接")
            for i, record in enumerate(links[:MAX_DETAILS], 1):
                labeled(wrapper, f"链接 {i} 显示文字", clip(record["label"], 200) or "空", "Detail", keep_next=True)
                labeled(wrapper, LINK_MODES.get(record["mode"], "目标"), target_text(clip(record["destination"], 600)) or "未提供地址", "Detail")
                if record["doc_location"]:
                    labeled(wrapper, "文档内位置", target_text(clip(record["doc_location"], 200)), "Detail")
            if len(links) > MAX_DETAILS:
                paragraph(wrapper, "Detail", f"本侧另有 {len(links) - MAX_DETAILS} 个链接，详见 JSON。")
        numbers = {"math": 0, "figure": 0}
        for token in block.get("tokens", []):
            typ = token.get("type")
            if typ in STRUCTURE and ("structure" in row.get("changes", ()) or row["change"] in ("added", "removed")):
                count += 1
                if count <= MAX_DETAILS:
                    values = [clip(v, 100) for k, v in sorted(token.items()) if k not in ("type", "value", "text")]
                    labeled(wrapper, "结构", "　".join([STRUCTURE[typ], *values]), "Detail")
                continue
            if typ not in numbers:
                continue
            if typ not in row.get("changes", ()) and row["change"] not in ("added", "removed"):
                continue
            count += 1
            numbers[typ] += 1
            if count <= MAX_DETAILS:
                token_detail(wrapper, token, numbers[typ])
        if count > MAX_DETAILS:
            paragraph(wrapper, "Detail", f"本侧另有 {count - MAX_DETAILS} 个公式、图片或结构标记，详见 JSON。")
    if abbreviated:
        paragraph(wrapper, "Detail", "逐字标记已受限，请在原件中核对完整段落。")
    if row.get("figure_fields") == ["position"]:
        paragraph(wrapper, "Detail", "图片在段落内的位置发生变化。")
    elif row.get("figure_fields") == ["count"]:
        paragraph(wrapper, "Detail", "两稿图片数量不同，按各自的出现顺序列出。")
    if row.get("move_ambiguous"):
        paragraph(wrapper, "Detail", "相同内容出现多次，请人工确认移动位置。")
    return list(wrapper)


def styles():
    tree = ET.Element(tag("styles"))
    definitions = [
        ("Normal", "Normal", 22, "252825", 0, 55, None),
        ("Title", "Title", 48, "111111", 0, 140, None),
        ("Heading1", "heading 1", 32, "223C33", 170, 65, 0),
        ("Heading2", "heading 2", 25, "243C30", 125, 30, 1),
        ("Locator", "Location", 19, "45554D", 0, 40, None),
        ("Detail", "Review detail", 20, "3F4E46", 0, 35, None),
        ("Digest", "Fingerprint", 18, "34483D", 0, 38, None),
    ]
    for key, name, size, color, before, after, level in definitions:
        attrs = {"type": "paragraph", "styleId": key}
        if key == "Normal":
            attrs["default"] = "1"
        style = add(tree, "style", **attrs)
        add(style, "name", val=name)
        if key != "Normal":
            add(style, "basedOn", val="Normal")
            add(style, "next", val="Normal")
        if key in ("Title", "Heading1", "Heading2"):
            add(style, "qFormat")
        pp = add(style, "pPr")
        if level is not None or key == "Title":
            add(pp, "keepNext")
            add(pp, "keepLines")
        add(pp, "widowControl")
        add(pp, "spacing", before=before, after=after, line=270, lineRule="auto")
        if key in ("Detail", "Digest"):
            add(pp, "ind", left="290")
        if level is not None:
            add(pp, "outlineLvl", val=level)
        rp = add(style, "rPr")
        western = "Consolas" if key == "Digest" else "Calibri"
        add(rp, "rFonts", ascii=western, hAnsi=western, eastAsia="微软雅黑", cs=western)
        if level is not None or key == "Title":
            add(rp, "b")
        add(rp, "color", val=color)
        add(rp, "sz", val=size)
        add(rp, "szCs", val=size)
        add(rp, "lang", val="zh-CN", eastAsia="zh-CN")
    return tree


def footer():
    tree = ET.Element(tag("ftr"))
    p = paragraph(tree, "Locator")
    add(p.find(tag("pPr")), "jc", val="right")
    add_run(p, "FolioDelta　审阅稿　·　")
    field = add(p, "fldSimple", instr=" PAGE ")
    add_run(field, "1")
    return tree


def render_review_docx(report, *, before_name="Before", after_name="After"):
    if report.get("format") != "foliodelta-comparison" or not isinstance(report.get("rows"), list):
        raise ValueError("Expected a FolioDelta comparison.")
    counts = report["summary"]
    changed = sum(counts[k] for k in KINDS if k != "equal")
    tree = ET.Element(tag("document"))
    body = add(tree, "body")
    paragraph(body, "Title", "Word 文档改动审阅稿")
    overview = "　".join(f"{KINDS[k]} {counts[k]}" for k in KINDS)
    paragraph(body, text=overview)
    views = report.get("revision_views", {})
    for side, name in (("before", before_name), ("after", after_name)):
        labeled(body, SIDES[side], label_name(name) + "　·　" + VIEWS.get(views.get(side), "未指明"), "Locator")
    paragraph(body, text="按原件中的位置核对下列改动。删除线标出原文差异，下划线标出改后差异。相同内容只计入总数。")
    previous_story = None
    used = emitted = 0
    for row in report["rows"]:
        if row["change"] == "equal":
            continue
        if emitted >= MAX_ROWS:
            break
        story = row.get("story", "body")
        card = change_card(row, emitted + 1)
        size = sum(len(ET.tostring(p, encoding="utf-8")) for p in card)
        if used + size > MAX_BODY:
            break
        if story != previous_story:
            paragraph(body, "Heading1", story_title(story))
            previous_story = story
        body.extend(card)
        used += size
        emitted += 1
    if emitted < changed:
        paragraph(body, "Heading1", "未展开的改动")
        paragraph(body, text=f"此稿列出 {emitted} 条，另有 {changed - emitted} 条未展开。可在 HTML 或 JSON 中核对完整结果。")
    elif not changed:
        paragraph(body, text="所选修订视图下，两份文档没有检测到内容改动。")
    notices = report.get("diagnostics", {})
    total = sum(len(entries) for entries in notices.values())
    if total:
        paragraph(body, "Heading1", "读取与对比提示")
        shown = 0
        for side, entries in notices.items():
            for item in entries[:max(0, 20 - shown)]:
                if isinstance(item, dict):
                    note = "　".join(clip(item.get(key), 200) for key in ("code", "story", "locator", "message") if item.get(key))
                else:
                    note = clip(item)
                labeled(body, SIDES.get(side, clip(side)), note, "Detail")
                shown += 1
        if total > shown:
            paragraph(body, "Detail", f"其余 {total - shown} 条提示见 JSON。")
    section = add(body, "sectPr")
    fref = add(section, "footerReference", type="default")
    fref.set(f"{{{R}}}id", "rIdFooter")
    add(section, "pgSz", w=12240, h=15840)
    add(section, "pgMar", top=1020, right=1134, bottom=1020, left=1134, header=460, footer=460, gutter=0)
    parts = {
        "[Content_Types].xml": content_types(),
        "_rels/.rels": relationships([("rIdDoc", "officeDocument", "word/document.xml")]),
        "word/document.xml": xml(tree), "word/styles.xml": xml(styles()), "word/footer1.xml": xml(footer()),
        "word/_rels/document.xml.rels": relationships([("rIdStyles", "styles", "styles.xml"), ("rIdFooter", "footer", "footer1.xml")]),
    }
    output = io.BytesIO()
    with ZipFile(output, "w", compression=ZIP_STORED) as archive:
        for name, data in parts.items():
            info = ZipInfo(name, (2024, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, data)
    return output.getvalue()


def content_types():
    types = ET.Element("Types", xmlns="http://schemas.openxmlformats.org/package/2006/content-types")
    ET.SubElement(types, "Default", Extension="rels", ContentType="application/vnd.openxmlformats-package.relationships+xml")
    ET.SubElement(types, "Default", Extension="xml", ContentType="application/xml")
    for path, kind in (("document.xml", "document.main"), ("styles.xml", "styles"), ("footer1.xml", "footer")):
        mime = f"application/vnd.openxmlformats-officedocument.wordprocessingml.{kind}+xml"
        ET.SubElement(types, "Override", PartName="/word/" + path, ContentType=mime)
    return xml(types)


def relationships(entries):
    root = ET.Element("Relationships", xmlns="http://schemas.openxmlformats.org/package/2006/relationships")
    for key, typ, target in entries:
        ET.SubElement(root, "Relationship", Id=key, Type=f"{R}/{typ}", Target=target)
    return xml(root)
