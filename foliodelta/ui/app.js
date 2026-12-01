const el = (id) => document.getElementById(id);
let activeURL;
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
    const next = URL.createObjectURL(await response.blob()),
      old = activeURL;
    activeURL = next;
    el('report').src = next;
    el('report').hidden = false;
    el('download').href = next;
    el('download').hidden = false;
    if (old) URL.revokeObjectURL(old);
    el('status').textContent = '对照完成。可以在下方核对，也可以保存报告。';
  } catch (error) {
    el('status').textContent = '生成失败：' + error.message;
  } finally {
    el('go').disabled = false;
  }
});
