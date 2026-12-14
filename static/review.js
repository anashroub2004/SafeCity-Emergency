// Review scenarios: JSON playback and manual entry run the same workflow (POST /api/review-scenario/run).
const $ = (id) => document.getElementById(id);
const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
let chosen = null;   // { name, text } of the picked file

async function api(path, opts) {
  const res = await fetch(path, opts);
  const data = await res.json().catch(() => ({ error: { message: `Server answered ${res.status}` } }));
  return { ok: res.ok, data };
}

// ---------------------------------------------------------------- state panel
function renderState(s) {
  const last = s.last_result;
  const rsv = s.reservations.length
    ? s.reservations.map((r) => `${esc(r.reservation_id)} &middot; ${esc(r.resource_id)} &middot; ${esc(r.plan_id)} &middot; ${esc(r.status)}`).join('<br>')
    : 'none';
  $('state').innerHTML = '<b>Scenario state</b>' +
    `<div class="row2"><span class="muted">Last run</span><span>${last ? `${esc(last.filename || 'manual entry')} &rarr; <b>${esc(last.decision)}</b>${last.reason_code ? ` (${esc(last.reason_code)})` : ''}` : 'none yet'}</span></div>` +
    `<div class="row2"><span class="muted">Reservations</span><span style="text-align:right">${rsv}</span></div>` +
    `<div class="row2"><span class="muted">Simulation time</span><span>${s.last_simulation_time ? `${esc(s.last_simulation_time)} (fixed during the last run)` : 'set by each run'}</span></div>` +
    (s.local_hub ? '' : '<div class="errbox">HUB_URL is set: scenario playback needs the local mock Hub.</div>') +
    '<button class="chip warn" id="resetBtn">Reset scenario state</button>' +
    '<div class="small muted" style="margin-top:8px">Finished reviewing? Reset, then the citizen app starts from a clean city.</div>';
  $('resetBtn').onclick = async () => {
    const { data } = await api('/api/review-scenario/reset', { method: 'POST' });
    renderState(data);
    $('result').classList.add('hidden'); $('empty').classList.remove('hidden');
    hideErrors();
  };
}
const loadState = async () => { const { data } = await api('/api/review-scenario/state'); renderState(data); if (data.last_result) renderResult(data.last_result); };

// ---------------------------------------------------------------- errors
function hideErrors() { $('fileErr').classList.add('hidden'); $('manErr').classList.add('hidden'); }
function showError(box, data) {
  const e = data.error || {};
  $(box).innerHTML = `<b>${esc(e.message || 'The input was not run.')}</b>` +
    (e.problems ? `<ul>${e.problems.map((p) => `<li><code>${esc(p.path)}</code> ${esc(p.problem)}</li>`).join('')}</ul>` : '') +
    '<div>Nothing was reset or run: the last result and the scenario state on this page are unchanged. Load a valid file to continue.</div>';
  $(box).classList.remove('hidden');
  $(box).scrollIntoView({ behavior: 'smooth', block: 'center' });
}

// ---------------------------------------------------------------- run
async function run(body, errBox) {
  hideErrors();
  const { ok, data } = await api('/api/review-scenario/run', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  if (!ok) { showError(errBox, data); loadStateOnly(); return; }
  renderResult(data);
  loadStateOnly();
  $('outcome').scrollIntoView({ behavior: 'smooth', block: 'start' });
}
const loadStateOnly = async () => { const { data } = await api('/api/review-scenario/state'); renderState(data); };

// file picker and drop zone
$('fileInput').onchange = (e) => pick(e.target.files[0]);
['dragover', 'dragenter'].forEach((t) => $('drop').addEventListener(t, (e) => { e.preventDefault(); $('drop').classList.add('over'); }));
['dragleave', 'drop'].forEach((t) => $('drop').addEventListener(t, (e) => { e.preventDefault(); $('drop').classList.remove('over'); }));
$('drop').addEventListener('drop', (e) => pick(e.dataTransfer.files[0]));
async function pick(file) {
  if (!file) return;
  chosen = { name: file.name, text: await file.text() };
  $('fileLabel').innerHTML = `<b>${esc(file.name)}</b> &middot; ${file.size} bytes &middot; click to choose another`;
  $('runFile').disabled = false;
}
$('runFile').onclick = () => chosen && run({ source: 'file', filename: chosen.name, content: chosen.text }, 'fileErr');

async function shipped(name) { const r = await fetch(`/api/review-scenario/files/${encodeURIComponent(name)}`); return r.text(); }
(async () => {
  const { data } = await api('/api/review-scenario/files');
  $('quick').innerHTML = data.files.map((f) => `<button class="chip ${f.includes('malformed') ? 'warn' : ''}" data-file="${esc(f)}">Run ${esc(f)}</button>`).join('');
  document.querySelectorAll('[data-file]').forEach((b) => {
    b.onclick = async () => run({ source: 'file', filename: b.dataset.file, content: await shipped(b.dataset.file) }, 'fileErr');
  });
})();

// ---------------------------------------------------------------- manual entry
// Arabic-Indic (٠-٩) and Persian (۰-۹) digits typed on an Arabic keyboard count as normal digits.
const westernDigits = (v) => String(v).replace(/[\u0660-\u0669]/g, (d) => d.charCodeAt(0) - 0x0660)
  .replace(/[\u06F0-\u06F9]/g, (d) => d.charCodeAt(0) - 0x06F0).replace(/\u066B/g, '.').replace(/\u066C/g, '');
const F = $('manual');
const val = (n) => F.elements[n].value.trim();
const num = (n) => (val(n) === '' ? null : Number(westernDigits(val(n))));
function manualDoc() {
  const doc = {
    schema: 'emergency.review-scenario/1', scenario_id: 'SCN-R11-ambulance-reservation', case: 'manual entry',
    title: 'Manual entry', simulation_time: val('simulation_time'),
    incident: { incident_id: val('incident_id'), category: val('category'), severity: val('severity'), priority: val('priority'),
      patient_count: num('patient_count'), location: { lat: num('lat'), lon: num('lon') } },
    existing_reservations: F.elements.has_existing.checked ? [{ reservation_id: val('ex_reservation_id'), resource_id: val('ex_resource_id'),
      plan_id: val('ex_plan_id'), plan_version: num('ex_plan_version'), expires_at: val('ex_expires_at') }] : [],
    partner_message: { source_agent_id: 'healthcare.ambulance-planning', message_type: 'task_request', relationship_id: 'R11',
      payload: { task_type: 'emergency.resource.reserve', plan_id: val('plan_id'), plan_version: num('plan_version'),
        resource_type: val('resource_type'), requested_until: val('requested_until') } },
  };
  if (val('exp_decision')) {
    doc.expected = { decision: val('exp_decision'), reason_code: val('exp_reason') || null };
    if (val('exp_after') !== '') doc.expected.reservations_for_plan_after = num('exp_after');
  }
  return doc;
}
const syncJson = () => { $('manualJson').textContent = JSON.stringify(manualDoc(), null, 2); $('existing').classList.toggle('off', !F.elements.has_existing.checked); };
F.addEventListener('input', syncJson);
F.addEventListener('change', syncJson);
F.onsubmit = (e) => { e.preventDefault(); run({ source: 'manual', scenario: manualDoc() }, 'manErr'); };
$('download').onclick = () => {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([JSON.stringify(manualDoc(), null, 2)], { type: 'application/json' }));
  a.download = 'scenario_manual.json'; a.click();
};
function fill(d) {
  const set = (n, v) => { F.elements[n].value = v ?? ''; };  // values from the JSON files keep 0-9 digits
  set('simulation_time', d.simulation_time);
  const i = d.incident || {};
  set('incident_id', i.incident_id); set('category', i.category); set('severity', i.severity); set('priority', i.priority);
  set('patient_count', i.patient_count); set('lat', i.location?.lat); set('lon', i.location?.lon);
  const p = d.partner_message?.payload || {};
  set('plan_id', p.plan_id); set('plan_version', p.plan_version); set('resource_type', p.resource_type); set('requested_until', p.requested_until);
  const ex = (d.existing_reservations || [])[0];
  F.elements.has_existing.checked = !!ex;
  set('ex_reservation_id', ex?.reservation_id || 'RSV-EXIST-0001'); set('ex_resource_id', ex?.resource_id || 'AMB-DEMO-01');
  set('ex_plan_id', ex?.plan_id || p.plan_id); set('ex_plan_version', ex?.plan_version || p.plan_version);
  set('ex_expires_at', ex?.expires_at || '');
  const x = d.expected || {};
  set('exp_decision', x.decision || ''); set('exp_reason', x.reason_code || ''); set('exp_after', x.reservations_for_plan_after ?? '');
  syncJson();
}
document.querySelectorAll('[data-fill]').forEach((b) => { b.onclick = async () => { fill(JSON.parse(await shipped(b.dataset.fill))); hideErrors(); }; });

// ---------------------------------------------------------------- result
function renderResult(r) {
  $('empty').classList.add('hidden');
  $('result').classList.remove('hidden');
  const good = r.decision === 'accepted';
  const same = (r.same_inputs_as || []).length
    ? `<div class="note">Identical decision inputs to ${r.same_inputs_as.map((f) => `<code>${esc(f)}</code>`).join(', ')} (input fingerprint <code>${esc(r.input_fingerprint)}</code>).</div>` : '';
  const checks = r.checks && r.checks.length
    ? `<table class="t"><tr><th>Check</th><th>Expected</th><th>Actual</th><th></th></tr>${r.checks.map((c) =>
      `<tr><td>${esc(c.field)}</td><td>${esc(c.expected ?? 'null')}</td><td>${esc(c.actual ?? 'null')}</td><td class="${c.ok ? 'ok' : 'no'}">${c.ok ? '&#10003; match' : '&#10007; differs'}</td></tr>`).join('')}</table>` +
      `<div class="note ${r.matches_expected ? '' : 'bad'}">${r.matches_expected ? 'Actual result matches the expected result.' : 'Actual result differs from the expected result.'}</div>`
    : '<p class="small muted">No expected result was given, so nothing was compared.</p>';
  $('outcome').className = `card outcome ${good ? '' : 'bad'}`;
  $('outcome').innerHTML =
    `<div class="tag">${good ? 'Accepted' : `Rejected &middot; ${esc(r.reason_code)}`}</div>` +
    `<h2>${esc(r.outcome_title)}</h2><p class="reason">${esc(r.reason)}</p>` +
    `<p class="small"><b>What happens next:</b> ${esc(r.next_step)}</p>` +
    `<p class="small"><b>Second reservation created:</b> <span class="${r.second_reservation_created ? 'no' : 'ok'}">${r.second_reservation_created ? 'yes' : 'no'}</span></p>` +
    checks + same +
    `<div class="meta"><span>Source: ${esc(r.source === 'file' ? `file ${r.filename || ''}` : 'manual entry')}</span><span>Case: ${esc(r.case)}</span>` +
    `<span>Simulation time: ${esc(r.simulation_time)}</span><span>Run ${esc(r.run_id)} finished ${esc(r.finished_at)}</span></div>`;

  const i = r.inputs, inc = i.incident, p = i.partner_message.payload;
  const exist = i.existing_reservations.length
    ? i.existing_reservations.map((x) => `${esc(x.reservation_id)}: ${esc(x.resource_id)} for ${esc(x.plan_id)} v${esc(x.plan_version)}, expires ${esc(x.expires_at)}`).join('<br>')
    : 'none';
  $('inputs').innerHTML = `<dl class="kv">
    <dt>Scenario</dt><dd>${esc(i.scenario_id)} &middot; case <b>${esc(i.case)}</b>${i.title ? ` &middot; ${esc(i.title)}` : ''}</dd>
    <dt>Simulation time</dt><dd>${esc(i.simulation_time)}</dd>
    <h3>Incident</h3>
    <dt>incident_id</dt><dd>${esc(inc.incident_id)}</dd>
    <dt>Type, severity, priority</dt><dd>${esc(inc.category)}, ${esc(inc.severity)}, ${esc(inc.priority)}</dd>
    <dt>Patients</dt><dd>${esc(inc.patient_count)}</dd>
    <dt>Location</dt><dd>${esc(inc.location.lat)}, ${esc(inc.location.lon)}</dd>
    <h3>Request from Healthcare H4</h3>
    <dt>Contract</dt><dd>${esc(p.task_type)} (R11, task_request)</dd>
    <dt>plan_id / plan_version</dt><dd>${esc(p.plan_id)} / ${esc(p.plan_version)}</dd>
    <dt>resource_type</dt><dd>${esc(p.resource_type)}</dd>
    <dt>requested_until</dt><dd>${esc(p.requested_until)}</dd>
    <h3>Existing reservations loaded</h3><dt>Reservations</dt><dd>${exist}</dd></dl>`;

  $('agents').innerHTML = r.agents.map((a) => `<div class="agent ${a.participates ? 'on' : ''} ${a.code === 'H4' ? 'partner' : ''}">
      <div class="code">${esc(a.code)}</div>
      <div><b>${esc(a.name)}</b> <span class="small muted"><code>${esc(a.agent_id)}</code></span><div class="role">${esc(a.role)}</div>
      ${a.actions.length ? `<ul>${a.actions.map((x) => `<li><b>${esc(x.action)}</b>: ${esc(x.summary)}</li>`).join('')}</ul>` : ''}</div>
      <div>${a.participates ? '<span class="pill ok">Participates</span>' : '<span class="off">Not involved</span>'}</div></div>`).join('');

  const before = new Set(r.reservations_before.map((x) => x.reservation_id));
  const rows = (list, markNew) => list.length ? list.map((x) => `<tr class="${markNew && !before.has(x.reservation_id) ? 'new' : ''}"><td>${esc(x.reservation_id)}</td><td>${esc(x.resource_id)}</td><td>${esc(x.plan_id)} v${esc(x.plan_version)}</td><td>${esc(x.status)}</td><td>${esc(x.expires_at)}</td></tr>`).join('')
    : '<tr><td colspan="5" class="muted">none</td></tr>';
  const head = '<tr><th>Reservation</th><th>Resource</th><th>Plan</th><th>Status</th><th>Expires</th></tr>';
  $('rsv').innerHTML = `<p class="small muted" style="margin:0">Before the request</p><table class="t">${head}${rows(r.reservations_before, false)}</table>` +
    `<p class="small muted" style="margin:14px 0 0">After the request (new rows in green)</p><table class="t">${head}${rows(r.reservations_after, true)}</table>`;

  $('msgs').innerHTML = r.messages.map((m) => {
    const inbound = m.target_module === 'emergency';
    const reason = m.payload && m.payload.reason_code ? ` &middot; <b>${esc(m.payload.reason_code)}</b>` : '';
    return `<details class="msg"><summary><span class="dir ${inbound ? '' : 'out'}">${inbound ? 'IN' : 'OUT'}</span>` +
      `<b>${esc(m.message_type)}</b> ${esc(m.payload?.task_type || '')} ${m.status ? `&middot; ${esc(m.status)}` : ''}${reason}` +
      `<span class="small muted">${esc(m.source_agent_id)} &rarr; ${esc(m.target_module)}</span></summary><pre>${esc(JSON.stringify(m, null, 2))}</pre></details>`;
  }).join('');
  $('log').textContent = r.log.join('\n');
}

loadState();
(async () => fill(JSON.parse(await shipped('scenario_success.json'))))();
