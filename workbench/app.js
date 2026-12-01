'use strict';

const el = id => document.getElementById(id);
const files = { before: null, after: null };
const limit = 32 * 1024 * 1024;
let active = null;
let timer = null;
let downloads = [];

function status(message, error = false) {
  el('status').textContent = message;
  el('status').toggleAttribute('data-error', error);
}

function stop() {
  clearTimeout(timer);
  active?.terminate();
  active = null;
  el('go').disabled = false;
  el('cancel').hidden = true;
}

function discardDownloads() {
  for (const url of downloads) URL.revokeObjectURL(url);
  downloads = [];
}

function invalid(file) {
  if (!file || !/\.docx$/i.test(file.name)) return '请选择 .docx 格式的 Word 文件。';
  if (!file.size || file.size > limit) return '每份文档需要在 1 字节至 32 MiB 之间。';
  return '';
}

function selectFile(side, file) {
  stop();
  files[side] = file || null;
  el(side + 'Name').textContent = file ? file.name : '尚未选择文件';
  const message = invalid(file);
  if (message) status(message, true);
  else status(files.before && files.after ? '两份文档已就绪。' : '请再选择另一份文档。');
}

for (const side of ['before', 'after']) {
  const input = el(side);
  const drop = input.closest('fieldset');
  input.addEventListener('change', () => selectFile(side, input.files[0]));
  drop.addEventListener('dragover', event => {
    event.preventDefault();
    drop.dataset.drag = '';
  });
  drop.addEventListener('dragleave', () => delete drop.dataset.drag);
  drop.addEventListener('drop', event => {
    event.preventDefault();
    delete drop.dataset.drag;
    if (event.dataTransfer.files.length !== 1) return status('请在每一栏分别放入一份 DOCX。', true);
    // A prior selection in the native picker must not masquerade as the dropped file.
    input.value = '';
    selectFile(side, event.dataTransfer.files[0]);
  });
}

function showReport({ html, json, summary, word }) {
  const next = [
    URL.createObjectURL(new Blob([html], { type: 'text/html;charset=utf-8' })),
    URL.createObjectURL(new Blob([json], { type: 'application/json;charset=utf-8' })),
    URL.createObjectURL(new Blob([word], { type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' })),
  ];
  discardDownloads();
  downloads = next;
  el('downloadHTML').href = next[0];
  el('downloadJSON').href = next[1];
  el('downloadWord').href = next[2];
  el('report').src = next[0];
  el('counts').textContent = `新增 ${summary.added} · 删除 ${summary.removed} · 修改 ${summary.modified} · 移动 ${summary.moved} · 相同 ${summary.equal}`;
  el('result').hidden = false;
  status('对照完成，可以保存 Word、HTML 或 JSON。');
}

el('compare').addEventListener('submit', event => {
  event.preventDefault();
  stop();
  const message = invalid(files.before) || invalid(files.after);
  if (message) return status(message, true);
  const { before, after } = files;
  const settings = {
    beforeName: before.name.slice(0, 180), afterName: after.name.slice(0, 180),
    beforeView: el('beforeView').value, afterView: el('afterView').value, equal: el('equal').checked,
  };
  let worker;
  function fail(message) {
    if (active !== worker) return;
    stop();
    status(message, true);
  }
  try {
    worker = new Worker('./worker.js');
  } catch {
    return status('无法启动浏览器工作线程，可使用页面中的离线版。', true);
  }
  active = worker;
  el('go').disabled = true;
  el('cancel').hidden = false;
  status('正在准备 Python 运行包并校验下载…');
  timer = setTimeout(() => fail('准备时间过长，可重试或使用离线版。'), 120000);
  worker.onerror = () => fail('工作线程未能完成，请重试或使用离线版。');
  worker.onmessage = async ({ data }) => {
    if (active !== worker) return;
    try {
      if (data.type === 'error') return fail('无法完成对照：' + data.message);
      if (data.type === 'ready') {
        clearTimeout(timer);
        timer = setTimeout(() => fail('比较超过 90 秒，请使用离线版处理这组文档。'), 90000);
        status('正在本机读取两份 DOCX…');
        const [left, right] = await Promise.all([before.arrayBuffer(), after.arrayBuffer()]);
        if (active === worker) worker.postMessage({ type: 'compare', before: left, after: right, ...settings }, [left, right]);
      } else if (data.type === 'result') {
        showReport(data);
        stop();
      }
    } catch {
      fail('无法读取文件或生成报告，请重新选择文档。');
    }
  };
  worker.postMessage({ type: 'start' });
});

el('cancel').addEventListener('click', () => {
  stop();
  status('已取消。');
});
window.addEventListener('pagehide', () => {
  stop();
  discardDownloads();
  el('result').hidden = true;
});
