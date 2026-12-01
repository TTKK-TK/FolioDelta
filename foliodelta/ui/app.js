const el = (id) => document.getElementById(id);
let activeURLs = [];
el('compare').addEventListener('submit', async (event) => {
  event.preventDefault();
  const a = el('before').files[0],
    b = el('after').files[0];
  if (!a || !b) return;
  if (!a.size || !b.size || Math.max(a.size, b.size) > 32 * 1024 * 1024) {
    el('status').textContent = '每份文件需大于 0 字节且不超过 32 MiB。';
    return;
  }
  el('go').disabled = true;
  el('status').textContent = '正在对照两份 Word 文档…';
  try {
    const response = await fetch('./compare', {
      method: 'POST',
      body: new Blob([a, b]),
      headers: {
        Accept: 'application/vnd.foliodelta.review-bundle',
        'Content-Type': 'application/octet-stream',
        'X-Folio-First-Bytes': String(a.size),
        'X-Folio-Token': document.querySelector('meta[name=folio-token]').content,
        'X-Folio-Before': encodeURIComponent(a.name),
        'X-Folio-After': encodeURIComponent(b.name),
        'X-Folio-Before-View': el('beforeView').value,
        'X-Folio-After-View': el('afterView').value,
        'X-Folio-Include-Equal': el('equal').checked ? '1' : '0',
      },
    });
    if (!response.ok) {
      const body = await response.json();
      throw Error(body.error || '无法读取文档。');
    }
    const bundle = await response.blob();
    const split = Number(response.headers.get('X-Folio-HTML-Bytes'));
    if (!Number.isSafeInteger(split) || split <= 0 || split >= bundle.size) throw Error('报告数据不完整。');
    const html = URL.createObjectURL(bundle.slice(0, split, 'text/html;charset=utf-8'));
    const word = URL.createObjectURL(bundle.slice(split, bundle.size,
      'application/vnd.openxmlformats-officedocument.wordprocessingml.document'));
    for (const url of activeURLs) URL.revokeObjectURL(url);
    activeURLs = [html, word];
    el('report').src = html;
    el('report').hidden = false;
    el('download').href = html;
    el('download').hidden = false;
    el('downloadWord').href = word;
    el('downloadWord').hidden = false;
    el('status').textContent = '对照完成。可以在下方核对，也可以保存报告。';
  } catch (error) {
    el('status').textContent = '生成失败：' + error.message;
  } finally {
    el('go').disabled = false;
  }
});
