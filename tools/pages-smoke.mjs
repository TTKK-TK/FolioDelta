import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { createServer } from 'node:http';
import { once } from 'node:events';
import { readFile, mkdtemp, rm } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { basename, join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const root = fileURLToPath(new URL('../', import.meta.url));
const runtime = 'https://registry.npmjs.org/pyodide/-/pyodide-0.29.5.tgz';
const assets = new Map([
  ['workbench/', ['workbench/index.html', 'text/html']],
  ['workbench/app.js', ['workbench/app.js', 'text/javascript']],
  ['workbench/worker.js', ['workbench/worker.js', 'text/javascript']],
  ['workbench/workbench.css', ['workbench/workbench.css', 'text/css']],
  ['site.css', ['site.css', 'text/css']],
  ['downloads/foliodelta.pyz', ['downloads/foliodelta.pyz', 'application/octet-stream']],
  ['downloads/foliodelta.pyz.sha256', ['downloads/foliodelta.pyz.sha256', 'text/plain']],
]);
const python = process.env.PYTHON_BIN || (process.platform === 'win32' ? 'python' : 'python3');
const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_MODULE || 'playwright');
const scratch = await mkdtemp(join(tmpdir(), 'foliodelta-pages-'));
let server, browser;

async function baseURL() {
  if (process.env.FOLIODELTA_PAGES_URL) return new URL(process.env.FOLIODELTA_PAGES_URL);
  server = createServer(async (req, res) => {
    const asset = assets.get(req.url.slice(1));
    if (!asset) return res.writeHead(req.url === '/favicon.ico' ? 204 : 404).end();
    try {
      const content = await readFile(join(root, asset[0]));
      res.writeHead(200, { 'Content-Type': asset[1], 'Content-Length': content.length }).end(content);
    } catch {
      res.writeHead(500).end();
    }
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  return new URL('http://127.0.0.1:' + server.address().port + '/');
}

function desktop(left, right, format, view, includeEqual) {
  const args = ['-m', 'foliodelta', 'compare', left, right, '--format', format, '--after-view', view];
  if (includeEqual) args.push('--include-equal');
  return execFileSync(python, args, { cwd: root, encoding: format === 'docx' ? 'buffer' : 'utf8', windowsHide: true });
}

function makeLongDocument(template, output) {
  // Reuse our synthetic package and replace only its document story.
  const source = `
from pathlib import Path
from sys import argv
from zipfile import ZipFile, ZIP_DEFLATED
w = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
xml = f'<w:document xmlns:w="{w}"><w:body>' + '<w:p><w:r><w:t>row</w:t></w:r></w:p>' * 12001 + '</w:body></w:document>'
with ZipFile(argv[1]) as before, ZipFile(argv[2], 'w', compression=ZIP_DEFLATED) as after:
    for name in before.namelist():
        after.writestr(name, xml.encode() if name == "word/document.xml" else before.read(name))
`;
  execFileSync(python, ['-c', source, template, output], { windowsHide: true });
}

async function drop(page, side, name, payload) {
  await page.locator('fieldset[data-side="' + side + '"]').evaluate((target, { name, payload }) => {
    const data = typeof payload === 'number' ? new Uint8Array(payload) : Uint8Array.from(atob(payload), c => c.charCodeAt(0));
    const transfer = new DataTransfer();
    transfer.items.add(new File([data], name));
    target.dispatchEvent(new DragEvent('drop', { bubbles: true, cancelable: true, dataTransfer: transfer }));
  }, { name, payload });
}

async function download(page, button, file) {
  const [record] = await Promise.all([page.waitForEvent('download'), page.locator(button).click()]);
  assert.equal(record.suggestedFilename(), file);
  const path = join(scratch, file);
  await record.saveAs(path);
  return { path, content: await readFile(path, file.endsWith('.docx') ? undefined : 'utf8') };
}

const routeErrors = [], pageErrors = [], hits = [];
let corrupt = false;
let tamperedRequests = 0;
async function review(context, base) {
  context.on('serviceworker', () => routeErrors.push('Unexpected service worker'));
  await context.routeWebSocket('**/*', socket => {
    routeErrors.push('WebSocket attempted');
    socket.close();
  });
  await context.route('**/*', async route => {
    const request = route.request(), target = new URL(request.url());
    if (target.protocol === 'blob:' || target.protocol === 'data:') return route.continue();
    const name = target.href.startsWith(base.href) ? target.href.slice(base.href.length) : '';
    const permitted = target.href === runtime || assets.has(name) || name === 'favicon.ico';
    if (!permitted || request.method() !== 'GET' || request.postDataBuffer() || target.search ||
        JSON.stringify(request.headers()).includes('private-fixture-name')) {
      routeErrors.push(request.method() + ' ' + target.origin + target.pathname);
      return route.abort();
    }
    hits.push(target.href);
    if (target.href === runtime && corrupt) {
      tamperedRequests++;
      return route.fulfill({ contentType: 'application/octet-stream', headers: { 'access-control-allow-origin': '*' }, body: 'corrupted fixture' });
    }
    return route.continue();
  });
  const page = await context.newPage();
  page.on('pageerror', error => pageErrors.push(error.message));
  page.on('console', message => {
    if (message.type() !== 'error') return;
    if (corrupt && /integrity|failed to fetch|digest/i.test(message.text())) return;
    pageErrors.push(message.text());
  });
  await page.goto(new URL('workbench/', base).href);
  return page;
}

async function compareFixture(page, left, right, view, equal) {
  await drop(page, 'before', basename(left), (await readFile(left)).toString('base64'));
  await page.locator('#after').setInputFiles(right);
  await page.locator('#afterView').selectOption(view);
  await page.locator('#equal').setChecked(equal);
  const old = await page.locator('#report').getAttribute('src');
  await page.locator('#go').click();
  await page.waitForFunction(old => document.querySelector('#report').getAttribute('src') !== old ||
      document.querySelector('#status').hasAttribute('data-error'), old, { timeout: 120000 });
  assert.equal(await page.locator('#status').getAttribute('data-error'), null, await page.locator('#status').innerText());
  const json = await download(page, '#downloadJSON', 'foliodelta-report.json');
  const html = await download(page, '#downloadHTML', 'foliodelta-report.html');
  const word = await download(page, '#downloadWord', 'foliodelta-review.docx');
  assert.deepEqual(JSON.parse(json.content), JSON.parse(desktop(left, right, 'json', view, equal)));
  assert.equal(html.content, desktop(left, right, 'html', view, equal));
  assert.deepEqual(word.content, desktop(left, right, 'docx', view, equal));
  return { data: JSON.parse(json.content), html };
}

try {
  const base = await baseURL();
  browser = await chromium.launch({ executablePath: process.env.BROWSER_BIN || undefined, headless: true });
  const context = await browser.newContext({ acceptDownloads: true });
  const page = await review(context, base);
  assert.ok(!hits.includes(runtime), 'opening the page must not start Pyodide');
  const doc = name => join(root, 'examples', name);
  const normal = await compareFixture(page, doc('before.docx'), doc('after.docx'), 'accepted', true);
  assert.deepEqual(normal.data.summary, { added: 8, removed: 0, modified: 4, moved: 1, equal: 29 });
  assert.ok(hits.includes(runtime));
  assert.ok(hits.includes(new URL('downloads/foliodelta.pyz', base).href));
  assert.ok(normal.data.rows.some(row => row.math_changed));
  const original = await compareFixture(page, doc('before.docx'), doc('after.docx'), 'original', false);
  assert.notDeepEqual(original.data.summary, normal.data.summary);
  const figures = await compareFixture(page, doc('figures/figure-before.docx'), doc('figures/figure-after.docx'), 'accepted', true);
  assert.equal(figures.data.rows.filter(row => row.figure_changed).length, 2);
  const frame = page.frameLocator('#report');
  await frame.locator('#filter-aspect').selectOption('figure');
  assert.equal(await frame.locator('article:visible').count(), 2);
  const offline = await browser.newContext({ offline: true });
  const local = await offline.newPage();
  await local.goto(pathToFileURL(figures.html.path).href);
  await local.locator('#filter-aspect').selectOption('figure');
  assert.equal(await local.locator('article:visible').count(), 2);
  await offline.close();
  const links = await compareFixture(page, doc('links/links-before.docx'), doc('links/links-after.docx'), 'accepted', true);
  assert.equal(links.data.rows.filter(row => row.link_changed).length, 4);
  await frame.locator('#filter-aspect').selectOption('link');
  assert.equal(await frame.locator('article:visible').count(), 4);
  assert.equal(await frame.locator('.link-record a, [href*="example.invalid"], [src*="example.invalid"]').count(), 0);
  await frame.locator('#search').fill('PierEast');
  assert.equal(await frame.locator('article:visible').count(), 1);
  const linkOffline = await browser.newContext({ offline: true });
  const linkPage = await linkOffline.newPage();
  await linkPage.goto(pathToFileURL(links.html.path).href);
  await linkPage.locator('#filter-aspect').selectOption('link');
  assert.equal(await linkPage.locator('article:visible').count(), 4);
  assert.equal(await linkPage.locator('.link-record a, a[href*="example.invalid"]').count(), 0);
  await linkOffline.close();
  const saved = await page.locator('#downloadHTML').getAttribute('href');
  const beforeOversize = hits.filter(url => url === runtime).length;
  await drop(page, 'before', 'private-fixture-name.docx', 32 * 1024 * 1024 + 1);
  await page.locator('#go').click();
  assert.match(await page.locator('#status').innerText(), /32 MiB/);
  assert.equal(hits.filter(url => url === runtime).length, beforeOversize);
  await drop(page, 'before', 'private-fixture-name.docx', Buffer.from('malformed').toString('base64'));
  await page.locator('#go').click();
  await page.locator('#status[data-error]').waitFor({ timeout: 120000 });
  assert.equal(await page.locator('#downloadHTML').getAttribute('href'), saved);
  const long = join(scratch, 'many-blocks.docx');
  makeLongDocument(doc('before.docx'), long);
  await page.locator('#before').setInputFiles(long);
  await page.locator('#go').click();
  await page.locator('#status[data-error]').waitFor({ timeout: 120000 });
  assert.match(await page.locator('#status').innerText(), /12,000/);
  assert.equal(await page.locator('#downloadHTML').getAttribute('href'), saved);
  await page.locator('#go').click();
  await page.locator('#cancel').click();
  assert.equal(await page.locator('#status').innerText(), '已取消。');
  await context.close();
  const badContext = await browser.newContext({ viewport: { width: 320, height: 790 } });
  corrupt = true;
  const bad = await review(badContext, base);
  assert.equal(await bad.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
  await bad.locator('#before').setInputFiles(doc('before.docx'));
  await bad.locator('#after').setInputFiles(doc('after.docx'));
  await bad.locator('#go').click();
  await bad.locator('#status[data-error]').waitFor({ timeout: 120000 });
  assert.equal(tamperedRequests, 1);
  assert.match(await bad.locator('#status').innerText(), /校验失败/);
  assert.equal(await bad.locator('#result').isVisible(), false);
  assert.deepEqual(routeErrors, []);
  assert.deepEqual(pageErrors, []);
  console.log('PASS four comparisons matched desktop JSON, HTML and byte-identical DOCX, including inert links, math and figures');
  console.log('PASS offline report, file input/drop, 32 MiB cap, malformed input, cancellation, 320px layout');
  console.log('PASS lazy pinned runtime, tampered payload rejected, fixed GET-only request audit');
} finally {
  try { await browser?.close(); } finally {
    server?.close();
    await rm(scratch, { recursive: true, force: true });
  }
}
