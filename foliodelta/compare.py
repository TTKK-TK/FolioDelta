"""Compare the ordered, locator-addressed structures returned by read_docx."""

from bisect import bisect_left
from collections import Counter, defaultdict, deque
from difflib import SequenceMatcher
from functools import lru_cache
from hashlib import sha256
from itertools import chain
import json
import unicodedata
from .links import changed_fields as link_changes, records as link_records


KINDS = {"p": "paragraph", "tbl": "table", "tr": "row", "tc": "cell"}
MAX_GAP_CELLS = 12_000
TOTAL_GAP_CELLS = 220_000
MAX_HIGHLIGHT_CELLS = 120_000
TOTAL_HIGHLIGHT_CELLS = 2_000_000
MAX_HIGHLIGHT_RUNS = 48


def _norm(text):
    return unicodedata.normalize("NFC", text.replace("\r\n", "\n").replace("\r", "\n"))


def _encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _sample(text, limit=160):
    if len(text) <= limit:
        return text
    n = limit // 3
    mid = (len(text) - n) // 2
    return text[:n] + " " + text[mid:mid+n] + " " + text[-n:]


def _figure_fields(before, after):
    left = [t for t in (before or {}).get("tokens", []) if t.get("type") == "figure"]
    right = [t for t in (after or {}).get("tokens", []) if t.get("type") == "figure"]
    if len(left) != len(right):
        return ["count"]
    keys = (
        "sha256",
        "content_type",
        "alt",
        "title",
        "placement",
        "width_emu",
        "height_emu",
    )
    changed = [
        key
        for key in keys
        if any(a.get(key) != b.get(key) for a, b in zip(left, right))
    ]
    return changed or ["position"]


class _Node:
    __slots__ = ("kind", "block", "children", "text", "prose", "style", "math", "structure",
                 "figures", "figure_offsets", "math_offsets", "structure_offsets", "links", "key", "preview")

    def __init__(self, kind):
        self.kind = kind
        self.block = None
        self.children = []

    def finish(self):
        block = self.block or {}
        self.text = _norm(block.get("text", ""))
        self.style = block.get("style") or ""
        self.links = link_records(block) if any(t.get("type") == "link-start" for t in block.get("tokens", [])) else []
        math, structure, math_offsets, structure_offsets = [], [], [], []
        figures, figure_offsets, nonfigure_parts = [], [], []
        offset = 0
        text_parts = []
        for token in block.get("tokens", []):
            kind = token.get("type")
            if kind in ("link-start", "link-end"):
                continue
            value = token.get("text", token.get("value", ""))
            if kind != "figure":
                nonfigure_parts.append(value)
            if kind == "text":
                text_parts.append(value)
                continue
            # Word may split a single word (even a combining character) across
            # text runs. Join consecutive literal runs before measuring offsets.
            offset += len(_norm("".join(text_parts)))
            text_parts = []
            value = _norm(value)
            if kind == "math":
                math.append(token.get("fingerprint", value))
                math_offsets.append(offset)
            elif kind == "figure":
                figures.append(_encode({k: v for k, v in token.items() if k not in ("type", "text")}).decode())
                figure_offsets.append(offset)
            elif kind != "text":
                structure.append(_encode({k: v for k, v in token.items() if k not in ("text", "value")}).decode())
                structure_offsets.append(offset)
            offset += len(value)
        self.math, self.math_offsets = tuple(math), tuple(math_offsets)
        self.figures, self.figure_offsets = tuple(figures), tuple(figure_offsets)
        self.prose = _norm("".join(nonfigure_parts)) if figures else self.text
        self.structure, self.structure_offsets = tuple(structure), tuple(structure_offsets)
        identity = [self.kind, self.text, self.math, self.math_offsets, self.figures, self.figure_offsets,
                    self.structure, self.structure_offsets]
        if self.links:
            identity.append(self.links)
        digest = sha256(_encode(identity))
        # Child digests are fixed-width. Locator shifts and style-only changes
        # therefore do not disturb the identities used for ordered anchors.
        for child in self.children:
            digest.update(child.key)
        self.key = digest.digest()
        hints = [_sample(self.text)]
        if self.children:
            count = min(12, len(self.children))
            indices = [0] if count == 1 else [i*(len(self.children)-1)//(count-1) for i in range(count)]
            hints.extend(_sample(self.children[i].preview, 36) for i in indices)
        self.preview = _sample(" ".join(x for x in hints if x))


def _shingles(preview):
    text = " ".join(preview.casefold().split())
    return {text[i:i+2] for i in range(len(text)-1)} if len(text) > 1 else {text} if text else set()


def _tree(blocks):
    if not isinstance(blocks, list) or len(blocks) > 100_000:
        raise ValueError("Expected an ordered story with at most 100,000 blocks.")
    root = _Node("story")
    nodes = {"": root}
    for block in blocks:
        locator = block["locator"]
        parts = locator.split("/")
        if not locator or len(parts) > 128:
            raise ValueError("Invalid or overly nested block locator.")
        prefix, parent = "", root
        for part in parts:
            prefix = prefix + "/" + part if prefix else part
            if prefix not in nodes:
                short, bracket, index = part.partition("[")
                if short not in KINDS or not bracket or not index.endswith("]") or not index[:-1].isdigit():
                    raise ValueError("Invalid block locator: " + part[:80])
                current = _Node(KINDS[short])
                nodes[prefix] = current
                parent.children.append(current)
            parent = nodes[prefix]
        if parent.kind != block["kind"] or parent.block is not None:
            raise ValueError("Duplicate locator or inconsistent structural kind: " + locator[:100])
        parent.block = block
    # Parents are inserted before children, even when an input omits markers.
    for node in reversed(nodes.values()):
        node.finish()
    return root


def _lis(values):
    """One deterministic longest increasing subsequence and length ending at each item."""
    tails, ends, previous, lengths = [], [], [], []
    for i, value in enumerate(values):
        rank = bisect_left(tails, value)
        previous.append(ends[rank-1] if rank else -1)
        lengths.append(rank + 1)
        if rank == len(tails):
            tails.append(value)
            ends.append(i)
        else:
            tails[rank], ends[rank] = value, i
    out = []
    current = ends[-1] if ends else -1
    while current >= 0:
        out.append(current)
        current = previous[current]
    return out[::-1], lengths


def _similarity(left, right, shingles):
    if left.kind != right.kind:
        return 0
    if left.preview and left.preview == right.preview:
        return 24
    a, b = shingles(left.preview), shingles(right.preview)
    if a and b:
        overlap = len(a & b)
        if 4 * overlap >= min(len(a), len(b)) and 8 * overlap >= len(a) + len(b):
            return 5 + 30 * overlap // (len(a) + len(b))
    return 0


def _small_gap(left, right, xs, ys, shingles):
    m, n = len(xs), len(ys)
    previous = [0] * (n+1)
    route = bytearray((m+1) * (n+1))
    exact_reward = 32 * (min(m, n) + 1)
    for i, old in enumerate(xs, 1):
        current = [0] * (n+1)
        a = left[old]
        for j, new in enumerate(ys, 1):
            b = right[new]
            if previous[j] >= current[j-1]:
                best, direction = previous[j], 1
            else:
                best, direction = current[j-1], 2
            score = exact_reward if a.key == b.key else _similarity(a, b, shingles)
            if not score and m == n and i == j and a.kind == b.kind:
                # A same-kind replacement between two established boundaries.
                score = 1
            if score and previous[j-1] + score >= best:
                best, direction = previous[j-1] + score, 3
            current[j] = best
            route[i*(n+1)+j] = direction
        previous = current
    result = []
    i, j = m, n
    while i and j:
        direction = route[i*(n+1)+j]
        if direction == 3:
            result.append((xs[i-1], ys[j-1]))
            i -= 1
            j -= 1
        elif direction == 1:
            i -= 1
        else:
            j -= 1
    return result[::-1]


def _large_gap(left, right, xs, ys, shingles):
    # Pair equal occurrences in order, then retain a monotone subsequence.
    # Only compare modified blocks in corresponding slots of equal-sized gaps.
    candidates = defaultdict(deque)
    for j, new in enumerate(ys):
        candidates[right[new].key].append(j)
    options = []
    for i, old in enumerate(xs):
        same = candidates.get(left[old].key)
        if same:
            options.append((i, same.popleft()))
    keep, _ = _lis([j for _, j in options])
    anchors = [options[i] for i in keep]
    result = []
    start_a = start_b = 0
    for stop_a, stop_b in [*anchors, (len(xs), len(ys))]:
        if stop_a-start_a == stop_b-start_b:
            for i, j in zip(range(start_a, stop_a), range(start_b, stop_b)):
                if _similarity(left[xs[i]], right[ys[j]], shingles):
                    result.append((xs[i], ys[j]))
        if stop_a < len(xs):
            result.append((xs[stop_a], ys[stop_b]))
        start_a, start_b = stop_a+1, stop_b+1
    return result


def _gap(left, right, xs, ys, budget):
    if not xs or not ys:
        return []
    result = []
    first = 0
    while first < min(len(xs), len(ys)) and left[xs[first]].key == right[ys[first]].key:
        result.append((xs[first], ys[first]))
        first += 1
    m, n = len(xs), len(ys)
    suffix = []
    while m > first and n > first and left[xs[m-1]].key == right[ys[n-1]].key:
        m -= 1
        n -= 1
        suffix.append((xs[m], ys[n]))
    a, b = xs[first:m], ys[first:n]
    if a and b:
        cost = len(a)*len(b)
        if cost <= min(MAX_GAP_CELLS, budget["cells"]):
            budget["cells"] -= cost
            result.extend(_small_gap(left, right, a, b, budget["shingles"]))
        else:
            budget["fallbacks"] += 1
            result.extend(_large_gap(left, right, a, b, budget["shingles"]))
    return result + suffix[::-1]


def _alignment(left, right, budget):
    if len(left) == len(right) and all(a.key == b.key for a, b in zip(left, right)):
        return {i: i for i in range(len(left))}, set(), set(), set()
    old_counts = Counter(node.key for node in left)
    new_counts = Counter(node.key for node in right)
    positions = {node.key: j for j, node in enumerate(right) if new_counts[node.key] == 1}
    candidates = [(i, positions[node.key]) for i, node in enumerate(left)
                  if old_counts[node.key] == 1 and node.key in positions]
    # A single identifiable table still anchors its surrounding paragraphs
    # after a row edit changes that table's complete subtree fingerprint.
    for kind in ("table", "row", "cell"):
        old = [i for i, node in enumerate(left) if node.kind == kind]
        new = [j for j, node in enumerate(right) if node.kind == kind]
        if len(old) == len(new) == 1:
            i, j = old[0], new[0]
            if left[i].key != right[j].key and _similarity(left[i], right[j], budget["shingles"]) >= 9:
                candidates.append((i, j))
    candidates.sort()
    forward = [j for _, j in candidates]
    keep, ends = _lis(forward)
    _, reversed_starts = _lis([-j for j in reversed(forward)])
    starts = reversed_starts[::-1]
    stable = set(keep)
    pairs = {}
    reserved_a, reserved_b, moves, uncertain_a, uncertain_b = set(), set(), set(), set(), set()
    for k, (i, j) in enumerate(candidates):
        if k in stable:
            pairs[i] = j
            continue
        reserved_a.add(i)
        reserved_b.add(j)
        # A unique paragraph excluded from every longest ordered chain must
        # cross the other unique anchors. A simple two-way swap is ambiguous.
        node = left[i]
        identifiable = node.kind == "paragraph" and (node.text.strip() or node.math or node.structure)
        if identifiable and ends[k] + starts[k] - 1 < len(keep):
            pairs[i] = j
            moves.add(i)
        else:
            uncertain_a.add(i)
            uncertain_b.add(j)
    start_a = start_b = 0
    for end_a, end_b in chain((candidates[k] for k in keep), [(len(left), len(right))]):
        xs = [i for i in range(start_a, end_a) if i not in reserved_a]
        ys = [j for j in range(start_b, end_b) if j not in reserved_b]
        pairs.update(_gap(left, right, xs, ys, budget))
        start_a, start_b = end_a+1, end_b+1
    for i, node in enumerate(left):
        if i not in pairs and new_counts[node.key] and max(old_counts[node.key], new_counts[node.key]) > 1:
            uncertain_a.add(i)
    used = set(pairs.values())
    for j, node in enumerate(right):
        if j not in used and old_counts[node.key] and max(old_counts[node.key], new_counts[node.key]) > 1:
            uncertain_b.add(j)
    return pairs, moves, uncertain_a, uncertain_b


def _highlights(a, b, budget):
    """Raw Unicode string coordinates, including zero cost for an unchanged prefix/suffix."""
    empty = {"before": [], "after": [], "truncated": False}
    if a == b:
        return empty
    start = 0
    limit = min(len(a), len(b))
    while start < limit and a[start] == b[start]:
        start += 1
    ea, eb = len(a), len(b)
    while ea > start and eb > start and a[ea-1] == b[eb-1]:
        ea -= 1
        eb -= 1
    def coarse(truncated):
        return {"before": [[start, ea]] if start < ea else [],
                "after": [[start, eb]] if start < eb else [], "truncated": truncated}
    if start == ea or start == eb:
        return coarse(False)
    cost = (ea-start)*(eb-start)
    if cost > min(MAX_HIGHLIGHT_CELLS, budget["chars"]) or max(ea-start, eb-start) > 2048:
        return coarse(True)
    budget["chars"] -= cost
    matcher = SequenceMatcher(None, a[start:ea], b[start:eb], autojunk=False)
    for tag, x1, x2, y1, y2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        if x1 != x2:
            empty["before"].append([start+x1, start+x2])
        if y1 != y2:
            empty["after"].append([start+y1, start+y2])
        if max(len(empty["before"]), len(empty["after"])) > MAX_HIGHLIGHT_RUNS:
            return coarse(True)
    return empty


def compare_documents(before, after, *, include_equal=False):
    """Compare each story independently; return JSON-ready rows in revised order."""
    for document in (before, after):
        stories = document["stories"]
        if sum(map(len, stories.values())) > 100_000:
            raise ValueError("Document block limit exceeded.")
        if sum(len(block["text"]) for story in stories.values() for block in story) > 16 * 1024 * 1024:
            raise ValueError("Document text limit exceeded.")
    result = {
        "format": "foliodelta-comparison", "version": 1,
        "revision_views": {"before": before["revision_view"], "after": after["revision_view"]},
        "summary": {name: 0 for name in ("added", "removed", "modified", "moved", "equal")},
        "rows": [],
        "diagnostics": {"before": list(before.get("diagnostics", [])), "after": list(after.get("diagnostics", [])),
                        "comparison": []},
    }
    budget = {"cells": TOTAL_GAP_CELLS, "chars": TOTAL_HIGHLIGHT_CELLS, "fallbacks": 0,
              "shingles": lru_cache(maxsize=512)(_shingles)}

    def emit(story, old, new, action=None, ambiguous=False):
        a = old.block if old else None
        b = new.block if new else None
        if a is None and b is None:
            return
        different_links = link_changes(old.links if a else [], new.links if b else [], bool(a and b and old.text == new.text))
        changes = ["link"] if different_links else []
        if a is None:
            action = "added"
            if new.figures:
                changes.append("figure")
        elif b is None:
            action = "removed"
            if old.figures:
                changes.append("figure")
        else:
            same_text = old.text == new.text
            if old.prose != new.prose:
                changes.append("text")
            if old.style != new.style:
                changes.append("style")
            if old.math != new.math or (same_text and old.math_offsets != new.math_offsets):
                changes.append("math")
            if old.figures != new.figures or (old.prose == new.prose and old.figure_offsets != new.figure_offsets):
                changes.append("figure")
            if old.structure != new.structure or (same_text and old.structure_offsets != new.structure_offsets):
                changes.append("structure")
            action = action or ("modified" if changes else "equal")
        result["summary"][action] += 1
        if action == "equal" and not include_equal:
            return
        highlight = {"before": [], "after": [], "truncated": False}
        if "text" in changes or action in ("added", "removed"):
            highlight = _highlights(a["text"] if a else "", b["text"] if b else "", budget)
        entry = {
            "story": story, "kind": (b or a)["kind"], "change": action, "before": a, "after": b,
            "changes": changes, "text_changed": "text" in changes, "style_changed": "style" in changes,
            "math_changed": "math" in changes, "figure_changed": "figure" in changes, "structure_changed": "structure" in changes,
            "figure_fields": _figure_fields(a, b) if "figure" in changes else [],
            "link_changed": bool(different_links), "link_fields": different_links,
            "highlights": highlight, "move_ambiguous": ambiguous,
        }
        if different_links:
            entry["link_details"] = {"before": old.links if a else [], "after": new.links if b else []}
        result["rows"].append(entry)

    def unmatched(story, node, addition, ambiguous=False):
        emit(story, None if addition else node, node if addition else None, ambiguous=ambiguous)
        for child in node.children:
            unmatched(story, child, addition, ambiguous)

    def visit(story, left, right):
        pairs, moved, old_uncertain, new_uncertain = _alignment(left, right, budget)
        reverse = {j: i for i, j in pairs.items()}
        removals = defaultdict(list)
        before_new = len(right)
        for i in reversed(range(len(left))):
            if i in pairs:
                if i not in moved:
                    before_new = pairs[i]
            else:
                removals[before_new].append(i)
        for j in range(len(right)+1):
            for i in reversed(removals.get(j, ())):
                unmatched(story, left[i], False, i in old_uncertain)
            if j == len(right):
                break
            if j not in reverse:
                unmatched(story, right[j], True, j in new_uncertain)
                continue
            i = reverse[j]
            a, b = left[i], right[j]
            emit(story, a, b, "moved" if i in moved else None)
            if a.children or b.children:
                visit(story, a.children, b.children)

    stories = sorted(before["stories"].keys() | after["stories"].keys(), key=lambda key: (key != "body", key))
    for story in stories:
        left = _tree(before["stories"].get(story, []))
        right = _tree(after["stories"].get(story, []))
        prior = budget["fallbacks"]
        visit(story, left.children, right.children)
        if budget["fallbacks"] > prior:
            result["diagnostics"]["comparison"].append({
                "code": "bounded-alignment", "story": story, "locator": "",
                "message": f"{budget['fallbacks']-prior} large or anchor-poor region(s) used conservative alignment.",
            })
    return result
