"""Describe visible Word hyperlink spans. Targets are opaque document text."""

import re
import unicodedata

FIELD = re.compile(r"^\s*HYPERLINK\b", re.IGNORECASE)
ARG = re.compile(r'\s*(?:"([^"\r\n]*)"|([^\s"]+))')
MODES = {"external": "外部目标", "bookmark": "本文书签", "package": "包内关系", "document": "文档开头", "unresolved": "目标未解析"}

def target_text(value):
    """Make invisible format/control characters inspectable in human-facing destinations."""
    return "".join(f"⟦U+{ord(char):04X}⟧" if unicodedata.category(char) in ("Cc", "Cf") else char for char in value)


def _caption(parts):
    return unicodedata.normalize("NFC", "".join(parts).replace("\r\n", "\n").replace("\r", "\n"))


def simple_field(instruction):
    """Recognize a literal HYPERLINK with optional bookmark; never evaluate a field."""
    start = FIELD.match(instruction)
    if not start or len(instruction) > 4096 or any(c in instruction for c in "{}"):
        return None
    rest = instruction[start.end():].strip()
    args = []
    while rest:
        match = ARG.match(rest)
        if not match:
            return None
        if match.end() < len(rest) and not rest[match.end()].isspace():
            return None
        args.append(match.group(1) if match.group(1) is not None else match.group(2))
        rest = rest[match.end():].strip()
    address = bookmark = ""
    if args and not args[0].startswith("\\"):
        address = args.pop(0)
    if args:
        if len(args) != 2 or args[0].lower() != "\\l" or not args[1]:
            return None
        bookmark = args[1]
    if not address and not bookmark:
        return None
    return {"type": "link-start", "mode": "external" if address else "bookmark", "target": address, "anchor": bookmark}


def records(block):
    """Read balanced logical links from version 1 block tokens in document order."""
    active = None
    depth = 0
    offset = 0
    pieces = []
    out = []
    for token in (block or {}).get("tokens", []):
        kind = token.get("type")
        if kind == "link-start":
            if not depth:
                active = token
                offset += len(_caption(pieces))
                pieces.clear()
            depth += 1
        elif kind == "link-end":
            if not depth:
                continue
            depth -= 1
            if depth:
                continue
            label = _caption(pieces)
            target = active.get("target", "")
            anchor = active.get("anchor", "")
            mode = active.get("mode") or ("external" if target else "bookmark" if anchor else "document")
            # Word appends an explicitly stored subaddress to its relationship target.
            destination = target + ("#" + anchor if anchor else "")
            out.append({"label": label, "mode": mode, "destination": destination,
                        "doc_location": active.get("doc_location", ""), "start": offset, "end": offset + len(label)})
            offset += len(label)
            pieces.clear()
        else:
            pieces.append(token.get("text", token.get("value", "")))
    return out


def changed_fields(left, right, same_text):
    if len(left) != len(right):
        return ["count"]
    changes = [key for key in ("label", "mode", "destination", "doc_location")
               if any(a[key] != b[key] for a, b in zip(left, right))]
    if same_text and any((a["start"], a["end"]) != (b["start"], b["end"]) for a, b in zip(left, right)):
        changes.append("span")
    return changes
