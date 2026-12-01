"""Render a comparison as one offline, printable HTML document."""

from __future__ import annotations

import base64
import hashlib
from collections import Counter
from html import escape
from .links import MODES as LINK_MODES, records as link_records, target_text


_KINDS = {"added": "新增", "removed": "删除", "modified": "修改", "moved": "移动", "equal": "相同"}
_ASPECTS = {"text": "文字", "style": "样式", "math": "公式结构", "figure": "图片", "link": "超链接", "structure": "文档结构"}
_BLOCKS = {"paragraph": "段落", "p": "段落", "cell": "表格单元格", "table_cell": "表格单元格",
           "table-cell": "表格单元格", "table": "表格", "row": "表格行", "heading": "标题"}
_VIEWS = {"accepted": "接受修订后的内容", "original": "修订前的内容"}
_SERIES = {"before": "原稿", "after": "修订稿", "comparison": "对比"}
_STRUCTURE = {"gridBefore": "行首空列", "gridAfter": "行尾空列", "gridSpan": "横跨列数",
              "vMerge": "纵向合并", "hMerge": "横向合并", "break": "换行或分页", "tab": "制表符", "note": "注释引用"}


def _s(value):
    return "" if value is None else str(value)


def _e(value):
    return escape(_s(value), quote=True)


def _highlight(text, ranges, tag):
    """Offsets refer to Python code points in the unescaped text."""
    valid = []
    for r in ranges or ():
        if not isinstance(r, (tuple, list)) or len(r) != 2 or any(type(x) is not int for x in r):
            continue
        start, end = max(0, r[0]), min(len(text), r[1])
        if start < end:
            valid.append((start, end))
    merged = []
    for start, end in sorted(valid):
        if merged and start <= merged[-1][1]:
            merged[-1] = merged[-1][0], max(merged[-1][1], end)
        else:
            merged.append((start, end))
    fragments, cursor = [], 0
    for start, end in merged:
        fragments += [_e(text[cursor:start]), f"<{tag}>{_e(text[start:end])}</{tag}>"]
        cursor = end
    fragments.append(_e(text[cursor:]))
    return "".join(fragments)


def _figure_details(token, number, peer):
    def field(label, value, keys):
        changed = peer is not None and any(
            token.get(key) != peer.get(key) for key in keys
        )
        marker = ' <span class="figure-change">已改</span>' if changed else ""
        return f"<dt>{label}{marker}</dt><dd>{value}</dd>"

    width, height = token.get("width_emu"), token.get("height_emu")
    if type(width) is int and type(height) is int:
        extent = f"{width / 360_000:.2f} × {height / 360_000:.2f} cm <small>（{width} × {height} EMU）</small>"
    else:
        extent = "尺寸未记录"
    fingerprint = _s(token.get("sha256"))
    identity = (
        "<details><summary><code>"
        + _e(fingerprint[:12])
        + '</code> · 完整 SHA-256</summary><code class="fingerprint">'
        + _e(fingerprint)
        + "</code></details>"
    )
    placement = {"inline": "嵌入行内", "anchor": "浮动锚定"}.get(
        token.get("placement"), "未记录"
    )
    return "".join(
        [
            f'<div class="figure-record"><b>图片 {number}</b><dl>',
            field("文件摘要", identity, ("sha256",)),
            field("文件类型", _e(token.get("content_type")), ("content_type",)),
            field("替代文字", _e(token.get("alt")) or "未填写", ("alt",)),
            field("标题", _e(token.get("title")) or "未填写", ("title",)),
            field("显示尺寸", extent, ("width_emu", "height_emu")),
            field("放置方式", placement, ("placement",)),
            "</dl></div>",
        ]
    )


def _block(block, side, row, aspects):
    role = _SERIES[side]
    if block is None:
        return f'<section class="cell absent"><h4>{role}</h4><p>此稿无对应内容</p></section>'
    tokens = [t for t in block.get("tokens", []) if isinstance(t, dict)]
    text = _s(block.get("text"))
    if not text and tokens:
        text = "".join(_s(t.get("text", t.get("value"))) for t in tokens)
    tag = "del" if side == "before" else "ins"
    highlights = row.get("highlights") or {}
    empty = {"table": "表格结构", "row": "表格行结构", "cell": "表格单元格结构"}.get(block.get("kind"), "空段落")
    content = _highlight(text, highlights.get(side, []), tag) if text else '<span class="empty-text">' + empty + '</span>'
    locator = _e(block.get("locator")) or "—"
    parts = [f'<section class="cell {side}"><div class="cell-head"><h4>{role}</h4>',
             f'<code class="locator" aria-label="Word 位置">{locator}</code></div>',
             f'<div class="excerpt" dir="auto">{content}</div>']
    if "style" in aspects:
        parts.append('<p class="style-note"><b>样式</b> ' + (_e(block.get("style")) or "默认样式") + "</p>")
    formulas = [t for t in tokens if t.get("type") == "math"]
    if "math" in aspects or (formulas and row.get("change") in {"added", "removed"}):
        if formulas:
            parts.append('<div class="math-list">')
            for i, token in enumerate(formulas, 1):
                math_text = _e(token.get("text")) or "无文字表示"
                parts.append(f'<div class="formula"><b>公式 {i}</b> <span dir="auto">{math_text}</span>')
                if token.get("fingerprint"):
                    fp = _s(token["fingerprint"])
                    parts.append('<details><summary>结构标识 <code>' + _e(fp[:12]) + '</code></summary>'
                                 '<code class="fingerprint">' + _e(fp) + '</code></details>')
                parts.append("</div>")
            parts.append("</div>")
        else:
            parts.append('<p class="style-note">此稿无对应公式</p>')
    figures = [t for t in tokens if t.get("type") == "figure"]
    if "figure" in aspects:
        other = row.get("after" if side == "before" else "before") or {}
        peers = [t for t in other.get("tokens", []) if t.get("type") == "figure"]
        if figures:
            for i, token in enumerate(figures):
                peer = peers[i] if len(peers) == len(figures) else None
                parts.append(_figure_details(token, i + 1, peer))
        else:
            parts.append('<p class="style-note">此稿无对应图片</p>')
    if "link" in aspects:
        links = link_records(block)
        if not links:
            parts.append('<p class="style-note">此稿无对应链接</p>')
        for i, record in enumerate(links, 1):
            parts.append(f'<div class="link-record"><b>链接 {i}</b><dl><dt>显示文字</dt><dd>{_e(record["label"]) or "空"}</dd>'
                         f'<dt>类型</dt><dd>{_e(LINK_MODES.get(record["mode"], record["mode"]))}</dd>'
                         f'<dt>目标</dt><dd><bdi dir="ltr"><code>{_e(target_text(record["destination"])) or "未提供地址"}</code></bdi></dd>')
            if record["doc_location"]:
                parts.append(f'<dt>文档内位置</dt><dd><code>{_e(target_text(record["doc_location"]))}</code></dd>')
            parts.append(f'<dt>段内字符范围</dt><dd>[{record["start"]}, {record["end"]})</dd></dl></div>')
    structures = [t for t in tokens if t.get("type") not in {"text", "math", "figure", "link-start", "link-end"}]
    if "structure" in aspects or (structures and row.get("change") in {"added", "removed"}):
        labels = []
        for token in structures:
            name = _s(token.get("type"))
            detail = " · ".join(_e(value) for key, value in sorted(token.items()) if key not in {"type", "text", "value"})
            labels.append(_e(_STRUCTURE.get(name, name)) + (" " + detail if detail else ""))
        parts.append('<p class="style-note"><b>文档结构</b> ' + ("；".join(labels) or "无对应标记") + "</p>")
    return "".join(parts) + "</section>"


def _row(row, index):
    change = row.get("change")
    if change not in _KINDS:
        raise ValueError("Unknown comparison row change.")
    aspects = [key for key in _ASPECTS if key in (row.get("changes") or []) or row.get(key + "_changed")]
    aspect_labels = [_ASPECTS[key] for key in aspects]
    if "figure" in aspects:
        fields = row.get("figure_fields", [])
        if fields == ["alt"]:
            aspect_labels[aspects.index("figure")] = "只改图片替代文字" if len(aspects) == 1 else "图片替代文字已改"
        elif "sha256" in fields:
            aspect_labels[aspects.index("figure")] = "图片文件已换"
    raw_story = _s(row.get("story"))
    label = {"header": "页眉", "footer": "页脚", "footnote": "脚注", "endnote": "尾注"}.get(raw_story.split(":")[0])
    story = "正文" if raw_story in {"body", ""} else ((label + " · " if label else "") + _e(raw_story))
    kind = _s(row.get("kind"))
    block_label = _e(_BLOCKS.get(kind, kind)) or "内容"
    number = f"{index:03d}"
    parts = [f'<article id="row-{index}" tabindex="-1" aria-labelledby="head-{index}" '
             f'class="difference {change}" data-kind="{change}" data-aspects="{" ".join(aspects)}">',
             f'<header class="row-head"><h3 id="head-{index}"><a class="anchor" href="#row-{index}" '
             f'aria-label="第 {index} 条的链接">#{number}</a> <span class="badge">{_KINDS[change]}</span>',
             f' <span class="story">{story}</span><span class="separator"> / </span>{block_label}</h3>',
             '<div class="aspects">' + "".join(f'<span>{label}</span>' for label in aspect_labels) + "</div></header>",
             '<div class="columns">', _block(row.get("before"), "before", row, aspects),
             _block(row.get("after"), "after", row, aspects), "</div>"]
    if row.get("move_ambiguous"):
        parts.append('<p class="row-note">相同内容出现多次，移动位置的对应关系需人工核对。</p>')
    if "link" in aspects:
        parts.append('<p class="row-note">链接目标仅作文字显示。各稿内按出现顺序编号。</p>')
    if row.get("figure_fields") == ["position"]:
        parts.append('<p class="row-note">图片在段落内的位置发生变化。</p>')
    elif row.get("figure_fields") == ["count"]:
        parts.append('<p class="row-note">两稿所含的图片数量不同，按各自的出现顺序列出。</p>')
    if (row.get("highlights") or {}).get("truncated"):
        parts.append('<p class="row-note">这条内容较长，逐字高亮已受限。</p>')
    return "".join(parts) + "</article>"


def _diagnostics(data):
    notices = []
    for key in _SERIES:
        for entry in (data or {}).get(key, []):
            if not isinstance(entry, dict):
                notices.append(f'<li><b>{_SERIES[key]}</b> {_e(entry)}</li>')
                continue
            location = " · ".join(_e(entry.get(k)) for k in ("story", "locator") if entry.get(k))
            code = '<code>' + _e(entry["code"]) + '</code>' if entry.get("code") else ""
            notices.append(f'<li><b>{_SERIES[key]}</b> {location} {code}<div>{_e(entry.get("message"))}</div></li>')
    if not notices:
        return ""
    return (f'<details class="diagnostics"><summary>读取与对比提示 · {len(notices)} 条</summary><ul>'
            + "".join(notices) + "</ul></details>")


_CSS = """
:root{color-scheme:light;--paper:#f4f1e9;--surface:#fffef9;--ink:#252921;--muted:#62675e;--line:#d2d2c5;--brick:#9d412f;--green:#226b55;--mono:ui-monospace,Consolas,monospace;--sans:Inter,"Segoe UI","Microsoft YaHei",sans-serif;--serif:Georgia,"Noto Serif CJK SC",SimSun,serif}
*{box-sizing:border-box}body{margin:0;background:var(--paper);color:var(--ink);font:15px/1.6 var(--sans)}
button,input,select{font:inherit;color:inherit}button,select{cursor:pointer}
button,input,select{border:1px solid #b4baaa;background:var(--surface);border-radius:4px;padding:.45em .65em}
button:hover:enabled,select:hover{border-color:var(--green)}button:disabled{opacity:.45;cursor:default}
:focus-visible{outline:3px solid #187760;outline-offset:3px}[hidden]{display:none!important}
.figure-record{margin:.6rem 0;padding:.65rem;border:1px solid var(--line);border-radius:4px;background:var(--surface)}
.figure-record dl{display:grid;grid-template-columns:max-content minmax(0,1fr);gap:.3rem .7rem;margin:.45rem 0 0}
.figure-record dt,.figure-record small{color:var(--muted)}.figure-record dd{margin:0;overflow-wrap:anywhere;min-width:0}
.figure-record summary{cursor:pointer}.figure-change{font-size:.72rem;color:var(--brick)}
.link-record{margin:.5rem 0;padding:.55rem .7rem;background:var(--surface);border:1px solid var(--line)}
.link-record dl{display:grid;grid-template-columns:max-content minmax(0,1fr);gap:.2rem .75rem;margin:.3rem 0}
.link-record dt{color:var(--muted)}.link-record dd{margin:0;min-width:0;overflow-wrap:anywhere}.link-record code{white-space:pre-wrap;overflow-wrap:anywhere}
a{color:inherit}.skip{position:absolute;left:8px;top:-200px;background:white;padding:8px;z-index:10}.skip:focus{top:6px}
.mast{border-bottom:1px solid var(--line)}.wrap{width:min(1180px,calc(100% - 72px));margin:auto}
.bar,.row-head,.cell-head,.section-head{display:flex;justify-content:space-between;align-items:center;gap:12px}
.bar{min-height:58px}.brand{font:700 1.45rem var(--serif);letter-spacing:-.065em}
.brand::before{display:inline-block;content:"";width:15px;height:18px;background:var(--green);box-shadow:3px 3px 0 #a7b5a8;margin-right:10px;vertical-align:-1px}
.print{font-size:.85rem}.enhanced{display:none}.js .enhanced{display:initial}
main.wrap{padding:32px 0 48px}h1,h2,h3,h4,p,dl,dd{margin:0}
h1{font:600 clamp(2.1rem,5.8vw,4.25rem)/1.13 var(--serif);letter-spacing:-.055em;overflow-wrap:anywhere}
.documents{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin:21px 0 17px}
.document{border-left:3px solid var(--brick);padding:1px 10px}.document.after{border-color:var(--green)}
.document dt{font-size:.8rem;color:var(--muted)}.document dd{font-weight:650;overflow-wrap:anywhere}.document small{font-size:.8rem;color:var(--muted)}
.summary{display:grid;grid-template-columns:repeat(5,1fr);border:1px solid var(--line);background:var(--surface);border-radius:5px}
.summary div{padding:11px 15px;display:flex;align-items:baseline;gap:8px}.summary div+div{border-left:1px solid var(--line)}
.summary dt{color:var(--muted);font-size:.85rem}.summary dd{font:1.72rem var(--mono)}
.tools{margin:16px 0;padding:11px 13px;background:#e8ebe0;border:1px solid #d3d8c9;border-radius:5px}
.js .tools{display:flex;align-items:flex-end;gap:12px;flex-wrap:wrap}
.tools label{display:flex;flex-direction:column;gap:3px;font-size:.77rem;color:var(--muted)}
.tools input,.tools select,.tools button{font-size:.87rem;color:var(--ink);min-height:34px}
.search{flex:1;min-width:140px}.tools input{width:100%}.jumpers{display:flex;gap:4px}
.keyline{color:var(--muted);font-size:.75rem}.section-head{margin:19px 0 10px}
h2{font:650 1.6rem var(--serif)}.count,.muted,.empty-text{color:var(--muted);font-size:.86rem}
.difference{background:var(--surface);border:1px solid var(--line);border-left:4px solid #a9ac9c;border-radius:5px;margin-bottom:12px;scroll-margin-top:12px;overflow-wrap:anywhere}
.difference.added{border-left-color:var(--green)}.difference.removed{border-left-color:var(--brick)}.difference.modified{border-left-color:#946e2a}.difference.moved{border-left-color:#566b88}
.difference.current{outline:2px solid var(--green);outline-offset:2px}.row-head{padding:8px 12px;background:#eeefe7;border-bottom:1px solid var(--line)}
.row-head h3{font:600 .92rem var(--sans);overflow-wrap:anywhere}.anchor{font: .8rem var(--mono);color:#586354;text-decoration:none;margin-right:5px}.anchor:hover{text-decoration:underline}
.badge{margin-right:8px;padding:2px 6px;border:1px solid #b8bcae;border-radius:3px;white-space:nowrap}
.added .badge{color:#1d664a;background:#e6f3e9}.removed .badge{color:#8a342b;background:#f7e7e1}.modified .badge{color:#6f5219;background:#f6edce}.moved .badge{color:#324f74;background:#e8edf4}
.separator{color:#949b8d}.aspects{display:flex;gap:4px;flex-wrap:wrap}.aspects span{padding:1px 6px;border:1px solid var(--line);border-radius:8px;font-size:.72rem;white-space:nowrap}
.columns{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr)}.cell{padding:12px 15px 15px;min-width:0}.cell+.cell{border-left:1px solid var(--line)}
.cell-head{align-items:flex-start;gap:8px;margin-bottom:7px}.cell h4{font-size:.8rem;color:var(--brick);flex-shrink:0}.cell.after h4{color:var(--green)}
.locator,.fingerprint,code{font-family:var(--mono);font-size:.77rem}.locator{color:var(--muted);text-align:right;overflow-wrap:anywhere}
.excerpt{font:1.04rem/1.72 var(--serif);white-space:pre-wrap;tab-size:4;overflow-wrap:anywhere}
del{background:#f7ddd5;color:#782e22;text-decoration-thickness:1px}ins{background:#d9eee1;color:#195d43;text-decoration-color:#1e7350;text-underline-offset:2px}
.absent{background:#f5f4ee}.absent p,.absent h4{color:#75796e;font-size:.82rem}.absent p{margin-top:7px}
.style-note,.math-list{margin-top:9px;border-top:1px dotted var(--line);padding-top:6px;font-size:.8rem}.style-note b,.formula b{color:var(--muted);font-weight:600}
.formula{padding:3px 0}.formula summary{cursor:pointer;color:var(--muted)}.fingerprint{display:block;overflow-wrap:anywhere}
.row-note,.empty-result{padding:8px 13px;color:#6e541b;background:#f7efd6;font-size:.85rem}.row-note{border-top:1px solid var(--line)}
.diagnostics{margin:15px 0;border:1px solid var(--line);border-radius:4px;background:var(--surface);padding:9px 13px}.diagnostics summary{cursor:pointer;font-weight:600}
.diagnostics li{margin-bottom:7px;overflow-wrap:anywhere}.diagnostics code{color:var(--muted)}.no-script{color:var(--muted);margin:10px 0}
@media(max-width:680px){.wrap{width:calc(100% - 26px)}main.wrap{padding-top:19px}.documents{gap:8px}.summary div{padding:6px 7px;display:block}.summary dd{font-size:1.25rem}.columns{grid-template-columns:minmax(0,1fr)}.cell+.cell{border-left:0;border-top:1px dashed var(--line)}.row-head{align-items:flex-start;flex-wrap:wrap;gap:5px}.cell{padding:9px 11px}.tools .search{flex-basis:100%}.tools{gap:7px}.document dd,.document small{font-size:.8rem}.summary dt{font-size:.75rem}.section-head{gap:5px}.keyline{display:none}}
@page{margin:15mm 12mm}
@media print{body{background:white;color:#111;font-size:10pt}.wrap,main.wrap{width:100%;max-width:none;margin:0;padding:0}.bar{min-height:0;padding:0 0 5pt}.brand{font-size:12pt}.brand::before{display:none}h1{font-size:22pt;margin-top:8pt}.documents{margin:8pt 0;gap:8pt}.document small,.document dt{font-size:8pt}.section-head{margin:11pt 0 5pt}.summary div{padding:3pt 5pt}.summary dd{font-size:11pt}.tools,.enhanced,.js .enhanced,.no-script,.skip{display:none!important}.difference{border-color:#999;margin-bottom:7pt;break-inside:auto}.difference.current{outline:none}.row-head,.cell-head,.section-head{break-after:avoid}.row-head{padding:4pt 6pt}.columns{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr)}.cell,.cell+.cell{padding:5pt 7pt;border-top:0}.cell+.cell{border-left:1px solid #aaa}.excerpt{font-size:10pt;line-height:1.4;widows:2;orphans:2}del{text-decoration:line-through}ins{text-decoration:underline}.badge,del,ins,.difference{print-color-adjust:exact;-webkit-print-color-adjust:exact}.locator{font-size:7pt}.anchor{text-decoration:none}.diagnostics{break-inside:avoid}.empty-result{padding:4pt}.row-note{padding:3pt 6pt}.keyline{display:none}}
"""


_SCRIPT = r"""
(() => {
  const byId = id => document.getElementById(id);
  const rows = Array.from(document.querySelectorAll('.difference'));
  const search = byId('search'), kind = byId('filter-kind'), facet = byId('filter-aspect');
  const cache = new WeakMap();
  let visible = [], current = -1;
  function searchable(row) {
    if (!cache.has(row)) cache.set(row, row.textContent.toLocaleLowerCase());
    return cache.get(row);
  }
  function apply() {
    const needle = search.value.trim().toLocaleLowerCase();
    visible = []; current = -1;
    for (const row of rows) {
      const k = row.dataset.kind;
      const status = kind.value === 'all' || (kind.value === 'changed' ? k !== 'equal' : k === kind.value);
      const aspect = facet.value === 'all' || row.dataset.aspects.split(' ').includes(facet.value);
      row.hidden = !(status && aspect && (!needle || searchable(row).includes(needle)));
      row.classList.remove('current');
      if (!row.hidden) visible.push(row);
    }
    byId('count').textContent = '显示 ' + visible.length + ' / ' + rows.length + ' 条';
    const empty = byId('empty');
    empty.hidden = visible.length !== 0;
    if (!rows.length) empty.textContent = empty.dataset.emptyMessage;
    else if (!visible.length && !needle && kind.value === 'changed' && facet.value === 'all' &&
             rows.every(row => row.dataset.kind === 'equal')) {
      empty.textContent = '没有检测到改动。选择“全部（含相同）”可查看对应段落。';
    } else empty.textContent = '当前没有符合条件的对照条目。';
    byId('previous').disabled = byId('next').disabled = visible.length === 0;
  }
  function jump(step) {
    if (!visible.length) return;
    visible[current]?.classList.remove('current');
    current = current < 0 ? (step < 0 ? visible.length - 1 : 0) : (current + step + visible.length) % visible.length;
    const row = visible[current];
    row.classList.add('current'); row.focus({preventScroll:true}); row.scrollIntoView({block:'start'});
    byId('count').textContent = '第 ' + (current + 1) + ' / ' + visible.length + ' 条 · 全文 ' + rows.length + ' 条';
  }
  for (const field of [kind,facet]) field.addEventListener('change', apply);
  search.addEventListener('input', apply);
  byId('clear').onclick = () => { search.value = ''; kind.value = 'all'; facet.value = 'all'; apply(); search.focus(); };
  byId('previous').onclick = () => jump(-1); byId('next').onclick = () => jump(1);
  byId('print').onclick = () => window.print();
  document.addEventListener('keydown', e => {
    if (e.altKey || e.ctrlKey || e.metaKey || e.isComposing) return;
    if (e.target === search && e.key === 'Escape') { search.value = ''; apply(); return; }
    if (e.target.closest?.('input,select,textarea,button,summary,[contenteditable=true]')) return;
    if (e.key === '/') { e.preventDefault(); search.focus(); }
    if (e.key.toLowerCase() === 'n' || e.key.toLowerCase() === 'p') {
      e.preventDefault(); jump(e.key.toLowerCase() === 'n' ? 1 : -1);
    }
  });
  document.documentElement.classList.add('js');
  apply();
  function revealAnchor() {
    if (!/^#row-\d+$/.test(location.hash)) return;
    const target = byId(location.hash.slice(1));
    if (!target) return;
    if (target.hidden) { kind.value = 'all'; facet.value = 'all'; search.value = ''; apply(); }
    target.scrollIntoView({block:'start'});
  }
  window.addEventListener('hashchange', revealAnchor); revealAnchor();
})();
"""


def _hash(text):
    return base64.b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode("ascii")


REPORT_SCRIPT_SHA = "sha256-" + _hash(_SCRIPT)
REPORT_STYLE_SHA = "sha256-" + _hash(_CSS)


def report_csp() -> str:
    """Full report policy; public SHA constants can also be added to a parent policy."""
    return (f"default-src 'none'; style-src '{REPORT_STYLE_SHA}'; script-src '{REPORT_SCRIPT_SHA}'; "
            "base-uri 'none'; form-action 'none'; connect-src 'none'")


def render_html(report, *, before_name="Before", after_name="After", title="FolioDelta 文档对照") -> str:
    """Build one UTF-8 HTML document. It can be opened directly from disk."""
    if not isinstance(report, dict) or report.get("format") != "foliodelta-comparison" or report.get("version") != 1:
        raise ValueError("Expected a version 1 FolioDelta comparison.")
    rows = report.get("rows")
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise TypeError("Expected a list of comparison rows.")
    measured = Counter(row.get("change") for row in rows)
    summary = report.get("summary") or {}
    views = report.get("revision_views") or {}
    cards = "".join(_row(row, index) for index, row in enumerate(rows, 1))
    stats, documents = [], []
    for kind, name in _KINDS.items():
        value = summary.get(kind)
        count = value if type(value) is int and value >= 0 else measured[kind]
        stats.append(f"<div><dt>{name}</dt><dd>{count}</dd></div>")
    for side, name in (("before", before_name), ("after", after_name)):
        view = _s(views.get(side))
        documents.append(f'<div class="document {side}"><dt>{_SERIES[side]}</dt><dd>{_e(name)}</dd>'
                         f'<small>{_e(_VIEWS.get(view, view))}</small></div>')
    known_equal = summary.get("equal")
    omitted_equal = max(0, known_equal - measured["equal"]) if type(known_equal) is int else 0
    coverage = f'<p class="muted">另有 {omitted_equal} 条相同内容未列入逐条对照。</p>' if omitted_equal else ""
    all_label = "全部已收录条目" if omitted_equal else "全部（含相同）"
    empty_message = "两稿没有检测到改动。" if not rows and omitted_equal else "报告中没有对照条目。"
    kind_options = "".join(f'<option value="{k}">{v}</option>' for k, v in _KINDS.items()
                           if k != "equal" or measured["equal"] or not omitted_equal)
    facet_options = "".join(f'<option value="{k}">{v}</option>' for k, v in _ASPECTS.items())
    policy = report_csp()
    no_results = ' hidden' if rows else ''
    return "".join([
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        '<meta http-equiv="Content-Security-Policy" content="', policy, '">',
        '<title>', _e(title), '</title><style>', _CSS, '</style></head><body>',
        '<a href="#changes" class="skip">跳到逐条对照</a><header class="mast"><div class="bar wrap">',
        '<span class="brand">FolioDelta</span><button class="print enhanced" id="print" type="button">打印当前结果</button>',
        '</div></header><main class="wrap"><h1>', _e(title), '</h1>',
        '<dl class="documents">', "".join(documents), '</dl><dl class="summary" aria-label="改动统计">',
        "".join(stats), '</dl>', coverage, _diagnostics(report.get("diagnostics")),
        '<div class="tools enhanced" aria-label="筛选与跳转"><label>显示范围<select id="filter-kind">',
        '<option value="changed">所有改动</option><option value="all">', all_label, '</option>',
        kind_options, '</select></label><label>改动内容<select id="filter-aspect"><option value="all">不限</option>',
        facet_options, '</select></label><label class="search">搜索文字或位置<input id="search" type="search" autocomplete="off"></label>',
        '<button type="button" id="clear">清除筛选</button><div class="jumpers"><button type="button" id="previous">上一条</button>',
        '<button type="button" id="next">下一条</button></div></div>',
        '<noscript><p class="no-script">当前显示全部条目，可使用浏览器的查找和打印功能。</p></noscript>',
        '<section aria-labelledby="changes"><div class="section-head"><h2 id="changes">逐条对照</h2>',
        '<span class="keyline enhanced">/ 搜索 · N 下一条 · P 上一条</span><span class="count" role="status" id="count">',
        str(len(rows)), ' 条</span></div><p class="empty-result" id="empty" data-empty-message="', empty_message, '"', no_results,
        '>', empty_message if not rows else "当前没有符合条件的对照条目。", '</p>', cards, '</section></main><script>', _SCRIPT, '</script></body></html>',
    ])
