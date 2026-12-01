"""Read referenced WordprocessingML stories without extracting files or running Office."""

import hashlib
import io
import json
import posixpath
import struct
import zipfile
import zlib
from collections import Counter
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree as ET
from .links import FIELD, simple_field


W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
P = "{http://schemas.openxmlformats.org/package/2006/relationships}"
CT = "{http://schemas.openxmlformats.org/package/2006/content-types}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
PIC = "{http://schemas.openxmlformats.org/drawingml/2006/picture}"
MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
STRICT = {
    "{http://purl.oclc.org/ooxml/wordprocessingml/main}": W,
    "{http://purl.oclc.org/ooxml/officeDocument/math}": M,
    "{http://purl.oclc.org/ooxml/officeDocument/relationships}": R,
    "{http://purl.oclc.org/ooxml/package/relationships}": P,
    "{http://purl.oclc.org/ooxml/package/content-types}": CT,
    "{http://purl.oclc.org/ooxml/drawingml/main}": A,
    "{http://purl.oclc.org/ooxml/drawingml/wordprocessingDrawing}": WP,
    "{http://purl.oclc.org/ooxml/drawingml/picture}": PIC,
}
REL_BASES = (R[1:-1] + "/", "http://purl.oclc.org/ooxml/officeDocument/relationships/")
MIB = 1024 * 1024
MAX_PACKAGE = 64 * MIB
MAX_XML = 8 * MIB
MAX_TOTAL_XML = 32 * MIB
MAX_IMAGE_PART = 16 * MIB
MAX_TOTAL_IMAGES = 32 * MIB
MAX_UNIQUE_IMAGES = 512
MAX_NODES = 400_000
MAX_BLOCKS = 100_000
MAX_STORIES = 2_048
INCOMING = {W + "ins", W + "moveTo"}
OUTGOING = {W + "del", W + "moveFrom"}
RASTER_TYPES = {"image/png", "image/jpeg", "image/gif", "image/bmp", "image/tiff", "image/webp"}


def _raster_signature(kind, prefix):
    if kind == "image/png":
        return prefix.startswith(b"\x89PNG\r\n\x1a\n")
    if kind == "image/jpeg":
        return prefix.startswith(b"\xff\xd8\xff")
    if kind == "image/gif":
        return prefix.startswith((b"GIF87a", b"GIF89a"))
    if kind == "image/bmp":
        return prefix.startswith(b"BM")
    if kind == "image/tiff":
        return prefix.startswith((b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+"))
    return kind == "image/webp" and prefix[:4] == b"RIFF" and prefix[8:12] == b"WEBP"


class DocxError(ValueError):
    """The package cannot be read within the supported input contract."""


def _name(tag):
    return tag.rsplit("}", 1)[-1]


def _normal(tag):
    namespace, sep, local = tag.partition("}")
    return STRICT.get(namespace + sep, namespace + sep) + local if sep else tag


class _TreeBuilder(ET.TreeBuilder):
    def __init__(self, package):
        super().__init__()
        self.package = package
        self.depth = 0

    def start(self, tag, attrs):
        self.depth += 1
        self.package.nodes += 1
        if self.depth > 128 or self.package.nodes > MAX_NODES:
            raise DocxError("XML depth or element-count limit exceeded.")
        return super().start(_normal(tag), {_normal(k): v for k, v in attrs.items()})

    def end(self, tag):
        self.depth -= 1
        return super().end(_normal(tag))

    def doctype(self, name, pubid, system):
        raise DocxError("Document type declarations are unsupported.")


class _Package:
    def __init__(self, archive):
        self.archive = archive
        entries = archive.infolist()
        if len(entries) > 8_192:
            raise DocxError("ZIP member-count limit exceeded.")
        self.names = {entry.filename for entry in entries}
        if len(self.names) != len(entries):
            raise DocxError("The package has duplicate ZIP member names.")
        self.cache = {}
        self.rels = {}
        self.nodes = 0
        self.bytes = 0
        self.image_cache = {}
        self.image_bytes = 0
        self.content_types = None

    def xml(self, name):
        if name in self.cache:
            return self.cache[name]
        info = self.archive.getinfo(name)
        if info.file_size > MAX_XML or self.bytes + info.file_size > MAX_TOTAL_XML:
            raise DocxError("Referenced XML size limit exceeded.")
        if info.flag_bits & 1:
            raise DocxError("Encrypted package parts are unsupported.")
        with self.archive.open(info) as stream:
            data = stream.read(min(MAX_XML, MAX_TOTAL_XML - self.bytes) + 1)
        if len(data) != info.file_size:
            raise DocxError("Unexpected expanded XML size.")
        self.bytes += len(data)
        try:
            root = ET.fromstring(data, parser=ET.XMLParser(target=_TreeBuilder(self)))
        except ET.ParseError as error:
            raise DocxError("Invalid XML in a referenced package part.") from error
        self.cache[name] = root
        return root

    def relationships(self, owner):
        if owner in self.rels:
            return self.rels[owner]
        relfile = posixpath.join(posixpath.dirname(owner), "_rels", posixpath.basename(owner) + ".rels")
        records = {}
        if relfile in self.names:
            root = self.xml(relfile)
            if root.tag != P + "Relationships":
                raise DocxError("Invalid package relationships root.")
            for rel in root.findall(P + "Relationship"):
                key = rel.get("Id")
                if not key or key in records:
                    raise DocxError("Missing or duplicated relationship identifier.")
                records[key] = rel.attrib
        self.rels[owner] = records
        return records

    def internal(self, owner, rel):
        target = rel.get("Target", "")
        if rel.get("TargetMode", "Internal") != "Internal":
            return None
        try:
            split = urlsplit(target)
        except ValueError:
            return None
        if not split.path or split.scheme or split.netloc or split.query or split.fragment:
            return None
        for raw in (split.path, unquote(split.path)):
            decoded = unquote(raw)
            if "\\" in decoded or any(ord(char) < 32 for char in decoded):
                return None
            def resolve(value):
                base = "" if value.startswith("/") else posixpath.dirname(owner)
                return posixpath.normpath(posixpath.join(base, value.lstrip("/")))
            if resolve(decoded).split("/", 1)[0] == "..":
                return None
            name = resolve(raw)
            if name in self.names:
                return name
        return None

    def related(self, owner, kind):
        return [rel for rel in self.relationships(owner).values() if _is_type(rel, kind)]

    def media_type(self, part):
        if self.content_types is None:
            defaults, overrides = {}, {}
            self.content_types = defaults, overrides
            if "[Content_Types].xml" in self.names:
                root = self.xml("[Content_Types].xml")
                if root.tag != CT + "Types":
                    raise DocxError("Invalid content-types manifest.")
                for item in root:
                    if item.tag == CT + "Default":
                        table, key = defaults, item.get("Extension", "").lower()
                    elif item.tag == CT + "Override":
                        table, key = (
                            overrides,
                            unquote(item.get("PartName", "").lstrip("/")),
                        )
                    else:
                        continue
                    value = item.get("ContentType", "").strip().lower()
                    if key in table and table[key] != value:
                        raise DocxError("Conflicting package content types.")
                    table[key] = value
        defaults, overrides = self.content_types
        value = overrides.get(
            unquote(part), defaults.get(posixpath.splitext(part)[1][1:].lower(), "")
        )
        aliases = {
            "image/x-png": "image/png",
            "image/jpg": "image/jpeg",
            "image/x-ms-bmp": "image/bmp",
            "image/x-tiff": "image/tiff",
        }
        return aliases.get(value, value)

    def image_digest(self, part, kind):
        if part in self.image_cache:
            return self.image_cache[part]
        info = self.archive.getinfo(part)
        if (
            len(self.image_cache) >= MAX_UNIQUE_IMAGES
            or info.file_size > MAX_IMAGE_PART
            or self.image_bytes + info.file_size > MAX_TOTAL_IMAGES
        ):
            raise DocxError("Referenced image size or unique-part limit exceeded.")
        if info.flag_bits & 1:
            raise DocxError("Encrypted image parts are unsupported.")
        digest, prefix, count = hashlib.sha256(), b"", 0
        with self.archive.open(info) as stream:
            while chunk := stream.read(64 * 1024):
                count += len(chunk)
                if count > info.file_size:
                    raise DocxError("Unexpected expanded image size.")
                if not prefix:
                    prefix = chunk[:16]
                digest.update(chunk)
        if count != info.file_size:
            raise DocxError("Unexpected expanded image size.")
        self.image_bytes += count
        value = digest.hexdigest() if _raster_signature(kind, prefix) else None
        self.image_cache[part] = value
        return value


def _is_type(rel, kind):
    return any(rel.get("Type") == base + kind for base in REL_BASES)


def _properties(elem, tag, view):
    prop = elem.find(W + tag)
    if prop is not None and view == "original":
        old = prop.find(W + tag + "Change/" + W + tag)
        if old is not None:
            return old
    return prop


def _val(elem, tag, default=""):
    child = elem.find(W + tag) if elem is not None else None
    return child.get(W + "val", default) if child is not None else default


def _toggle(elem):
    return elem is not None and elem.get(W + "val", "1").lower() not in {"0", "false", "off"}


def _math_tree(element, view, charge):
    # OMML run splits are incidental. Keep operator elements, argument roles,
    # child order and math properties, using expanded names for other namespaces.
    def visit(node):
        charge()
        tag = node.tag
        if tag in (OUTGOING if view == "accepted" else INCOMING):
            return []
        if tag in {M + "ctrlPr", W + "rPr", M + "rPr", W + "proofErr"}:
            return []
        if tag in {M + "t", W + "t", W + "delText"}:
            return [node.text or ""]
        items, text = [], []
        for child in node:
            for item in visit(child):
                if isinstance(item, str):
                    text.append(item)
                else:
                    if text:
                        items.append("".join(text))
                        text.clear()
                    items.append(item)
        if text:
            items.append("".join(text))
        if tag == M + "r":
            props = node.find(M + "rPr")
            if props is not None:
                styles = sorted((_name(prop.tag), prop.get(M + "val", "1")) for prop in props
                                if prop.tag in {M + n for n in ("scr", "sty", "nor", "lit")})
                if styles:
                    return [["styled-run", styles, items]]
        if tag in INCOMING | OUTGOING | {M + "r", W + "r"}:
            return items
        key = _name(tag) if tag.startswith(M) else tag
        attrs = sorted((k.removeprefix(M), v) for k, v in node.attrib.items() if not k.startswith(W))
        return [[key, attrs, items]]
    def combine_runs(tree):
        if isinstance(tree, str):
            return tree
        key, attrs, children = tree
        merged = []
        for child in children:
            child = combine_runs(child)
            if (isinstance(child, list) and child[0] == "styled-run" and merged and
                    isinstance(merged[-1], list) and merged[-1][:2] == child[:2]):
                merged[-1][2].extend(child[2])
            else:
                merged.append(child)
        for item in merged:
            if isinstance(item, list) and item[0] == "styled-run" and all(isinstance(x, str) for x in item[2]):
                item[2] = ["".join(item[2])]
        return [key, attrs, merged]
    return combine_runs(visit(element)[0])


def _math_text(tree):
    if isinstance(tree, str):
        return tree
    name, attrs, children = tree
    fields = {child[0]: child for child in children if isinstance(child, list)}
    def part(key):
        return _math_text(fields[key]) if key in fields else ""
    def property_char(group, key, default):
        for item in fields.get(group, ["", [], []])[2]:
            if isinstance(item, list) and item[0] == key:
                return dict(item[1]).get("val", default)
        return default
    if name == "f":
        return "(" + part("num") + ")/(" + part("den") + ")"
    if name in {"sSup", "sSub", "sSubSup"}:
        return part("e") + ("_(" + part("sub") + ")" if "sub" in fields else "") + (
            "^(" + part("sup") + ")" if "sup" in fields else "")
    if name == "rad":
        return ("root[" + part("deg") + "]" if part("deg") else "√") + "(" + part("e") + ")"
    if name == "nary":
        operator = property_char("naryPr", "chr", "∫")
        return operator + ("_(" + part("sub") + ")" if part("sub") else "") + (
            "^(" + part("sup") + ")" if part("sup") else "") + "(" + part("e") + ")"
    if name == "d":
        arguments = [_math_text(c) for c in children if isinstance(c, list) and c[0] == "e"]
        return (property_char("dPr", "begChr", "(") + property_char("dPr", "sepChr", "|").join(arguments) +
                property_char("dPr", "endChr", ")"))
    if name == "func":
        return part("fName") + "(" + part("e") + ")"
    if name == "m":
        return "[" + "; ".join(_math_text(c) for c in children if isinstance(c, list) and c[0] == "mr") + "]"
    if name == "mr":
        return ", ".join(_math_text(c) for c in children if isinstance(c, list) and c[0] == "e")
    if name.endswith("Pr"):
        return ""
    return "".join(_math_text(child) for child in children)


def _tokens(chunks):
    result, pending = [], []
    for chunk in chunks:
        if isinstance(chunk, str):
            if chunk:
                pending.append(chunk)
        else:
            if pending:
                result.append({"type": "text", "value": "".join(pending)})
                pending.clear()
            result.append(chunk)
    if pending:
        result.append({"type": "text", "value": "".join(pending)})
    return result


class _Reader:
    def __init__(self, package, view):
        self.pkg, self.view = package, view
        self.stories, self.diagnostics = {}, []
        self.diagnostic_keys = set()
        self.sections = []
        self.final_section = False
        self.note_ids = {"footnote": {}, "endnote": {}}
        self.block_count = self.characters = self.visits = 0

    def warn(self, code, story, locator, message):
        key = (code, story, locator, message)
        if key in self.diagnostic_keys:
            return
        if len(self.diagnostics) >= 1_000:
            if len(self.diagnostics) == 1_000:
                self.diagnostics.append(dict(code="diagnostic-limit", story="", locator="",
                                             message="Additional diagnostics were suppressed."))
            return
        self.diagnostic_keys.add(key)
        self.diagnostics.append(dict(code=code, story=story, locator=locator, message=message))

    def visible(self, elem):
        return elem.tag not in (OUTGOING if self.view == "accepted" else INCOMING)

    def visit(self):
        self.visits += 1
        if self.visits > 1_000_000:
            raise DocxError("Referenced story traversal limit exceeded.")

    def linked(self, rel, owner, kind, story):
        if rel is None or not _is_type(rel, kind):
            self.warn("invalid-story-relationship", story, "", "Missing or mistyped " + kind + " relationship.")
            return None
        if rel.get("TargetMode", "Internal") != "Internal":
            self.warn("external-story", story, "", "External " + kind + " targets are not opened.")
            return None
        part = self.pkg.internal(owner, rel)
        if not part:
            self.warn("unavailable-story-part", story, "", "Missing or invalid internal " + kind + " target.")
        return part

    def note(self, kind, id_, story, loc):
        if not id_:
            self.warn("missing-note-id", story, loc, "Note reference lacks an identifier.")
            return None
        ids = self.note_ids[kind]
        if id_ not in ids:
            if len(ids) >= MAX_STORIES:
                raise DocxError("Referenced note-count limit exceeded.")
            ids[id_] = f"{kind}:{len(ids) + 1}"
        return ids[id_]

    def story(self, key, part, root):
        if len(self.stories) >= MAX_STORIES:
            raise DocxError("Referenced story-count limit exceeded.")
        blocks = []
        self.stories[key] = blocks
        story = _Story(self, key, part, blocks)
        story.blocks(root, "")
        if story.fields:
            self.warn("unclosed-field", key, "", "A complex field has no closing delimiter.")

    def read(self):
        mains = self.pkg.related("", "officeDocument")
        main = self.pkg.internal("", mains[0]) if len(mains) == 1 else None
        if not main:
            raise DocxError("Expected one internal officeDocument relationship.")
        root = self.pkg.xml(main)
        body = root.find(W + "body")
        if root.tag != W + "document" or body is None:
            raise DocxError("Expected a WordprocessingML document with a body.")
        self.story("body", main, body)
        if any(rel.get("Type", "").endswith("/vbaProject") for rel in self.pkg.relationships(main).values()):
            self.warn("macro-project-ignored", "body", "", "An embedded macro project was not opened.")
        if self.sections and not self.final_section:
            self.sections.append(None)
        self.read_sections(main)
        for kind, ids in self.note_ids.items():
            if not ids:
                continue
            rels = self.pkg.related(main, kind + "s")
            part = self.linked(rels[0] if len(rels) == 1 else None, main, kind + "s", "body")
            if not part:
                continue
            container = self.pkg.xml(part)
            if container.tag != W + kind + "s":
                self.warn("wrong-note-root", "body", "", "Unexpected root in the " + kind + " part.")
                continue
            notes = {}
            for item in container.findall(W + kind):
                if item.get(W + "type", "normal") == "normal":
                    id_ = item.get(W + "id")
                    if id_ in notes:
                        raise DocxError("Duplicated note identifier in referenced part.")
                    notes[id_] = item
            for id_, key in list(ids.items()):
                if id_ in notes:
                    self.story(key, part, notes[id_])
                else:
                    self.warn("missing-note", key, "", "Referenced note definition is absent.")
        return {"revision_view": self.view, "stories": self.stories, "diagnostics": self.diagnostics}

    def read_sections(self, main):
        even = False
        if any(s is not None and any(ref.get(W + "type") == "even" for ref in s) for s in self.sections):
            settings = self.pkg.related(main, "settings")
            if settings:
                part = self.linked(settings[0], main, "settings", "body")
                if part:
                    even = _toggle(self.pkg.xml(part).find(W + "evenAndOddHeaders"))
        inherited = {}
        relations = self.pkg.relationships(main)
        for index, elem in enumerate(self.sections, 1):
            first = elem is not None and _toggle(elem.find(W + "titlePg"))
            for ref in elem if elem is not None else ():
                if ref.tag not in {W + "headerReference", W + "footerReference"}:
                    continue
                kind = _name(ref.tag).removesuffix("Reference")
                slot = ref.get(W + "type", "default")
                if slot not in {"default", "even", "first"}:
                    self.warn("unknown-section-slot", "body", f"section[{index}]", "Unknown header/footer variant.")
                    continue
                inherited[kind, slot] = ref.get(R + "id")
            for (kind, slot), rid in sorted(inherited.items()):
                if (slot == "first" and not first) or (slot == "even" and not even):
                    continue
                key = f"{kind}:s{index}:{slot}"
                part = self.linked(relations.get(rid), main, kind, key)
                if part:
                    root = self.pkg.xml(part)
                    if root.tag == W + ("hdr" if kind == "header" else "ftr"):
                        self.story(key, part, root)
                    else:
                        self.warn("wrong-story-root", key, "", "Referenced part has the wrong Word story root.")


class _Story:
    def __init__(self, reader, key, part, target):
        self.r, self.key, self.part, self.target = reader, key, part, target
        self.fields = []
        self.field_prefixes = []
        self.inside_link = False

    def warn(self, code, loc, message):
        self.r.warn(code, self.key, loc, message)

    def children(self, parent, loc):
        for elem in parent:
            self.r.visit()
            if not self.r.visible(elem):
                continue
            if elem.tag in INCOMING | OUTGOING | {W + "sdtContent", W + "customXml", W + "smartTag"}:
                yield from self.children(elem, loc)
            elif elem.tag == W + "sdt":
                if elem.find(".//" + W + "dataBinding") is not None:
                    self.warn("data-bound-control", loc, "Only the stored content of a data-bound control is read.")
                inner = elem.find(W + "sdtContent")
                if inner is not None:
                    yield from self.children(inner, loc)
            elif elem.tag == MC + "AlternateContent":
                fallback = elem.find(MC + "Fallback")
                self.warn("alternate-content", loc, "Only the compatibility fallback is supported.")
                if fallback is not None:
                    yield from self.children(fallback, loc)
            else:
                yield elem

    def add(self, kind, loc, style="", tokens=None):
        tokens = tokens or []
        display = "".join(t.get("text", t.get("value", "")) for t in tokens)
        self.r.block_count += 1
        self.r.characters += len(style) + sum(len(value) for token in tokens for value in token.values()
                                             if isinstance(value, str))
        if self.r.block_count > MAX_BLOCKS or self.r.characters > 16 * MIB:
            raise DocxError("Expanded story output limit exceeded.")
        self.target.append(dict(kind=kind, locator=loc, style=style, text=display, tokens=tokens))

    def section(self, elem, final):
        if self.r.view == "original":
            old = elem.find(W + "sectPrChange/" + W + "sectPr")
            if old is not None:
                elem = old
        self.r.sections.append(elem)
        self.r.final_section = final

    def blocks(self, parent, prefix):
        counts = Counter()
        pending = None
        def flush():
            nonlocal pending
            if pending is not None:
                self.add("paragraph", pending[0], pending[1], _tokens(pending[2]))
                pending = None
        for elem in self.children(parent, prefix):
            tag = elem.tag
            if tag == W + "sectPr" and self.key == "body" and not prefix:
                self.section(elem, True)
                continue
            if tag not in {W + "p", W + "tbl", W + "tr", W + "tc"}:
                self.ignored(elem, prefix)
                continue
            short = _name(tag)
            props = _properties(elem, {"p": "pPr", "tbl": "tblPr", "tr": "trPr", "tc": "tcPr"}[short], self.r.view)
            direct_props = elem.find(W + {"p": "pPr", "tbl": "tblPr", "tr": "trPr", "tc": "tcPr"}[short])
            if short in {"tr", "tc"} and direct_props is not None:
                masks = ({"tr": {"del", "moveFrom"}, "tc": {"cellDel"}} if self.r.view == "accepted"
                         else {"tr": {"ins", "moveTo"}, "tc": {"cellIns"}})
                if any(_name(child.tag) in masks[short] for child in direct_props):
                    continue
            counts[short] += 1
            loc = (prefix + "/" if prefix else "") + f"{short}[{counts[short]}]"
            if short == "p":
                style = _val(props, "pStyle")
                if pending is None:
                    pending = [loc, style, []]
                pending[1] = style
                if props is not None:
                    sect = props.find(W + "sectPr")
                    if sect is not None and self.key == "body" and not prefix:
                        self.section(sect, False)
                    numbering = props.find(W + "numPr")
                    if numbering is not None:
                        pending[2].append({"type": "numbering", "numId": _val(numbering, "numId"),
                                           "level": _val(numbering, "ilvl", "0")})
                        self.warn("numbering-not-expanded", loc, "Automatic list labels are not expanded.")
                for child in self.children(elem, loc):
                    self.inline(child, loc, pending[2])
                mark = direct_props.find(W + "rPr") if direct_props is not None else None
                removed = OUTGOING if self.r.view == "accepted" else INCOMING
                if mark is None or not any(child.tag in removed for child in mark):
                    flush()
                continue
            flush()
            if short == "tbl":
                self.add("table", loc, _val(props, "tblStyle"))
            elif short == "tr":
                tokens = []
                for label in ("gridBefore", "gridAfter"):
                    value = _val(props, label, "0")
                    if value != "0":
                        tokens.append({"type": label, "columns": value})
                self.add("row", loc, tokens=tokens)
            else:
                tokens = []
                if _val(props, "gridSpan", "1") != "1":
                    tokens.append({"type": "gridSpan", "columns": _val(props, "gridSpan")})
                if props is not None:
                    for label in ("vMerge", "hMerge"):
                        if props.find(W + label) is not None:
                            tokens.append({"type": label, "state": _val(props, label, "continue")})
                    if props.find(W + "cellMerge") is not None:
                        self.warn("cell-merge-revision", loc, "Historical grid merge geometry is not reconstructed.")
                self.add("cell", loc, tokens=tokens)
            self.blocks(elem, loc)
        flush()

    def ignored(self, elem, loc):
        tag = elem.tag
        if tag == W + "rPr" and len(elem):
            self.warn("run-formatting-not-compared", "", "Direct run formatting and its history are not compared.")
            return
        if tag in {W + n for n in ("pPr", "tblPr", "trPr", "tcPr", "tblGrid", "rPr", "customXmlPr", "smartTagPr", "sectPr")}:
            return
        if tag in {W + n for n in ("bookmarkStart", "bookmarkEnd", "proofErr", "permStart", "permEnd",
                                   "lastRenderedPageBreak", "moveFromRangeStart", "moveFromRangeEnd", "moveToRangeStart", "moveToRangeEnd")}:
            return
        local = _name(tag)
        if tag in {W + "drawing", W + "pict", W + "object", W + "txbxContent", W + "altChunk"}:
            self.warn("unsupported-" + local, loc, "Embedded or alternate content was not rendered.")
        elif local in {"commentReference", "commentRangeStart", "commentRangeEnd"}:
            self.warn("comments-not-compared", loc, "Comment threads are outside the compared stories.")
        else:
            self.warn("unhandled-element", loc, "Skipped element " + local + ".")

    def figures(self, drawing, loc):
        found = False
        for place in self.children(drawing, loc):
            if place.tag not in {WP + "inline", WP + "anchor"}:
                self.warn(
                    "unsupported-drawing",
                    loc,
                    "Drawing uses an unsupported placement or child.",
                )
                continue
            found = True
            data = place.find(A + "graphic/" + A + "graphicData")
            picture = data.find(PIC + "pic") if data is not None else None
            if picture is None or data.get("uri", PIC[1:-1]) not in {
                PIC[1:-1],
                "http://purl.oclc.org/ooxml/drawingml/picture",
            }:
                self.warn(
                    "unsupported-drawing-graphic",
                    loc,
                    "This graphic is not a plain DrawingML picture.",
                )
                continue
            fill = picture.find(PIC + "blipFill")
            blip = fill.find(A + "blip") if fill is not None else None
            embed = blip.get(R + "embed") if blip is not None else None
            link = blip.get(R + "link") if blip is not None else None
            if link:
                message = (
                    "Only the embedded copy is compared."
                    if embed
                    else "No embedded copy is available."
                )
                self.warn(
                    "linked-figure",
                    loc,
                    "Linked picture content is not opened. " + message,
                )
            if not embed:
                if not link:
                    self.warn(
                        "missing-figure-source",
                        loc,
                        "Picture has no embedded image relationship.",
                    )
                continue
            rel = self.r.pkg.relationships(self.part).get(embed)
            if rel is None or not _is_type(rel, "image"):
                self.warn(
                    "invalid-figure-relationship",
                    loc,
                    "Embedded image relationship is missing or mistyped.",
                )
                continue
            if rel.get("TargetMode", "Internal") != "Internal":
                self.warn(
                    "external-figure", loc, "An external image target was not opened."
                )
                continue
            part = self.r.pkg.internal(self.part, rel)
            if part is None:
                self.warn(
                    "unavailable-figure-part",
                    loc,
                    "The internal image target is missing or invalid.",
                )
                continue
            kind = self.r.pkg.media_type(part)
            if kind not in RASTER_TYPES:
                self.warn(
                    "unsupported-figure-content-type"
                    if kind
                    else "missing-figure-content-type",
                    loc,
                    "No supported raster content type is declared for this picture.",
                )
                continue
            digest = self.r.pkg.image_digest(part, kind)
            if digest is None:
                self.warn(
                    "figure-signature-mismatch",
                    loc,
                    "The stored bytes lack the declared raster signature.",
                )
                continue
            properties = place.find(WP + "docPr")
            inner = picture.find(PIC + "nvPicPr/" + PIC + "cNvPr")

            def description(key):
                fallback = inner.get(key, "") if inner is not None else ""
                return (
                    properties.get(key, fallback)
                    if properties is not None
                    else fallback
                )

            extent = place.find(WP + "extent")

            def dimension(key):
                value = extent.get(key, "") if extent is not None else ""
                if (
                    value.isascii()
                    and value.isdigit()
                    and len(value) <= 16
                    and int(value) <= 27_273_042_316_900
                ):
                    return int(value)
                self.warn(
                    "unknown-figure-extent",
                    loc,
                    "A placement dimension is missing or invalid.",
                )
                return None

            if place.tag == WP + "anchor":
                self.warn(
                    "figure-anchor-layout",
                    loc,
                    "Floating position, wrapping and z-order are not compared.",
                )
            crop = fill.find(A + "srcRect")
            transform = picture.find(PIC + "spPr/" + A + "xfrm")
            geometry = picture.find(PIC + "spPr/" + A + "prstGeom")
            has_effects = any(child.tag != A + "extLst" for child in blip)
            has_alternate = any(_name(node.tag) == "svgBlip" for node in blip.iter())
            if (
                has_effects
                or has_alternate
                or (crop is not None and any(v != "0" for v in crop.attrib.values()))
                or (
                    transform is not None
                    and any(
                        transform.get(k, "0") not in {"0", "false"}
                        for k in ("rot", "flipH", "flipV")
                    )
                )
                or (geometry is not None and geometry.get("prst", "rect") != "rect")
            ):
                self.warn(
                    "figure-rendering-not-compared",
                    loc,
                    "The embedded raster is compared; effects, crop, transforms and alternate artwork are not rendered.",
                )
            yield {
                "type": "figure",
                "text": "[图片]",
                "sha256": digest,
                "content_type": kind,
                "alt": description("descr"),
                "title": description("title"),
                "placement": _name(place.tag),
                "width_emu": dimension("cx"),
                "height_emu": dimension("cy"),
            }
        if not found:
            self.warn(
                "unsupported-drawing",
                loc,
                "No supported inline or anchored picture placement was found.",
            )

    def inline(self, elem, loc, chunks):
        tag = elem.tag
        if tag == W + "fldChar":
            action = elem.get(W + "fldCharType")
            if action == "begin":
                self.fields.append(False)
                self.field_prefixes.append("")
                self.warn("cached-field", loc, "Only stored field results are compared; field instructions are not executed.")
            elif action == "separate" and self.fields:
                if FIELD.match(self.field_prefixes[-1]):
                    self.warn("complex-hyperlink-field", loc, "Only the cached label of a complex HYPERLINK field is read.")
                self.fields[-1] = True
            elif action == "end" and self.fields:
                self.fields.pop()
                self.field_prefixes.pop()
            else:
                self.warn("unmatched-field-delimiter", loc, "Unexpected field delimiter.")
            return
        if tag in {W + "r", W + "fldSimple", M + "oMathPara", W + "hyperlink"}:
            marker = None
            if tag == W + "fldSimple":
                instruction = elem.get(W + "instr", "")
                if FIELD.match(instruction):
                    marker = simple_field(instruction)
                    if marker is None:
                        self.warn("unsupported-hyperlink-field", loc, "This HYPERLINK field form is not resolved; only its cached label is read.")
                else:
                    self.warn("cached-field", loc, "Only stored field results are compared; field instructions are not executed.")
            elif tag == W + "hyperlink" and all(self.fields):
                marker = self.hyperlink(elem, loc)
            if marker and self.inside_link:
                self.warn("nested-hyperlink", loc, "Nested link destinations are not interpreted; text belongs to the outer link.")
                marker = None
            if not all(self.fields):
                marker = None
            if marker:
                self.inside_link = True
                chunks.append(marker)
            for child in self.children(elem, loc):
                self.inline(child, loc, chunks)
            if marker:
                chunks.append({"type": "link-end"})
                self.inside_link = False
            return
        if tag in {W + "instrText", W + "delInstrText"} and self.fields and not self.fields[-1]:
            if tag == W + "instrText" or self.r.view == "original":
                self.field_prefixes[-1] += (elem.text or "")[:max(0, 100 - len(self.field_prefixes[-1]))]
            return
        if tag in {W + "instrText", W + "delInstrText", M + "oMathParaPr"} or not all(self.fields):
            return
        if tag == W + "t" or (tag == W + "delText" and self.r.view == "original"):
            chunks.append(elem.text or "")
        elif tag == W + "delText":
            return
        elif tag == W + "tab":
            chunks.append({"type": "tab", "value": "\t"})
        elif tag in {W + "br", W + "cr"}:
            chunks.append({"type": "break", "kind": elem.get(W + "type", "textWrapping"), "value": "\n"})
        elif tag in {W + "noBreakHyphen", W + "softHyphen"}:
            chunks.append("‑" if tag == W + "noBreakHyphen" else "\u00ad")
        elif tag in {W + "footnoteReference", W + "endnoteReference"}:
            kind = _name(tag).removesuffix("Reference")
            if self.key.startswith(("footnote:", "endnote:")):
                self.warn("nested-note", loc, "Nested note references are unsupported.")
                return
            key = self.r.note(kind, elem.get(W + "id"), self.key, loc)
            if key:
                chunks.append({"type": "note", "story": key, "text": "[" + key + "]"})
        elif tag in {W + "footnoteRef", W + "endnoteRef"}:
            return
        elif tag == W + "sym":
            font, char = elem.get(W + "font", ""), elem.get(W + "char", "")
            chunks.append({"type": "symbol", "font": font, "char": char, "text": f"[{font}:{char}]"})
        elif tag == W + "drawing":
            chunks.extend(self.figures(elem, loc))
        elif tag == M + "oMath":
            tree = _math_tree(elem, self.r.view, self.r.visit)
            encoded = json.dumps(tree, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            chunks.append({"type": "math", "text": _math_text(tree), "fingerprint": hashlib.sha256(encoded).hexdigest()})
        else:
            self.ignored(elem, loc)

    def hyperlink(self, elem, loc):
        anchor = elem.get(W + "anchor", "")
        record = {"type": "link-start", "target": "", "anchor": anchor, "mode": "bookmark" if anchor else "document"}
        if elem.get(W + "docLocation"):
            record["doc_location"] = elem.get(W + "docLocation")
        rid = elem.get(R + "id")
        if rid:
            rel = self.r.pkg.relationships(self.part).get(rid, {})
            mode = rel.get("TargetMode", "Internal")
            if _is_type(rel, "hyperlink") and mode in ("External", "Internal") and rel.get("Target"):
                record.update(target=rel["Target"], mode="external" if mode == "External" else "package")
            else:
                self.warn("invalid-hyperlink", loc, "Hyperlink relationship is missing, mistyped or has no valid target mode or value.")
                record.update(mode="unresolved", anchor="")
        return record


def read_docx(source, *, revision_view="accepted"):
    """Return ordered blocks in each referenced story and explicit extraction diagnostics."""
    if revision_view not in {"accepted", "original"}:
        raise ValueError("revision_view must be 'accepted' or 'original'.")
    if isinstance(source, (bytes, bytearray, memoryview)):
        if memoryview(source).nbytes > MAX_PACKAGE:
            raise DocxError("Package size limit exceeded.")
        data = bytes(source)
    else:
        with open(source, "rb") as stream:
            data = stream.read(MAX_PACKAGE + 1)
        if len(data) > MAX_PACKAGE:
            raise DocxError("Package size limit exceeded.")
    try:
        # ZipFile normally builds its full central-directory object list first.
        # Check the small non-ZIP64 directory bounds before allocating that list.
        end = len(data)
        while True:
            end = data.rfind(b"PK\x05\x06", max(0, len(data) - 65_557), end)
            if end < 0:
                raise DocxError("Invalid ZIP end record.")
            if end + 22 <= len(data):
                fields = struct.unpack_from("<4s4H2IH", data, end)
                if end + 22 + fields[-1] == len(data):
                    break
        if fields[4] > 8_192 or fields[5] > 4 * MIB or fields[1] or fields[2]:
            raise DocxError("Unsupported ZIP directory size, member count, or split archive.")
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return _Reader(_Package(archive), revision_view).read()
    except (zipfile.BadZipFile, NotImplementedError, zlib.error) as error:
        raise DocxError("Unsupported or invalid ZIP package.") from error
