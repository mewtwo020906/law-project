const query = new URLSearchParams(window.location.search);
const backend = query.get('backend') || 'http://127.0.0.1:8765';
const $ = (selector) => document.querySelector(selector);
let currentTask = null;

async function api(path, options = {}) {
  const response = await fetch(backend + path, { cache: 'no-store', ...options });
  const type = response.headers.get('content-type') || '';
  const body = type.includes('json') ? await response.json() : await response.arrayBuffer();
  if (!response.ok || (body && body.ok === false)) throw new Error(body.error || `HTTP ${response.status}`);
  return body;
}
function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, (char) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
}
function caseId() { return $('#caseSelect').value || ''; }
function setStatus(text, kind = 'pending', detail = '') {
  $('#status').textContent = text;
  $('#statusDot').className = 'dot ' + kind;
  $('#statusDetail').textContent = detail;
}
async function checkHealth() {
  setStatus('连接中…');
  try {
    const health = await api('/api/health');
    const provider = health.provider || {};
    setStatus('后端已连接', 'ok', provider.configured ? `模型：${provider.model}` : '外部模型未配置');
  } catch (error) {
    setStatus('未连接', 'error', error.message);
  }
}
async function loadCases() {
  const result = await api('/api/cases');
  const select = $('#caseSelect');
  const selected = select.value;
  select.innerHTML = '<option value="">公开资料库</option>' + (result.cases || []).map(c => `<option value="${esc(c.id)}">${esc(c.name)}</option>`).join('');
  if ([...select.options].some(o => o.value === selected)) select.value = selected;
  $('#scopeHint').textContent = caseId() ? '当前检索公开资料和本案私人资料' : '当前只检索公开资料';
}
async function loadDocuments() {
  const result = await api('/api/documents' + (caseId() ? `?case_id=${encodeURIComponent(caseId())}` : ''));
  $('#documents').innerHTML = result.documents?.length ? result.documents.map(doc => `<div class="document-row"><strong>${esc(doc.title)}</strong><span>${esc(doc.category || '未分类')} · ${esc(doc.visibility === 'private' ? '私人案件资料' : '公开资料')} · v${esc(doc.version_no)}</span></div>`).join('') : '<p class="muted">还没有已导入资料。</p>';
}
async function loadHistory() {
  try {
    const result = await api('/api/tasks' + (caseId() ? `?case_id=${encodeURIComponent(caseId())}` : ''));
    $('#history').innerHTML = result.tasks?.length ? result.tasks.map(task => `<button class="history-item" data-task="${esc(task.id)}"><strong>${esc(task.question)}</strong><span>${esc(task.status)} · ${esc(task.updated_at)}</span></button>`).join('') : '<p class="muted">还没有历史任务。</p>';
    document.querySelectorAll('[data-task]').forEach((node) => node.addEventListener('click', () => openTask(node.dataset.task)));
  } catch (error) { $('#history').innerHTML = `<p class="error-text">${esc(error.message)}</p>`; }
}
async function openTask(id) {
  try {
    const result = await api('/api/tasks/' + encodeURIComponent(id) + (caseId() ? `?case_id=${encodeURIComponent(caseId())}` : ''));
    showTask(result.task);
  } catch (error) { alert(error.message); }
}
function showTask(task) {
  currentTask = task;
  const citations = task.citations || [];
  const steps = task.steps || [];
  const stepMarkup = steps.length ? `<h3>研究流程</h3><ol class="step-list">${steps.map(step => `<li><strong>${esc(step.id)} ${esc(step.name)}</strong><span class="step-status ${esc(step.status)}">${esc(step.status)}</span><small>${esc(step.reason || '')}${step.writing_cards?.length ? ' · 写法卡：' + esc(step.writing_cards.join('、')) : ''}</small></li>`).join('')}</ol>` : '';
  $('#researchResult').hidden = false;
  $('#researchResult').innerHTML = `<div class="result-head"><strong>${esc(task.status)}</strong><a class="button-link" href="${backend}/api/tasks/${encodeURIComponent(task.id)}/export${caseId() ? `?case_id=${encodeURIComponent(caseId())}` : ''}">下载 Word</a></div><pre>${esc(task.answer || '')}</pre>${stepMarkup}<h3>引用与原文回查</h3>${citations.length ? citations.map((c, i) => `<article class="citation"><strong>[${i + 1}] ${esc(c.title)} · ${esc(c.location)}</strong><p>${esc(c.text)}</p><small>${esc(c.url || c.source || '')} · ${esc(c.verification || '待核实')}</small></article>`).join('') : '<p class="muted">没有可靠命中。</p>'}`;
}
async function readFile(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve({ filename: file.name, content_base64: String(reader.result).split(',')[1] });
    reader.onerror = () => reject(reader.error || new Error('读取文件失败'));
    reader.readAsDataURL(file);
  });
}
$('#refresh').addEventListener('click', checkHealth);
$('#caseSelect').addEventListener('change', () => { loadDocuments(); loadHistory(); $('#scopeHint').textContent = caseId() ? '当前检索公开资料和本案私人资料' : '当前只检索公开资料'; });
$('#newCase').addEventListener('click', async () => {
  const name = prompt('案件名称');
  if (!name?.trim()) return;
  try { await api('/api/cases', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({name: name.trim()}) }); await loadCases(); $('#caseSelect').value = [...$('#caseSelect').options].at(-1).value; await loadDocuments(); } catch (error) { alert(error.message); }
});
$('#importForm').addEventListener('submit', async (event) => {
  event.preventDefault();
  const files = [...$('#files').files];
  if (!files.length) return alert('请先选择资料');
  const visibility = $('#visibility').value;
  if (visibility === 'private' && !caseId()) return alert('私人资料需要先选择案件');
  const resultNode = $('#importResult');
  resultNode.hidden = false; resultNode.textContent = '正在读取并导入…';
  try {
    const payload = { files: await Promise.all(files.map(readFile)), case_id: caseId() || null, visibility };
    const result = await api('/api/import', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify(payload) });
    resultNode.textContent = `导入 ${result.counts.imported || 0} 篇，新增版本 ${result.counts.versioned || 0} 篇，重复 ${result.counts.duplicate || 0} 篇，失败 ${result.counts.failed || 0} 篇。`;
    await loadDocuments();
  } catch (error) { resultNode.textContent = '导入失败：' + error.message; }
});
async function search() {
  const q = $('#searchInput').value.trim();
  if (!q) return;
  $('#searchResult').innerHTML = '<p class="muted">检索中…</p>';
  try {
    const result = await api('/api/search', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({q, case_id: caseId() || null}) });
    $('#searchResult').innerHTML = result.hits?.length ? result.hits.map(hit => `<article class="hit"><div class="hit-head"><strong>${esc(hit.title)}</strong><span>${esc(hit.location)} · ${esc(hit.category || '未分类')}</span></div><p>${esc(hit.text)}</p><small>${esc(hit.source || '')} ${hit.url ? '· ' + esc(hit.url) : ''}</small></article>`).join('') : '<p class="warning">未找到可靠命中。请补充资料或调整问题。</p>';
  } catch (error) { $('#searchResult').innerHTML = `<p class="error-text">${esc(error.message)}</p>`; }
}
$('#searchForm').addEventListener('submit', (event) => { event.preventDefault(); search(); });
$('#externalAllowed').addEventListener('change', () => { $('#externalNotice').hidden = !$('#externalAllowed').checked; $('#confirmWrap').hidden = !$('#externalAllowed').checked; });
$('#researchForm').addEventListener('submit', async (event) => {
  event.preventDefault();
  const question = $('#question').value.trim();
  if (!question) return;
  if ($('#externalAllowed').checked && !$('#externalConfirmed').checked) return alert('请先确认外发范围');
  const button = event.submitter;
  button.disabled = true; button.textContent = '研究中…';
  try {
    const result = await api('/api/research', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({question, case_id: caseId() || null, external_allowed: $('#externalAllowed').checked, external_confirmed: $('#externalConfirmed').checked}) });
    showTask(result.task); await loadHistory();
  } catch (error) { $('#researchResult').hidden = false; $('#researchResult').innerHTML = `<p class="error-text">${esc(error.message)}</p>`; } finally { button.disabled = false; button.textContent = '开始研究'; }
});
$('#refreshHistory').addEventListener('click', loadHistory);
async function downloadBackup() {
  const includePrivate = $('#backupPrivate').checked;
  if (includePrivate && !caseId()) return alert('备份私人资料前请先选择案件');
  const params = new URLSearchParams();
  if (includePrivate) { params.set('include_private', '1'); params.set('case_id', caseId()); }
  try {
    const response = await fetch(`${backend}/api/backup?${params.toString()}`, { cache: 'no-store' });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const blob = await response.blob();
    const anchor = document.createElement('a'); anchor.href = URL.createObjectURL(blob); anchor.download = 'law-workbench-backup.json'; anchor.click(); URL.revokeObjectURL(anchor.href);
    $('#backupResult').hidden = false; $('#backupResult').textContent = includePrivate ? '已下载包含当前案件的备份。' : '已下载公开资料和写法卡备份。';
  } catch (error) { $('#backupResult').hidden = false; $('#backupResult').textContent = '备份失败：' + error.message; }
}
async function restoreBackup() {
  const file = $('#restoreFile').files[0];
  if (!file) return alert('请先选择 JSON 备份文件');
  const includePrivate = $('#backupPrivate').checked;
  if (includePrivate && !caseId()) return alert('恢复私人资料前请先选择案件');
  try {
    const backup = JSON.parse(await file.text());
    const result = await api('/api/restore', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({ backup, include_private: includePrivate, case_ids: includePrivate ? [caseId()] : [] }) });
    $('#backupResult').hidden = false; $('#backupResult').textContent = `恢复完成。新增资料 ${result.counts.documents_added || 0} 篇，版本 ${result.counts.versions_added || 0} 个，写法卡 ${result.counts.cards_added || 0} 张。跳过私人资料 ${result.counts.private_skipped || 0} 篇。`;
    await loadDocuments(); await loadCards(); await loadHistory();
  } catch (error) { $('#backupResult').hidden = false; $('#backupResult').textContent = '恢复失败：' + error.message; }
}
$('#downloadBackup').addEventListener('click', downloadBackup);
$('#restoreBackup').addEventListener('click', restoreBackup);
$('#providerForm').addEventListener('submit', async (event) => {
  event.preventDefault();
  const node = $('#providerResult'); node.textContent = '测试中…';
  try {
    await api('/api/provider', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({name: $('#providerName').value, base_url: $('#providerUrl').value, model: $('#providerModel').value, api_key: $('#providerKey').value}) });
    await api('/api/provider/test', { method: 'POST', headers: {'Content-Type':'application/json'}, body: '{}' });
    node.textContent = '连接测试成功'; await checkHealth();
  } catch (error) { node.textContent = '连接失败：' + error.message; }
});
async function loadCards() {
  try {
    const result = await api('/api/cards');
    $('#cards').innerHTML = result.cards?.length ? result.cards.map(card => `<article class="card-row"><strong>${esc(card.name)}</strong><small>${esc(card.applicable_document || '通用')} · ${esc(card.source || '未注明来源')} · ${card.confirmed ? '已确认' : '待确认'}</small><p>${esc(card.content)}</p><small>步骤：${(card.steps || []).map(esc).join('；') || '待补充'}</small></article>`).join('') : '<p class="muted">还没有写法卡。</p>';
  } catch (error) { $('#cards').innerHTML = `<p class="error-text">${esc(error.message)}</p>`; }
}
$('#refreshCards').addEventListener('click', loadCards);
$('#cardForm').addEventListener('submit', async (event) => {
  event.preventDefault();
  if (!$('#cardConfirmed').checked) return alert('请确认卡片不含私人案件事实');
  const split = (value) => value.split(/[,，]/).map(item => item.trim()).filter(Boolean);
  try {
    await api('/api/cards', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({
      name: $('#cardName').value.trim(), content: $('#cardContent').value.trim(), source: $('#cardSource').value.trim(),
      applicable_document: $('#cardDoc').value.trim(), issues: split($('#cardIssues').value), steps: split($('#cardSteps').value), forbidden: split($('#cardForbidden').value), confirmed: true
    }) });
    event.target.reset(); await loadCards();
  } catch (error) { alert(error.message); }
});
(async function init() {
  try { await checkHealth(); await loadCases(); await loadDocuments(); await loadHistory(); await loadCards(); } catch (error) { setStatus('初始化失败', 'error', error.message); }
})();
