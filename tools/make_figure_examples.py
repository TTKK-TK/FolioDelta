"""Generate the fictional two-bar image documents used by the public demo and tests."""

import argparse
import io
from pathlib import Path
import struct
from xml.sax.saxutils import quoteattr
import zipfile
import zlib

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
P = "http://schemas.openxmlformats.org/package/2006/relationships"
CT = "http://schemas.openxmlformats.org/package/2006/content-types"
BASE = "http://schemas.openxmlformats.org/drawingml/2006/"
A, WP, PIC = BASE + "main", BASE + "wordprocessingDrawing", BASE + "picture"
NS = f'xmlns:w="{W}" xmlns:r="{R}" xmlns:a="{A}" xmlns:wp="{WP}" xmlns:pic="{PIC}"'


def chart_png(second=25):
    width, height = 96, 48

    def chunk(kind, data):
        return (
            struct.pack(">I", len(data))
            + kind
            + data
            + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
        )

    pixels = bytearray()
    for y in range(height):
        pixels.append(0)
        for x in range(width):
            if 17 <= x < 38 and 40 - 16 <= y < 40:
                pixels.extend((49, 111, 96))
            elif 54 <= x < 75 and 40 - second <= y < 40:
                pixels.extend((176, 99, 55))
            else:
                pixels.extend((246, 243, 235))
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    # A single stored DEFLATE block keeps the fixture identical across zlib
    # versions. PNG scan lines are less than 64 KiB for this fixed chart.
    length = len(pixels)
    stream = (
        b"\x78\x01"
        + struct.pack("<BHH", 1, length, 0xFFFF ^ length)
        + pixels
        + struct.pack(">I", zlib.adler32(pixels))
    )
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", stream)
        + chunk(b"IEND", b"")
    )


def picture(
    rid="image1",
    *,
    alt="第二组为 25",
    title="两组观测",
    floating=False,
    size=("1828800", "914400"),
    inner_alt="",
    object_id=1,
    link=None,
):
    kind = "anchor" if floating else "inline"
    attrs = (
        ""
        if not floating
        else ' simplePos="0" relativeHeight="1" behindDoc="0" locked="0" layoutInCell="1" allowOverlap="1"'
    )
    positioning = (
        (
            '<wp:simplePos x="0" y="0"/><wp:positionH relativeFrom="column"><wp:posOffset>0</wp:posOffset>'
            '</wp:positionH><wp:positionV relativeFrom="paragraph"><wp:posOffset>0</wp:posOffset></wp:positionV>'
        )
        if floating
        else ""
    )
    extent = "" if size is None else f'<wp:extent cx="{size[0]}" cy="{size[1]}"/>'
    descr = "" if alt is None else " descr=" + quoteattr(alt)
    source = (" r:embed=" + quoteattr(rid) if rid else "") + (
        " r:link=" + quoteattr(link) if link else ""
    )
    return (
        f"<w:r><w:drawing><wp:{kind}{attrs}>"
        + positioning
        + extent
        + ("<wp:wrapNone/>" if floating else "")
        + f'<wp:docPr id="{object_id}" name="Drawing {object_id}" title={quoteattr(title)}{descr}/>'
        '<a:graphic><a:graphicData uri="' + PIC + '"><pic:pic><pic:nvPicPr>'
        f'<pic:cNvPr id="0" name="Picture" descr={quoteattr(inner_alt)}/><pic:cNvPicPr/></pic:nvPicPr>'
        "<pic:blipFill><a:blip"
        + source
        + "/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>"
        '<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="1828800" cy="914400"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic></a:graphicData></a:graphic>'
        f"</wp:{kind}></w:drawing></w:r>"
    )


def relationships(entries):
    elements = []
    for id_, kind, target, *external in entries:
        mode = ' TargetMode="External"' if external else ""
        elements.append(
            f'<Relationship Id={quoteattr(id_)} Type="{R}/{kind}" Target={quoteattr(target)}{mode}/>'
        )
    return f'<Relationships xmlns="{P}">' + "".join(elements) + "</Relationships>"


def document(
    placements,
    media,
    *,
    rels=None,
    types=None,
    overrides=None,
    header=None,
    paragraphs=None,
):
    types = {"png": "image/png"} if types is None else types
    overrides = {} if overrides is None else dict(overrides)
    rels = list([("image1", "image", "media/chart.png")] if rels is None else rels)
    prefix = "<w:r><w:t>两组观测结果</w:t></w:r>"
    section = ""
    overrides["word/document.xml"] = (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
    )
    parts = dict(media)
    if header:
        section = (
            '<w:sectPr><w:headerReference w:type="default" r:id="head"/></w:sectPr>'
        )
        rels.append(("head", "header", "header7.xml"))
        parts["word/header7.xml"] = f"<w:hdr {NS}><w:p>" + header[0] + "</w:p></w:hdr>"
        parts["word/_rels/header7.xml.rels"] = relationships(header[1])
        overrides["word/header7.xml"] = (
            "application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml"
        )
    content = paragraphs if paragraphs is not None else [prefix + placements]
    parts["word/document.xml"] = (
        f"<w:document {NS}><w:body>"
        + "".join("<w:p>" + p + "</w:p>" for p in content)
        + section
        + "</w:body></w:document>"
    )
    parts["word/_rels/document.xml.rels"] = relationships(rels)
    parts["_rels/.rels"] = relationships(
        [("doc", "officeDocument", "word/document.xml")]
    )
    defaults = {
        "rels": "application/vnd.openxmlformats-package.relationships+xml",
        "xml": "application/xml",
        **types,
    }
    parts["[Content_Types].xml"] = (
        f'<Types xmlns="{CT}">'
        + "".join(
            f"<Default Extension={quoteattr(ext)} ContentType={quoteattr(type_)}/>"
            for ext, type_ in defaults.items()
        )
        + "".join(
            f"<Override PartName={quoteattr('/' + name)} ContentType={quoteattr(type_)}/>"
            for name, type_ in overrides.items()
        )
        + "</Types>"
    )
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, data in sorted(parts.items()):
            entry = zipfile.ZipInfo(name, date_time=(2024, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            entry.compress_type = zipfile.ZIP_STORED
            archive.writestr(entry, data)
    return out.getvalue()


def example_documents():
    first, second = chart_png(25), chart_png(33)
    variants = {
        "figure-before.docx": (first, "甲组 16，乙组 25。", "两组观测柱形图。"),
        "figure-after.docx": (
            second,
            "甲组 16，乙组 33。",
            "复核组中绿色柱为 16，橙色柱为 25。",
        ),
        "figure-alt-only.docx": (
            first,
            "甲组 16，乙组 25。",
            "复核组中绿色柱为 16，橙色柱为 25。",
        ),
    }
    outputs = {}
    for filename, (image, first_alt, second_alt) in variants.items():
        paragraphs = [
            "<w:r><w:t>图 1　采样计数</w:t></w:r>"
            + picture("primary", alt=first_alt, title="采样计数"),
            "<w:r><w:t>图 2　复核计数</w:t></w:r>"
            + picture("control", alt=second_alt, title="复核计数", object_id=2),
        ]
        outputs[filename] = document(
            "",
            {"word/media/primary.png": image, "word/media/control.png": first},
            rels=[
                ("primary", "image", "media/primary.png"),
                ("control", "image", "media/control.png"),
            ],
            paragraphs=paragraphs,
        )
    return outputs


def write_examples(directory):
    target = Path(directory)
    target.mkdir(parents=True, exist_ok=True)
    for filename, data in example_documents().items():
        (target / filename).write_bytes(data)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("directory", help="Directory for the three generated DOCX files")
    write_examples(cli.parse_args().directory)
