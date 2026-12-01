/* A fresh worker runs one comparison. Its only network requests happen before it receives documents. */
'use strict';

const RUNTIME_URL = 'https://registry.npmjs.org/pyodide/-/pyodide-0.29.5.tgz';
const RUNTIME_SRI = 'sha512-TkYrUv9m8QmfImADKRmpwZulL48E0uUaBSO+dvRQKyAJc0qh9gu7jn8btyHPh3NZm1r2IH2YrJhIr7Q2B9urAw==';
const ENGINE_URL = new URL('../downloads/foliodelta.pyz', location.href);
const REQUIRED = ['pyodide.js', 'pyodide.asm.js', 'pyodide.asm.wasm', 'python_stdlib.zip', 'pyodide-lock.json'];
const MIB = 1024 * 1024;
const MAX_DOCUMENT = 32 * MIB;
let python;

async function boundedBytes(response, limit) {
  if (!response.ok || !response.body) throw Error('下载未成功，请检查网络。');
  const reader = response.body.getReader();
  const chunks = [];
  let length = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    length += value.length;
    if (length > limit) {
      await reader.cancel();
      throw Error('运行文件超过预期大小。');
    }
    chunks.push(value);
  }
  const result = new Uint8Array(length);
  let offset = 0;
  for (const chunk of chunks) {
    result.set(chunk, offset);
    offset += chunk.length;
  }
  return result;
}

// Read five regular entries from this integrity-pinned npm tarball into memory.
// Archive names are never used as filesystem paths.
function coreFiles(tar) {
  const out = new Map();
  const decoder = new TextDecoder('ascii');
  const field = (i, n) => decoder.decode(tar.subarray(i, i + n)).split('\0')[0].trim();
  for (let header = 0; header + 512 <= tar.length;) {
    const path = field(header, 100);
    if (!path) break;
    const size = field(header + 124, 12);
    if (!/^[0-7]+$/.test(size)) throw Error('运行包的条目大小无效。');
    const length = Number.parseInt(size, 8);
    const start = header + 512;
    if (start + length > tar.length) throw Error('运行包不完整。');
    const name = path.replace(/^package\//, '');
    if (path === 'package/' + name && REQUIRED.includes(name) && [0, 48].includes(tar[header + 156])) {
      if (out.has(name)) throw Error('运行包有重复条目。');
      out.set(name, tar.subarray(start, start + length));
    }
    header = start + Math.ceil(length / 512) * 512;
  }
  if (out.size !== REQUIRED.length) throw Error('运行包缺少组件。');
  return out;
}

function runScript(bytes) {
  const url = URL.createObjectURL(new Blob([bytes], { type: 'text/javascript' }));
  try {
    importScripts(url);
  } finally {
    URL.revokeObjectURL(url);
  }
}

async function start() {
  if (typeof DecompressionStream !== 'function') throw Error('此浏览器不支持解压运行包，可使用离线版。');
  const options = { credentials: 'omit', referrerPolicy: 'no-referrer' };
  const [archive, engine, checksum] = await Promise.all([
    fetch(RUNTIME_URL, { ...options, integrity: RUNTIME_SRI }).then(r => boundedBytes(r, 5598317)).catch(() => {
      throw Error('Python 运行包下载或完整性校验失败。可以重试，或下载离线版。');
    }),
    fetch(ENGINE_URL, options).then(r => boundedBytes(r, MIB)),
    fetch(ENGINE_URL.href + '.sha256', options).then(r => boundedBytes(r, 120)),
  ]);
  const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', engine));
  const hex = Array.from(digest, b => b.toString(16).padStart(2, '0')).join('');
  if (new TextDecoder().decode(checksum).trim() !== hex + '  foliodelta.pyz') {
    throw Error('FolioDelta 下载校验失败，请刷新页面再试。');
  }
  const stream = new Blob([archive]).stream().pipeThrough(new DecompressionStream('gzip'));
  const files = coreFiles(await boundedBytes(new Response(stream), 24 * MIB));
  const base = new URL('./runtime/', location.href).href;
  // Pyodide expects URLs for its WASM binary and stdlib. Serve them from the checked
  // archive. The replacement fetch has no network fallback, including for Python imports.
  self.fetch = async function memoryFetch(url) {
    const href = url instanceof Request ? url.url : String(url);
    for (const [name, type] of [['pyodide.asm.wasm', 'application/wasm'], ['python_stdlib.zip', 'application/zip']]) {
      if (href === base + name) return new Response(files.get(name), { headers: { 'Content-Type': type } });
    }
    throw Error('运行包未提供此组件。');
  };
  runScript(files.get('pyodide.js'));
  runScript(files.get('pyodide.asm.js'));
  const runtime = await self.loadPyodide({
    indexURL: base, lockFileContents: JSON.parse(new TextDecoder().decode(files.get('pyodide-lock.json'))),
  });
  runtime.FS.writeFile('/foliodelta.pyz', engine);
  runtime.runPython(`
import json, sys
sys.path.insert(0, '/foliodelta.pyz')
from foliodelta.ooxml import read_docx
from foliodelta.compare import compare_documents
from foliodelta.report import render_html
from foliodelta.review_docx import render_review_docx
`);
  files.clear();
  return runtime;
}

function compare({ before, after, beforeName, afterName, beforeView, afterView, equal }) {
  if (![before, after].every(b => b instanceof ArrayBuffer && b.byteLength > 0 && b.byteLength <= MAX_DOCUMENT)) {
    throw Error('每份文档需要在 1 字节至 32 MiB 之间。');
  }
  if (![beforeView, afterView].every(v => ['original', 'accepted'].includes(v))) throw Error('修订选项无效。');
  const options = { beforeName, afterName, beforeView, afterView, equal: Boolean(equal) };
  python.FS.writeFile('/before.docx', new Uint8Array(before));
  python.FS.writeFile('/after.docx', new Uint8Array(after));
  python.globals.set('settings_json', JSON.stringify(options));
  python.runPython(`
s = json.loads(settings_json)
before = read_docx('/before.docx', revision_view=s['beforeView'])
after = read_docx('/after.docx', revision_view=s['afterView'])
stories = [blocks for doc in (before, after) for blocks in doc['stories'].values()]
if sum(map(len, stories)) > 12000 or sum(len(block['text']) for blocks in stories for block in blocks) > 2 * 1024 * 1024:
    raise ValueError('两份文档合计超过 12,000 个内容块或 2 Mi 字符，请使用离线版。')
report = compare_documents(before, after, include_equal=s['equal'])
summary_text = json.dumps(report['summary'])
json_text = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + '\\n'
if len(json_text) > 24 * 1024 * 1024:
    raise ValueError('报告超过网页预览上限，请使用离线版。')
html_text = render_html(report, before_name=s['beforeName'], after_name=s['afterName'])
if len(json_text) + len(html_text) > 24 * 1024 * 1024:
    raise ValueError('报告超过网页预览上限，请使用离线版。')
with open('/review.docx', 'wb') as output:
    output.write(render_review_docx(report, before_name=s['beforeName'], after_name=s['afterName']))
`);
  return {
    html: python.globals.get('html_text'), json: python.globals.get('json_text'),
    summary: JSON.parse(python.globals.get('summary_text')), word: python.FS.readFile('/review.docx'),
  };
}

self.onmessage = async ({ data }) => {
  try {
    if (data.type === 'start') {
      python = await start();
      self.postMessage({ type: 'ready' });
    } else if (data.type === 'compare' && python) {
      const result = compare(data);
      self.postMessage({ type: 'result', ...result }, [result.word.buffer]);
      self.close();
    }
  } catch (error) {
    const last = String(error.message || error).trim().split('\n').at(-1).slice(0, 340);
    self.postMessage({ type: 'error', message: last });
    self.close();
  }
};
