import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { mkdir, mkdtemp, readFile, rm } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { basename, dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const root = fileURLToPath(new URL('../', import.meta.url));
const tempRoot = resolve(tmpdir());
const scratch = await mkdtemp(join(tempRoot, 'foliodelta-browser-'));
const shots = process.env.FOLIODELTA_SCREENSHOT_DIR;
const errors = [], external = [], posts = [];
let browser, server;

async function serverURL() {
  if (process.env.FOLIODELTA_TEST_URL) return new URL(process.env.FOLIODELTA_TEST_URL);
  const python = process.env.PYTHON_BIN || (process.platform === 'win32' ? 'python' : 'python3');
  server = spawn(python, ['-B', '-m', 'foliodelta', 'serve', '--port', '0'], {
    cwd: root, stdio: ['ignore', 'pipe', 'inherit'], windowsHide: true,
  });
  return new Promise((done, fail) => {
    let text = '';
    const timer = setTimeout(() => fail(Error('Timed out waiting for the FolioDelta server address.')), 10_000);
    server.on('error', error => { clearTimeout(timer); fail(error); });
    server.once('exit', code => { clearTimeout(timer); fail(Error('FolioDelta server exited: ' + code)); });
    server.stdout.on('data', data => {
      text += data;
      const address = text.match(/FolioDelta: (http:\/\/127\.0\.0\.1:\d+\/)/u)?.[1];
      if (address) { clearTimeout(timer); done(new URL(address)); }
    });
  });
}

async function contextFor(origin, offlineFile) {
  const ctx = await browser.newContext({ acceptDownloads: true, viewport: { width: 1150, height: 840 } });
  ctx.on('serviceworker', () => external.push('Unexpected service worker'));
  await ctx.addInitScript(() => {
    document.addEventListener('securitypolicyviolation', e => {
      console.error('FolioDelta CSP violation: ' + e.effectiveDirective);
    });
  });
  await ctx.route('**/*', async route => {
    const request = route.request();
    const url = new URL(request.url());
    const localGet = url.origin === origin && !url.search &&
      ['/', '/app.js', '/style.css', '/favicon.ico'].includes(url.pathname) && request.method() === 'GET';
    const localPost = url.origin === origin && !url.search && url.pathname === '/compare' && request.method() === 'POST';
    if (localPost) posts.push('POST /compare');
    if ((offlineFile && url.href === offlineFile && request.method() === 'GET') ||
        (!offlineFile && (localGet || localPost)) || url.protocol === 'blob:' || url.protocol === 'data:') {
      await route.continue();
    } else {
      external.push(request.method() + ' ' + url.protocol + '//' + url.host + url.pathname);
      await route.abort();
    }
  });
  await ctx.routeWebSocket('**/*', socket => {
    external.push('WebSocket connection attempted');
    socket.close();
  });
  ctx.on('page', page => {
    page.on('pageerror', error => errors.push(error.message));
    page.on('console', msg => {
      if (msg.type() !== 'error') return;
      // The invalid-file case intentionally exercises this HTTP response.
      const expected422 = msg.location().url === origin + '/compare' && /status of 422/u.test(msg.text());
      if (!expected422) errors.push(msg.text());
    });
    page.setDefaultTimeout(8000);
  });
  return ctx;
}

async function screenshot(page, name) {
  if (!shots) return;
  await mkdir(shots, { recursive: true });
  await page.screenshot({ path: join(shots, name + '.png') });
}

async function submitDocuments(page, before, after) {
  await page.locator('#beforeView').selectOption(before);
  await page.locator('#afterView').selectOption(after);
  const previous = await page.locator('#report').getAttribute('src');
  const [response] = await Promise.all([
    page.waitForResponse(r => r.url().endsWith('/compare') && r.request().method() === 'POST'),
    page.locator('#go').click(),
  ]);
  assert.equal(response.status(), 200);
  await page.waitForFunction(old => {
    const iframe = document.querySelector('#report');
    return !iframe.hidden && iframe.src.startsWith('blob:') && iframe.src !== old;
  }, previous);
  const frame = page.frameLocator('#report');
  await frame.locator('html.js #search').waitFor();
  const view = v => v === 'accepted' ? '接受修订后的内容' : '修订前的内容';
  assert.equal(await frame.locator('.document.before small').innerText(), view(before));
  assert.equal(await frame.locator('.document.after small').innerText(), view(after));
  return frame;
}

async function runComparison(page, before, after) {
  const frame = await submitDocuments(page, before, after);
  const content = await frame.locator('article').allTextContents();
  const meeting = content.find(value => value.includes('08:30'));
  assert.ok(meeting, 'The fictional sample meeting time must be in the report.');
  assert.equal(content.some(value => value.includes('09:00')), after === 'accepted');
  return frame;
}

async function checkFigures(scope) {
  await scope.locator('#filter-aspect').selectOption('figure');
  const visible = scope.locator('article:not([hidden])');
  assert.equal(await visible.count(), 2);
  for (const [index, differentFile] of [[0, true], [1, false]]) {
    const row = visible.nth(index);
    const hashes = await row.locator('.figure-record .fingerprint').allTextContents();
    assert.equal(hashes.length, 2);
    assert.ok(hashes.every(hash => /^[a-f0-9]{64}$/u.test(hash)));
    assert.equal(hashes[0] !== hashes[1], differentFile);
    assert.equal(await row.locator('dt').filter({ hasText: '替代文字 已改' }).count(), 2);
  }
  assert.equal(await scope.locator('img').count(), 0);
  await scope.locator('#filter-aspect').selectOption('text');
  assert.equal(await visible.count(), 0);
  await scope.locator('#filter-aspect').selectOption('figure');
  await scope.locator('#search').fill('复核组');
  assert.equal(await visible.count(), 1);
  await scope.locator('#clear').click();
}

async function filters(scope) {
  await scope.locator('#filter-kind').selectOption('modified');
  const changed = scope.locator('article:not([hidden])');
  assert.ok(await changed.count() > 0);
  assert.ok((await changed.evaluateAll(nodes => nodes.map(n => n.dataset.kind))).every(kind => kind === 'modified'));
  await scope.locator('#filter-aspect').selectOption('math');
  assert.ok(await changed.count() > 0);
  assert.ok((await changed.evaluateAll(nodes => nodes.map(n => n.dataset.aspects))).every(aspects => aspects.split(' ').includes('math')));
  await scope.locator('#search').fill('not-present-in-either-FolioDelta-example');
  assert.equal(await changed.count(), 0);
  await scope.locator('#clear').click();
  await scope.locator('#search').fill('集合');
  const matching = await changed.count();
  assert.ok(matching > 0 && matching < await scope.locator('article').count());
  await scope.locator('#next').click();
  assert.ok(await scope.locator('article.current').count() === 1);
  await scope.locator('#clear').click();
  assert.ok(await scope.locator('body').evaluate(el => getComputedStyle(el).backgroundColor !== 'rgba(0, 0, 0, 0)'),
    'The hashed report stylesheet must be applied.');
}

async function checkWidth(scope, name) {
  const widths = await scope.locator('html').evaluate(el => [el.clientWidth, el.scrollWidth]);
  assert.ok(widths[1] <= widths[0] + 1, name + ' overflows horizontally: ' + widths.join(' vs '));
}

try {
  const require = createRequire(import.meta.url);
  const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
  const url = await serverURL();
  assert.ok(url.protocol === 'http:' && ['127.0.0.1', '[::1]', 'localhost'].includes(url.hostname) && !url.username && !url.password,
    'FOLIODELTA_TEST_URL must identify a loopback HTTP workbench.');
  browser = await chromium.launch({ headless: true, executablePath: process.env.BROWSER_BIN || undefined });
  const ctx = await contextFor(url.origin);
  const page = await ctx.newPage();
  const response = await page.goto(url.href);
  assert.equal(response.status(), 200);
  assert.match(response.headers()['content-security-policy'] || '', /script-src/u);
  await page.locator('#before').setInputFiles(join(root, 'examples', 'before.docx'));
  await page.locator('#after').setInputFiles(join(root, 'examples', 'after.docx'));
  await page.locator('#equal').check();
  let frame = await runComparison(page, 'accepted', 'accepted');
  const [wordDownload] = await Promise.all([page.waitForEvent('download'), page.locator('#downloadWord').click()]);
  assert.equal(wordDownload.suggestedFilename(), 'foliodelta-review.docx');
  const packet = join(scratch, 'review.docx');
  await wordDownload.saveAs(packet);
  assert.deepEqual(await readFile(packet), await readFile(join(root, 'examples', 'review.docx')));
  await filters(frame);
  await runComparison(page, 'original', 'original');
  frame = await runComparison(page, 'original', 'accepted');
  console.log('PASS accepted/original views, sandboxed report styles, filters, search and row navigation');
  await screenshot(page, 'workbench');

  const [download] = await Promise.all([page.waitForEvent('download'), page.locator('#download').click()]);
  const savedPath = join(scratch, 'report.html');
  await download.saveAs(savedPath);
  const html = await readFile(savedPath, 'utf8');
  assert.match(html, /Content-Security-Policy/u);
  assert.ok(html.includes('before.docx') && html.includes('after.docx'));
  const retained = await page.locator('#report').getAttribute('src');
  await page.locator('#after').setInputFiles({ name: 'not-a-docx.txt', mimeType: 'text/plain', buffer: Buffer.from('This is plain text.') });
  const [invalid] = await Promise.all([page.waitForResponse(r => r.url().endsWith('/compare')), page.locator('#go').click()]);
  assert.equal(invalid.status(), 422);
  await page.waitForFunction(() => document.querySelector('#status').textContent.includes('失败'));
  assert.equal(await page.locator('#report').getAttribute('src'), retained);
  assert.equal(await page.locator('#download').getAttribute('href'), retained);
  await filters(frame);
  const [retainedDownload] = await Promise.all([page.waitForEvent('download'), page.locator('#download').click()]);
  const retainedPath = join(scratch, 'retained.html');
  await retainedDownload.saveAs(retainedPath);
  assert.equal(await readFile(retainedPath, 'utf8'), html);
  for (const width of [320, 390]) {
    await page.setViewportSize({ width, height: 800 });
    await checkWidth(page, 'Workbench at ' + width);
    await checkWidth(frame, 'Embedded report at ' + width);
  }
  await screenshot(page, 'mobile');
  console.log('PASS rejected non-DOCX retains prior report and download; 320px and 390px layouts fit');

  const fileUrl = pathToFileURL(savedPath).href;
  const offline = await contextFor(url.origin, fileUrl);
  await offline.setOffline(true);
  const standalone = await offline.newPage();
  await standalone.goto(fileUrl);
  await standalone.locator('html.js #search').waitFor();
  await filters(standalone);
  await standalone.setViewportSize({ width: 320, height: 800 });
  await checkWidth(standalone, 'Offline report at 320px');
  await screenshot(standalone, 'offline-report');
  await page.locator('#before').setInputFiles(join(root, 'examples/figures/figure-before.docx'));
  await page.locator('#after').setInputFiles(join(root, 'examples/figures/figure-after.docx'));
  const figures = await submitDocuments(page, 'accepted', 'accepted');
  await checkFigures(figures);
  await checkWidth(figures, 'Figure report in the mobile workbench');
  const figureURL = pathToFileURL(join(root, 'figures.html')).href;
  const staticContext = await contextFor(url.origin, figureURL);
  await staticContext.setOffline(true);
  const staticReport = await staticContext.newPage();
  await staticReport.goto(figureURL);
  await checkFigures(staticReport);
  await staticReport.setViewportSize({ width: 320, height: 800 });
  await checkWidth(staticReport, 'Standalone figure report at 320px');
  await screenshot(staticReport, 'figure-report-mobile');
  await page.locator('#before').setInputFiles(join(root, 'examples/links/links-before.docx'));
  await page.locator('#after').setInputFiles(join(root, 'examples/links/links-after.docx'));
  const linkReport = await submitDocuments(page, 'accepted', 'accepted');
  await linkReport.locator('#filter-aspect').selectOption('link');
  assert.equal(await linkReport.locator('article:visible').count(), 4);
  assert.equal(await linkReport.locator('.link-record a, [href*="example.invalid"], [src*="example.invalid"]').count(), 0);
  await checkWidth(linkReport, 'Link report in the mobile workbench');
  assert.equal(posts.length, 6);
  assert.deepEqual(external, []);
  assert.deepEqual(errors, []);
  console.log('PASS figures, alt text and inert link targets; six loopback submissions and no external requests, CSP errors or page errors');
} catch (error) {
  if (errors.length) console.error('Browser errors:', errors);
  if (external.length) console.error('Unexpected requests:', external);
  throw error;
} finally {
  try { await browser?.close(); } finally {
    server?.kill();
    assert.equal(dirname(scratch), tempRoot);
    assert.ok(basename(scratch).startsWith('foliodelta-browser-'));
    await rm(scratch, { recursive: true, force: true });
  }
}
