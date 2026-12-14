'use strict';
// Arabic-Indic (٠-٩) and Persian (۰-۹) digits typed on an Arabic keyboard count as normal digits.
const westernDigits = (v) => String(v).replace(/[\u0660-\u0669]/g, (d) => d.charCodeAt(0) - 0x0660)
  .replace(/[\u06F0-\u06F9]/g, (d) => d.charCodeAt(0) - 0x06F0).replace(/\u066B/g, '.').replace(/\u066C/g, '');
// Emergency module dashboard. Polls /api/state and renders map, agent network, activity, approvals,
// incidents, resources and the Hub message log. No framework: plain JS for easy team editing.

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const time = (iso) => (iso ? iso.slice(11, 19) : '');
const api = async (path, opts = {}) => {
  const r = await fetch(path, { headers: { 'Content-Type': 'application/json' }, ...opts });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data?.error?.message || r.statusText);
  return data;
};
const AGENT_LABEL = {
  'emergency.intake-assessment': 'C1 Intake', 'emergency.secondary-risk-prediction': 'C2 Risk',
  'emergency.crisis-coordination': 'C3 Coord.', 'emergency.resource-dispatch': 'C4 Dispatch', 'emergency.public-warning': 'C5 Warning',
};
let STATE = null;

// ------------------------------------------------------------------ map
// Leaflet loads from a CDN; if it is unavailable (offline) the rest of the dashboard still works.
const HAS_MAP = typeof window.L !== 'undefined';
let map = null, layers = {};
if (HAS_MAP) {
  map = L.map('map', { zoomControl: true }).setView([31.5325, 35.0985], 15);
  L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', { maxZoom: 19, attribution: '&copy; OpenStreetMap contributors' }).addTo(map);
  layers = { incidents: L.layerGroup().addTo(map), resources: L.layerGroup().addTo(map), routes: L.layerGroup().addTo(map), other: L.layerGroup().addTo(map) };
  map.on('click', (e) => { $('rLat').value = e.latlng.lat.toFixed(4); $('rLon').value = e.latlng.lng.toFixed(4); });
} else {
  document.getElementById('map').innerHTML = '<p class="empty" style="padding:14px">Map library could not load (offline). Everything else works.</p>';
}

function renderMap(s) {
  if (!HAS_MAP) return;
  Object.values(layers).forEach((l) => l.clearLayers());
  const sevColor = { critical: '#fa5c74', major: '#fb986e', moderate: '#efc17b', minor: '#66dbe5', info: '#66dbe5' };
  s.incidents.filter((i) => i.state !== 'closed').forEach((i) => {
    L.circle([i.lat, i.lon], { radius: 60, color: sevColor[i.severity] || '#fa5c74', fillOpacity: 0.35, weight: 2 })
      .bindTooltip(`${i.incident_id} · ${i.category} · ${i.severity}`).addTo(layers.incidents);
    const w = s.warnings.find((x) => x.incident_id === i.incident_id && x.status === 'released');
    if (w) L.circle([i.lat, i.lon], { radius: w.radius_m, color: '#efc17b', fill: false, dashArray: '6 6', weight: 1.5 }).bindTooltip('Public warning zone').addTo(layers.incidents);
  });
  s.resources.forEach((r) => {
    const color = r.status === 'available' ? '#61d7ad' : r.status === 'reserved' ? '#efc17b' : '#66dbe5';
    L.circleMarker([r.lat, r.lon], { radius: r.resource_type === 'ambulance' ? 7 : 6, color: '#0b1622', weight: 2, fillColor: color, fillOpacity: 1 })
      .bindTooltip(`${r.resource_id} (${r.resource_type}) · ${r.status}`).addTo(layers.resources);
  });
  const seen = new Set();
  s.routes.forEach((rt) => {
    if (!rt.geometry || seen.has(rt.resource_id)) return;
    seen.add(rt.resource_id);
    L.polyline(rt.geometry.coordinates.map(([lon, lat]) => [lat, lon]), { color: '#66dbe5', weight: 3, opacity: 0.7 })
      .bindTooltip(`${rt.route_id} · ETA ${Math.round(rt.eta_s / 60)} min · road v${rt.road_state_version}`).addTo(layers.routes);
  });
  s.external.forEach((x) => {
    if (x.key.startsWith('hydrants:')) (x.payload.hydrants || []).forEach((h) =>
      L.circleMarker([h.location.lat, h.location.lon], { radius: 5, color: '#3fa7ff', fillColor: '#3fa7ff', fillOpacity: 1 })
        .bindTooltip(`${h.hydrant_id} · ${h.pressure_kpa} kPa (advisory)`).addTo(layers.other));
    if (x.key.startsWith('road:') && x.payload.state === 'closed' && x.payload.geometry)
      L.polyline(x.payload.geometry.coordinates.map(([lon, lat]) => [lat, lon]), { color: '#fa5c74', weight: 6, dashArray: '4 6' })
        .bindTooltip(`${x.payload.segment_id} closed`).addTo(layers.other);
  });
  s.facilities.forEach((f) => L.circleMarker([f.lat, f.lon], { radius: 4, color: '#a4b8cb', fillOpacity: 0.6 }).bindTooltip(`${f.facility_id}: ${f.name}`).addTo(layers.other));
}

// ------------------------------------------------------------------ agent network
const NODES = {
  'emergency.intake-assessment': { x: 250, y: 55, label: 'C1 Intake & Assessment' },
  'emergency.secondary-risk-prediction': { x: 85, y: 165, label: 'C2 Secondary Risk' },
  'emergency.crisis-coordination': { x: 250, y: 165, label: 'C3 Crisis Coordination', hub: true },
  'emergency.resource-dispatch': { x: 165, y: 280, label: 'C4 Resource Dispatch' },
  'emergency.public-warning': { x: 340, y: 280, label: 'C5 Public Warning' },
  transportation: { x: 620, y: 35, label: 'Transportation', ext: true },
  healthcare: { x: 620, y: 80, label: 'Healthcare', ext: true },
  energy: { x: 620, y: 125, label: 'Energy', ext: true },
  water: { x: 620, y: 170, label: 'Water', ext: true },
  waste: { x: 620, y: 215, label: 'Waste', ext: true },
  education: { x: 620, y: 260, label: 'Education', ext: true },
  platform: { x: 620, y: 305, label: 'Platform (map, network)', ext: true },
};
const EDGES = [
  ['emergency.intake-assessment', 'emergency.crisis-coordination'], ['emergency.crisis-coordination', 'emergency.secondary-risk-prediction'],
  ['emergency.crisis-coordination', 'emergency.resource-dispatch'], ['emergency.crisis-coordination', 'emergency.public-warning'],
  ['emergency.resource-dispatch', 'transportation'], ['emergency.crisis-coordination', 'transportation'],
  ['emergency.crisis-coordination', 'healthcare'], ['emergency.resource-dispatch', 'healthcare'],
  ['emergency.crisis-coordination', 'energy'], ['emergency.crisis-coordination', 'water'], ['emergency.intake-assessment', 'water'],
  ['emergency.intake-assessment', 'waste'], ['emergency.crisis-coordination', 'waste'], ['emergency.public-warning', 'education'],
  ['emergency.resource-dispatch', 'platform'],
];
const PARTNER_MODULE = (agentId) => (agentId && !agentId.startsWith('emergency.') ? agentId.split('.')[0] : agentId);

function renderNet(s) {
  const svg = $('net');
  const now = Date.now();
  const hot = new Set();
  const recent = (iso) => iso && now - new Date(iso).getTime() < 6000;
  s.activity.filter((a) => recent(a.created_at) && a.counterpart_agent_id).forEach((a) => {
    hot.add([a.agent_id, PARTNER_MODULE(a.counterpart_agent_id)].sort().join('|'));
  });
  s.messages.filter((m) => recent(m.created_at)).forEach((m) => {
    const own = m.direction === 'out' ? m.source_agent_id : null;
    const ext = m.direction === 'out' ? m.target_module : PARTNER_MODULE(m.source_agent_id);
    const agent = own || guessReceiver(m);
    if (agent) hot.add([agent, ext].sort().join('|'));
  });
  const statusOf = {};
  s.agents.forEach((a) => { statusOf[a.agent_id] = a.last?.status || 'idle'; });
  const colour = { completed: '#61d7ad', error: '#fa8d9d', waiting: '#efc17b', sending: '#66dbe5', processing: '#66dbe5', active: '#66dbe5', idle: '#7f93a6' };
  let out = '<defs><marker id="ar" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="5" markerHeight="5" orient="auto"><path d="M0 0L10 5L0 10z" fill="#66dbe5"/></marker></defs>';
  EDGES.forEach(([a, b]) => {
    const A = NODES[a], B = NODES[b];
    const on = hot.has([a, b].sort().join('|'));
    out += `<line x1="${A.x}" y1="${A.y}" x2="${B.ext ? B.x - 70 : B.x}" y2="${B.y}" stroke="${on ? '#66dbe5' : '#2a4054'}" stroke-width="${on ? 3 : 1.2}" ${on ? 'stroke-dasharray="6 4"' : ''}><animate attributeName="stroke-dashoffset" from="20" to="0" dur="0.6s" repeatCount="indefinite"/></line>`;
  });
  Object.entries(NODES).forEach(([id, n]) => {
    if (n.ext) {
      out += `<rect x="${n.x - 70}" y="${n.y - 14}" width="150" height="28" rx="7" fill="#142536" stroke="#30485c"/><text x="${n.x + 5}" y="${n.y + 4}" text-anchor="middle" fill="#a4b8cb" font-size="12">${n.label}</text>`;
    } else {
      const st = statusOf[id] || 'idle';
      out += `<g><circle cx="${n.x}" cy="${n.y}" r="${n.hub ? 30 : 24}" fill="#142536" stroke="${colour[st] || '#7f93a6'}" stroke-width="${n.hub ? 3 : 2.2}"/>` +
        `<text x="${n.x}" y="${n.y + 4}" text-anchor="middle" fill="#eef5fb" font-size="13" font-weight="700">${n.label.slice(0, 2)}</text>` +
        `<text x="${n.x}" y="${n.y + (n.hub ? 46 : 40)}" text-anchor="middle" fill="#cfe0ee" font-size="11.5">${n.label.slice(3)}</text>` +
        `<text x="${n.x}" y="${n.y + (n.hub ? 59 : 53)}" text-anchor="middle" fill="${colour[st]}" font-size="10.5">${st}</text></g>`;
    }
  });
  svg.innerHTML = out;
}
function guessReceiver(m) {
  const map = { 'transportation.road.closed': 'emergency.resource-dispatch', 'transportation.road.reopened': 'emergency.resource-dispatch',
    'healthcare.transport.plan': 'emergency.resource-dispatch', 'emergency.resource.reserve': 'emergency.resource-dispatch',
    'emergency.resource.dispatch': 'emergency.resource-dispatch', 'healthcare.transport.invalidated': 'emergency.resource-dispatch',
    'transportation.route.plan': 'emergency.resource-dispatch', 'emergency.report.review': 'emergency.intake-assessment',
    'water.quality.alert': 'emergency.intake-assessment', 'water.incident.verified': 'emergency.intake-assessment' };
  return map[m.name] || 'emergency.crisis-coordination';
}

// ------------------------------------------------------------------ panels
function renderBadges(s) {
  const b = [];
  b.push(`<span class="badge ${s.hub.connected ? 'ok' : 'bad'}" title="${esc(s.hub.last_error || 'no errors')}">Hub <b>${esc(s.hub.mode)}</b></span>`);
  b.push(`<span class="badge ${s.llm.enabled ? (s.llm.last_error ? 'warn' : 'ok') : 'warn'}" title="${esc(s.llm.last_error || '')}">LLM <b>${esc(s.llm.enabled ? `${s.llm.provider} · ${s.llm.model}` : 'rules only')}</b></span>`);
  b.push(`<span class="badge">road_state_version <b>${s.road_state_version}</b></span>`);
  b.push(`<span class="badge ok">/health <b>ok</b></span>`);
  $('badges').innerHTML = b.join('');
}

function renderActivity(s) {
  $('activity').innerHTML = s.activity.map((a) => `<div class="act"><span class="t">${time(a.created_at)}</span>` +
    `<span class="who">${esc(AGENT_LABEL[a.agent_id] || a.agent_id)}</span>` +
    `<span><span class="st ${esc(a.status)}">${esc(a.status)}</span>${esc(a.summary)}${a.decided_by ? `<span class="tag ${a.decided_by.includes('llm') ? 'llm' : ''}">${esc(a.decided_by)}</span>` : ''}</span></div>`).join('') || '<p class="empty">No activity yet.</p>';
}

function renderApprovals(s) {
  const pending = s.approvals.filter((a) => a.status === 'pending');
  $('approvals').innerHTML = pending.map((a) => {
    const d = a.details || {};
    const text = d.message_ar ? `<div class="warnbox">${esc(d.message_ar)}\n\n${esc(d.message_en)}</div>` : d.summary ? `<div class="warnbox">${esc(d.summary)}</div>` : '';
    return `<div class="card"><h3><span>${esc(a.title)}</span><span class="tag">${esc(a.requested_by)}</span></h3>` +
      `<p>${esc(a.incident_id)} · ${esc(a.action)} · ref ${esc(a.approval_ref)}</p>${text}` +
      `<div class="acts"><button class="small ok" data-approve="${esc(a.approval_ref)}">Approve</button><button class="small no" data-reject="${esc(a.approval_ref)}">Reject</button></div></div>`;
  }).join('') || '<p class="empty">Nothing waiting for approval.</p>';
}

function renderIncidents(s) {
  $('incidents').innerHTML = s.incidents.map((i) => {
    const risks = (i.risks?.risks || []).slice(0, 3).map((r) => `<li>${esc(r.risk)} (${Math.round(r.likelihood * 100)}%)</li>`).join('');
    const plan = (i.plan?.actions || []).join(', ');
    const med = i.medical?.care_needs ? `<p>Healthcare: ${esc(i.medical.patient_count)} patient(s), ${esc(i.medical.care_needs.join(', '))}</p>` : '';
    return `<div class="card"><h3><span>${esc(i.incident_id)}</span><span class="sev ${esc(i.severity)}">${esc(i.severity)}</span></h3>` +
      `<p><b>${esc(i.category)}</b> · ${esc(i.state)} · ${esc(i.priority)} · ${i.report_count} report(s) · ${i.patient_count} patient(s)${i.decided_by ? `<span class="tag ${i.decided_by.includes('llm') ? 'llm' : ''}">${esc(i.decided_by)}</span>` : ''}</p>` +
      `<p>${esc(i.summary)}</p>${med}` +
      (plan ? `<p>Plan: ${esc(plan)}</p>` : '') + (risks ? `<ul class="risks">${risks}</ul>` : '') +
      `<div class="acts">${i.state !== 'closed' ? `<button class="small" data-close="${esc(i.incident_id)}">Confirm safe &amp; close</button><button class="small" data-evac="${esc(i.incident_id)}">Evacuation routes</button>` : ''}` +
      `<button class="small ghost" data-trace="${esc(i.incident_id)}">Trace JSON</button></div></div>`;
  }).join('') || '<p class="empty">No incidents. Send a report or run a scenario.</p>';
}

function renderResources(s) {
  $('resources').innerHTML = `<table><tr><th>Resource</th><th>Type</th><th>Status</th></tr>${s.resources.map((r) =>
    `<tr><td>${esc(r.resource_id)}</td><td>${esc(r.resource_type)}</td><td>${esc(r.status)}</td></tr>`).join('')}</table>`;
}

function renderMessages(s) {
  $('messages').innerHTML = s.messages.map((m) => `<div class="msg" data-msg="${esc(m.message_id)}">` +
    `<span class="dir ${m.direction}">${m.direction === 'in' ? 'IN' : 'OUT'}</span>` +
    `<span><b>${esc(m.name || m.message_type)}</b> <span class="meta">${esc(m.message_type)}${m.status ? ' · ' + esc(m.status) : ''} · ${esc(m.relationship_id || 'platform')} · ${m.direction === 'in' ? 'from ' + esc(m.source_agent_id) : 'to ' + esc(m.target_module)}</span></span>` +
    `<span class="meta">${time(m.created_at)}</span></div>`).join('') || '<p class="empty">No Hub messages yet.</p>';
}

async function refresh() {
  try {
    const s = await api('/api/state');
    STATE = s;
    renderBadges(s); renderMap(s); renderNet(s); renderActivity(s); renderApprovals(s); renderIncidents(s); renderResources(s); renderMessages(s);
  } catch (e) { console.warn(e); }
}

// ------------------------------------------------------------------ actions
document.addEventListener('click', async (e) => {
  const t = e.target.closest('button, .msg');
  if (!t) return;
  try {
    if (t.dataset.approve) await api(`/api/approvals/${t.dataset.approve}/approve`, { method: 'POST' });
    else if (t.dataset.reject) await api(`/api/approvals/${t.dataset.reject}/reject`, { method: 'POST' });
    else if (t.dataset.close) await api(`/api/incidents/${t.dataset.close}/close`, { method: 'POST' });
    else if (t.dataset.evac) await api(`/api/incidents/${t.dataset.evac}/evacuation`, { method: 'POST' });
    else if (t.dataset.trace) showJson(`Trace ${t.dataset.trace}`, await api(`/api/incidents/${t.dataset.trace}/trace`));
    else if (t.dataset.msg) { const m = await api(`/api/messages/${t.dataset.msg}`); showJson(`${m.direction.toUpperCase()} message`, m.envelope); }
    else if (t.dataset.scn) await api(`/api/scenarios/${t.dataset.scn}`, { method: 'POST' });
    else return;
    refresh();
  } catch (err) { alert(err.message); }
});

function showJson(title, obj) {
  $('dlgTitle').textContent = title;
  $('dlgBody').textContent = JSON.stringify(obj, null, 2);
  $('jsonDlg').showModal();
}
$('dlgClose').onclick = () => $('jsonDlg').close();

$('reportForm').onsubmit = async (e) => {
  e.preventDefault();
  try {
    await api('/api/reports', { method: 'POST', body: JSON.stringify({
      text: $('rText').value, lat: parseFloat(westernDigits($('rLat').value)), lon: parseFloat(westernDigits($('rLon').value)),
      category_hint: $('rCat').value || null, facility_id: $('rFac').value || null }) });
    $('rText').value = '';
    refresh();
  } catch (err) { alert(err.message); }
};

$('resetBtn').onclick = async () => { if (confirm('Reset all demo data?')) { await api('/api/reset', { method: 'POST' }); refresh(); } };

(async function init() {
  try {
    const sc = await api('/api/scenarios');
    $('scnNote').textContent = sc.available ? 'local mock partners' : 'disabled: real Hub in use';
    $('scenarios').innerHTML = Object.entries(sc.scenarios).map(([id, desc]) =>
      `<button class="${id.startsWith('NEG') ? 'neg' : id.startsWith('SCN') ? 'scn' : 'evt'}" data-scn="${id}" ${sc.available ? '' : 'disabled'}>${id}<small>${esc(desc)}</small></button>`).join('');
  } catch (e) { console.warn(e); }
  refresh();
  setInterval(refresh, 1200);
})();
