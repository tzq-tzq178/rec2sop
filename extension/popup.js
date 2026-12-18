// rec2sop extension popup: upload -> local API -> download sop.zip.
// The recording goes only to the user's own rec2sop server.
const $ = s => document.querySelector(s);
const status = (msg, err) => {
  $('#status').textContent = msg;
  $('#status').className = err ? 'err' : '';
};
const headers = extra => Object.assign({'X-Rec2SOP-Request': '1'},
  $('#token').value ? {Authorization: 'Bearer ' + $('#token').value} : {},
  extra || {});

chrome.storage.local.get(['server', 'token'], v => {
  if (v.server) $('#server').value = v.server;
  if (v.token) $('#token').value = v.token;
});

$('#go').onclick = async () => {
  const file = $('#file').files[0];
  if (!file) return status('先选一个录屏文件。', true);
  const base = $('#server').value.replace(/\/$/, '');
  chrome.storage.local.set({server: base, token: $('#token').value});
  $('#go').disabled = true;
  try {
    status('上传 + 生成中…（真实模型约需几十秒）');
    const q = new URLSearchParams({filename: file.name,
      mock: $('#mock').checked ? '1' : '0', lang: $('#lang').value});
    const r = await fetch(`${base}/api/jobs?${q}`,
      {method: 'POST', body: file, headers: headers()});
    const job = await r.json();
    if (!r.ok) throw new Error(job.error || r.status);
    const ql = job.quality ? `，质量 ${job.quality.score}/100（${job.quality.grade}）` : '';
    status(`生成 ${job.steps.length} 步${ql}，导出中…`);
    const e = await fetch(`${base}/api/jobs/${job.job_id}/export`, {
      method: 'POST',
      headers: headers({'Content-Type': 'application/json'}),
      body: JSON.stringify({format: 'md', lang: $('#lang').value,
                            steps: job.steps})});
    if (!e.ok) throw new Error((await e.json()).error || e.status);
    const a = document.createElement('a');
    a.href = URL.createObjectURL(await e.blob());
    a.download = 'sop.zip';
    a.click();
    URL.revokeObjectURL(a.href);
    status(`完成：${job.steps.length} 步${ql}，已下载 sop.zip。\n` +
      '要改步骤/打码，打开 ' + base + ' 的完整界面。');
  } catch (err) {
    status('失败：' + err.message +
      '\n本机服务起了吗？rec2sop serve --cors-origin chrome-extension://<extension-id>', true);
  }
  $('#go').disabled = false;
};
