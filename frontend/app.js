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
  $('#researchResult').hidden = false;
  $('#researchResult').innerHTML = `<div class="result-head"><strong>${esc(task.status)}</strong><a class="button-link" href="${backend}/api/tasks/${encodeURIComponent(task.id)}/export${caseId() ? `?case_id=${encodeURIComponent(caseId())}` : ''}">下载 Word</a></div><pre>${esc(task.answer || '')}</pre><h3>引用与原文回查</h3>${citations.length ? citations.map((c, i) => `<article class="citation"><strong>[${i + 1}] ${esc(c.title)} · ${esc(c.location)}</strong><p>${esc(c.text)}</p><small>${esc(c.url || c.source || '')} · ${esc(c.verification || '待核实')}</small></article>`).join('') : '<p class="muted">没有可靠命中。</p>'}`;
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
$('#providerForm').addEventListener('submit', async (event) => {
  event.preventDefault();
  const node = $('#providerResult'); node.textContent = '测试中…';
  try {
    await api('/api/provider', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({name: $('#providerName').value, base_url: $('#providerUrl').value, model: $('#providerModel').value, api_key: $('#providerKey').value}) });
    await api('/api/provider/test', { method: 'POST', headers: {'Content-Type':'application/json'}, body: '{}' });
    node.textContent = '连接测试成功'; await checkHealth();
  } catch (error) { node.textContent = '连接失败：' + error.message; }
});
(async function init() {
  try { await checkHealth(); await loadCases(); await loadDocuments(); await loadHistory(); } catch (error) { setStatus('初始化失败', 'error', error.message); }
})();
