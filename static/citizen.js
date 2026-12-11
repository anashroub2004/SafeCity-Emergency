'use strict';
// SafeCity Emergency - citizen app. Plain JS, no build step.
// Views: #home, #report, #track/<incident_id>. Reports are kept in this browser (localStorage).

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const HAS_MAP = typeof window.L !== 'undefined';
const DEFAULT_POS = { lat: 31.5326, lon: 35.0998 };   // demo area (shared synthetic fixtures)

const TYPES = {
  fire: { icon: '\u{1F525}', label: 'Fire', hurt: 0, chips: [
    ['Inside a building', 'The fire is inside a building.'], ['People inside', 'People may still be inside.'],
    ['Heavy smoke', 'There is heavy smoke.'], ['Spreading fast', 'The flames are spreading.']] },
  road: { icon: '\u{1F697}', label: 'Road accident', hurt: 1, chips: [
    ['Someone unconscious', 'Someone is unconscious.'], ['Someone trapped', 'Someone is trapped in a vehicle.'],
    ['Vehicle on fire', 'A vehicle is on fire.'], ['Road blocked', 'The road is blocked.']] },
  medical: { icon: '\u{1F691}', label: 'Medical', hurt: 1, chips: [
    ['Unconscious', 'The person is unconscious.'], ['Not breathing', 'The person is not breathing.'],
    ['Heavy bleeding', 'There is heavy bleeding.'], ['Chest pain', 'The person has chest pain (heart).']] },
  gas: { icon: '☣️', label: 'Gas leak', hurt: 0, chips: [
    ['Strong smell', 'There is a strong gas smell.'], ['People feel sick', 'People feel sick.'], ['Near homes', 'It is close to homes.']] },
  flood: { icon: '\u{1F30A}', label: 'Flood', hurt: 0, chips: [
    ['Water entering homes', 'Water is entering homes.'], ['Road flooded', 'The road is flooded.'], ['Someone trapped', 'Someone is trapped by the water.']] },
  other: { icon: '❓', label: 'Something else', hurt: 0, chips: [] },
};
const HINT = (type, chips) => ({ fire: chips.includes(0) ? 'building_fire' : 'fire', road: 'road_accident', medical: 'medical', gas: 'hazmat', flood: 'flood' }[type] || null);
const CAT_ICON = { building_fire: '\u{1F525}', fire: '\u{1F525}', road_accident: '\u{1F697}', medical: '\u{1F691}', hazmat: '☣️', flood: '\u{1F30A}',
  suspected_smoke: '\u{1F4A8}', water_quality: '\u{1F4A7}', water_incident: '\u{1F4A7}', other: '❓' };
const TIPS = {
  fire: ['Leave the building and stay out.', 'Stay low if there is smoke.', 'Do not use lifts.', 'Keep the road clear for fire trucks.'],
  road_accident: ['Do not move injured people unless they are in danger.', 'Turn on hazard lights and keep away from traffic.', 'Keep the road clear for the ambulance.'],
  medical: ['Stay with the person and keep them calm.', 'If you are trained, start first aid.', 'Unlock the door and turn on the lights for the team.'],
  hazmat: ['Do not switch lights on or off and do not use flames.', 'Leave the area and move upwind.', 'Keep other people away.'],
  flood: ['Move to higher ground.', 'Do not walk or drive through flood water.'],
  other: ['Keep a safe distance.', 'Follow instructions from emergency teams.'],
};
const AGENT_ICON = { C1: '\u{1F4CB}', C2: '\u{1F4C8}', C3: '\u{1F9ED}', C4: '\u{1F692}', C5: '\u{1F4E2}' };
const SERVICES = [['transportation', '\u{1F6A6} Transportation'], ['healthcare', '\u{1F3E5} Healthcare'], ['energy', '⚡ Energy'], ['water', '\u{1F4A7} Water']];

const api = async (path, opts = {}) => {
  const r = await fetch(path, { headers: { 'Content-Type': 'application/json' }, ...opts });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data?.error?.message || data?.detail?.[0]?.msg || r.statusText);
  return data;
};
const store = {
  list() { try { return JSON.parse(localStorage.getItem('safecity_reports') || '[]'); } catch { return []; } },
  add(item) { try { localStorage.setItem('safecity_reports', JSON.stringify([item, ...this.list().filter((r) => r.id !== item.id)].slice(0, 10))); } catch { /* storage unavailable */ } },
};

// ------------------------------------------------------------------ routing
let pollTimer = null;
function show(view) {
  ['home', 'report', 'track'].forEach((v) => $(`v-${v}`).classList.toggle('hidden', v !== view));
  $('backBtn').classList.toggle('hidden', view === 'home');
  clearInterval(pollTimer);
  window.scrollTo(0, 0);
}
function route() {
  const h = location.hash.slice(1);
  if (h.startsWith('track/')) { show('track'); startTracking(h.slice(6)); }
  else if (h === 'report') { show('report'); startReport(); }
  else { show('home'); renderHome(); }
}
window.addEventListener('hashchange', route);
$('backBtn').onclick = () => { location.hash = 'home'; };
$('startBtn').onclick = () => { location.hash = 'report'; };

// ------------------------------------------------------------------ home
async function renderHome() {
  const items = store.list();
  if (!items.length) { $('reportList').innerHTML = '<p class="muted small">No reports yet.</p>'; return; }
  $('reportList').innerHTML = items.map((r) => `<div class="report-item" data-id="${esc(r.id)}"><div class="ic">${TYPES[r.type]?.icon || '❓'}</div>` +
    `<div class="grow"><b>${esc(TYPES[r.type]?.label || 'Report')}</b><div class="small muted">${esc(r.id)} &middot; ${new Date(r.at).toLocaleString('en-GB')}</div></div>` +
    `<span class="pill" id="pill-${esc(r.id)}">...</span></div>`).join('');
  document.querySelectorAll('.report-item').forEach((el) => { el.onclick = () => { location.hash = `track/${el.dataset.id}`; }; });
  for (const r of items) {
    try {
      const s = await api(`/api/incidents/${r.id}/status`);
      const pill = $(`pill-${r.id}`);
      if (pill) { pill.textContent = s.state === 'closed' ? 'Resolved' : s.tone === 'wait' ? 'Waiting' : 'In progress'; pill.className = `pill ${s.state === 'closed' ? 'ok' : s.tone === 'wait' ? 'wait' : ''}`; }
    } catch { const pill = $(`pill-${r.id}`); if (pill) pill.textContent = 'Unknown'; }
  }
}

// ------------------------------------------------------------------ report flow
const draft = { type: null, chips: [], hurt: 0, pos: { ...DEFAULT_POS } };
let pickMap = null, pickPin = null;

function setStep(n) {
  [1, 2, 3].forEach((i) => { $(`step${i}`).classList.toggle('hidden', i !== n); $(`p${i}`).classList.toggle('on', i <= n); });
  if (n === 3) setTimeout(initPickMap, 50);
}
function startReport() {
  Object.assign(draft, { type: null, chips: [], hurt: 0 });
  $('extra').value = '';
  $('tiles').innerHTML = Object.entries(TYPES).map(([k, t]) => `<button class="tile" data-type="${k}"><span>${t.icon}</span>${esc(t.label)}</button>`).join('');
  document.querySelectorAll('.tile').forEach((b) => { b.onclick = () => chooseType(b.dataset.type); });
  setStep(1);
}
function chooseType(type) {
  draft.type = type;
  draft.hurt = TYPES[type].hurt;
  $('s2title').textContent = `${TYPES[type].icon} ${TYPES[type].label}: tell us more`;
  $('chips').innerHTML = TYPES[type].chips.map(([label], i) => `<button class="chip" data-i="${i}">${esc(label)}</button>`).join('') ||
    '<p class="muted small">Describe it in the box below.</p>';
  document.querySelectorAll('.chip').forEach((c) => {
    c.onclick = () => {
      const i = Number(c.dataset.i);
      draft.chips = draft.chips.includes(i) ? draft.chips.filter((x) => x !== i) : [...draft.chips, i];
      c.classList.toggle('on');
    };
  });
  renderHurt();
  setStep(2);
}
function renderHurt() { document.querySelectorAll('#hurt button').forEach((b) => b.classList.toggle('on', Number(b.dataset.n) === draft.hurt)); }
document.querySelectorAll('#hurt button').forEach((b) => { b.onclick = () => { draft.hurt = Number(b.dataset.n); renderHurt(); }; });
$('toStep3').onclick = () => {
  if (draft.type === 'other' && $('extra').value.trim().length < 5) { alert('Please describe what is happening.'); return; }
  setStep(3);
};

function initPickMap() {
  if (!HAS_MAP) { $('pickMap').innerHTML = '<p class="muted small" style="padding:14px">Map could not load. The report will use the demo location.</p>'; return; }
  if (!pickMap) {
    pickMap = L.map('pickMap').setView([draft.pos.lat, draft.pos.lon], 16);
    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', { maxZoom: 19, attribution: '&copy; OpenStreetMap contributors' }).addTo(pickMap);
    pickPin = L.marker([draft.pos.lat, draft.pos.lon], { draggable: true }).addTo(pickMap);
    pickPin.on('dragend', () => setPos(pickPin.getLatLng().lat, pickPin.getLatLng().lng));
    pickMap.on('click', (e) => setPos(e.latlng.lat, e.latlng.lng));
  }
  pickMap.invalidateSize();
  setPos(draft.pos.lat, draft.pos.lon);
}
function setPos(lat, lon) {
  draft.pos = { lat: Number(lat.toFixed(5)), lon: Number(lon.toFixed(5)) };
  if (pickPin) pickPin.setLatLng([draft.pos.lat, draft.pos.lon]);
  $('locText').textContent = `Pin set at ${draft.pos.lat.toFixed(4)}, ${draft.pos.lon.toFixed(4)}`;
}
$('myLoc').onclick = () => {
  if (!navigator.geolocation) { alert('Location is not available in this browser.'); return; }
  navigator.geolocation.getCurrentPosition((p) => { setPos(p.coords.latitude, p.coords.longitude); pickMap?.setView([draft.pos.lat, draft.pos.lon], 16); },
    () => alert('Could not get your location. Tap the map instead.'));
};

$('sendBtn').onclick = async () => {
  const t = TYPES[draft.type];
  const parts = [`${t.label} reported by a citizen.`, ...draft.chips.map((i) => t.chips[i][1])];
  if (draft.hurt > 0) parts.push(`${draft.hurt} ${draft.hurt === 1 ? 'person is' : 'people'} injured.`);
  if ($('extra').value.trim()) parts.push($('extra').value.trim());
  $('sendBtn').disabled = true; $('sendBtn').textContent = 'Sending...';
  try {
    const res = await api('/api/reports', { method: 'POST', body: JSON.stringify({
      text: parts.join(' '), lat: draft.pos.lat, lon: draft.pos.lon, category_hint: HINT(draft.type, draft.chips) }) });
    store.add({ id: res.incident_id, type: draft.type, at: new Date().toISOString() });
    location.hash = `track/${res.incident_id}`;
  } catch (e) { alert(`Could not send the report: ${e.message}`); }
  finally { $('sendBtn').disabled = false; $('sendBtn').textContent = 'Send report'; }
};

// ------------------------------------------------------------------ tracking
let trackMap = null, trackLayer = null, fitted = false;
function startTracking(id) {
  fitted = false;
  const tick = async () => {
    try { renderTrack(await api(`/api/incidents/${id}/status`)); }
    catch (e) { $('tHead').textContent = 'Report not found'; $('tSummary').textContent = e.message; clearInterval(pollTimer); }
  };
  tick();
  pollTimer = setInterval(tick, 1500);
}
function renderTrack(s) {
  $('statusCard').className = `card status ${s.tone === 'ok' ? 'ok' : s.tone === 'wait' ? 'wait' : ''}`;
  $('tRef').textContent = `Report ${s.incident_id} · ${s.category.replace(/_/g, ' ')} · severity ${s.severity}`;
  $('tHead').textContent = s.headline;
  $('tSummary').textContent = s.summary || '';
  const mark = { done: '✓', active: '•', waiting: '!', todo: '' };
  $('tSteps').innerHTML = s.steps.map((st, i) => `<li class="${st.status}"><span class="mark">${mark[st.status] || i + 1}</span>` +
    `<div><div class="t">${esc(st.title)}</div>${st.detail ? `<div class="d">${esc(st.detail)}</div>` : ''}</div></li>`).join('');

  const tipKey = s.category.includes('fire') || s.category === 'suspected_smoke' ? 'fire' : (TIPS[s.category] ? s.category : 'other');
  $('tTips').innerHTML = TIPS[tipKey].map((t) => `<li>${esc(t)}</li>`).join('');
  $('tWarning').innerHTML = s.warning ? `<div class="warnbox"><b>${s.warning.status === 'all_clear' ? 'All clear' : `Public warning (${s.warning.radius_m} m)`}</b><br>${esc(s.warning.text)}</div>` : '';

  $('tAgents').innerHTML = s.agents.map((a) => `<div class="agent s-${esc(a.status)}"><div class="ic">${AGENT_ICON[a.short]}</div><div>` +
    `<div class="n">${esc(a.name)} <small>&middot; ${esc(a.role)}</small>${a.decided_by && a.decided_by.includes('llm') ? '<span class="ai">AI</span>' : ''}</div>` +
    `<div class="s">${esc(a.summary || 'Not needed yet')}</div></div></div>`).join('');

  const used = Object.fromEntries(s.services.map((x) => [x.name.toLowerCase(), x]));
  $('tServices').innerHTML = SERVICES.map(([k, label]) => used[k]
    ? `<div class="svc"><b>${label}</b>${esc(used[k].note)}</div>`
    : `<div class="svc off"><b>${label}</b>Not needed</div>`).join('');

  renderTrackMap(s);
}
function renderTrackMap(s) {
  if (!HAS_MAP) { $('trackMap').innerHTML = '<p class="muted small" style="padding:14px">Map could not load.</p>'; return; }
  if (!trackMap) {
    trackMap = L.map('trackMap').setView([s.location.lat, s.location.lon], 15);
    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', { maxZoom: 19, attribution: '&copy; OpenStreetMap contributors' }).addTo(trackMap);
    trackLayer = L.layerGroup().addTo(trackMap);
  }
  trackMap.invalidateSize();
  trackLayer.clearLayers();
  const pts = [[s.location.lat, s.location.lon]];
  L.circleMarker(pts[0], { radius: 11, color: '#fff', weight: 3, fillColor: '#e5383b', fillOpacity: 1 }).bindTooltip('Your report').addTo(trackLayer);
  if (s.warning && s.warning.status !== 'all_clear') L.circle(pts[0], { radius: s.warning.radius_m, color: '#d68a00', weight: 1.5, fill: false, dashArray: '6 6' }).addTo(trackLayer);
  s.routes.forEach((r) => L.polyline(r.geometry.coordinates.map(([lon, lat]) => [lat, lon]), { color: '#2f6fed', weight: 4, opacity: 0.6 }).addTo(trackLayer));
  s.crews.forEach((c) => {
    pts.push([c.lat, c.lon]);
    L.marker([c.lat, c.lon], { icon: L.divIcon({ className: '', html: `<div style="font-size:26px;line-height:26px">${c.id.startsWith('AMB') ? '\u{1F691}' : '\u{1F692}'}</div>`, iconSize: [26, 26], iconAnchor: [13, 13] }) })
      .bindTooltip(c.id).addTo(trackLayer);
  });
  s.hydrants.forEach((h) => L.circleMarker([h.location.lat, h.location.lon], { radius: 5, color: '#2f6fed', fillOpacity: 1 }).bindTooltip(`Hydrant ${h.hydrant_id}`).addTo(trackLayer));
  if (!fitted && pts.length > 1) { trackMap.fitBounds(pts, { padding: [40, 40], maxZoom: 16 }); fitted = true; }
}

// ------------------------------------------------------------------ public emergency alerts (C5)
// C5 sends ONE message to everyone inside the warning radius. Every open copy of this app checks for
// alerts every few seconds, works out whether this person is inside the radius, and pops up the alert.
const ALERT_POLL_MS = 3000;
const alertState = {
  pos: (() => { try { return JSON.parse(localStorage.getItem('safecity_pos')) || null; } catch { return null; } })(),
  seen: (() => { try { return new Set(JSON.parse(localStorage.getItem('safecity_seen_alerts') || '[]')); } catch { return new Set(); } })(),
  queue: [], showing: null, audio: null, last: [],
};
const alertPos = () => alertState.pos || DEFAULT_POS;
const saveSeen = () => { try { localStorage.setItem('safecity_seen_alerts', JSON.stringify([...alertState.seen].slice(-100))); } catch { /* storage unavailable */ } };
const fmtDist = (m) => (m == null ? '' : m < 25 ? 'At your location' : m < 1000 ? `${m} m from you` : `${(m / 1000).toFixed(1)} km from you`);
const fmtTime = (t) => new Date(t).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' });

function beep() {
  try {
    alertState.audio = alertState.audio || new (window.AudioContext || window.webkitAudioContext)();
    const ctx = alertState.audio;
    [0, 0.45, 0.9].forEach((t) => {
      const o = ctx.createOscillator(), g = ctx.createGain();
      o.type = 'square'; o.frequency.value = 880;
      g.gain.setValueAtTime(0.12, ctx.currentTime + t); g.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + t + 0.35);
      o.connect(g).connect(ctx.destination); o.start(ctx.currentTime + t); o.stop(ctx.currentTime + t + 0.36);
    });
  } catch { /* sound not allowed until the user taps the page */ }
}
function systemNotify(a) {
  try {
    if (!('Notification' in window) || Notification.permission !== 'granted') return;
    const n = new Notification(a.status === 'all_clear' ? `All clear: ${a.title}` : `Emergency alert: ${a.title}`,
      { body: `${a.message_en}\n${a.message_ar}`, tag: a.warning_id, requireInteraction: a.status !== 'all_clear' });
    n.onclick = () => { window.focus(); n.close(); };
  } catch { /* notifications unavailable */ }
}
function showNextAlert() {
  if (alertState.showing || !alertState.queue.length) return;
  const a = alertState.showing = alertState.queue.shift();
  const clear = a.status === 'all_clear';
  $('alertBox').classList.toggle('clear', clear);
  $('amIcon').innerHTML = clear ? '&#9989;' : '&#128226;';
  $('amKind').textContent = clear ? 'All clear' : 'Emergency alert';
  $('amKindAr').textContent = clear ? 'انتهى الخطر' : 'تنبيه طوارئ';
  $('amTitle').textContent = clear ? `${a.title}: the danger is over` : a.title;
  $('amAr').textContent = clear ? 'انتهت حالة الطوارئ في منطقتكم. يمكنكم العودة لنشاطكم الطبيعي مع الانتباه لتعليمات الفرق.' : a.message_ar;
  $('amEn').textContent = clear ? 'The emergency near you is over. You can return to normal, but follow any instructions from the teams.' : a.message_en;
  $('amMeta').textContent = [fmtDist(a.distance_m), `Warning area ${a.radius_m} m`, `Sent ${fmtTime(clear ? (a.cleared_at || a.sent_at) : a.sent_at)}`,
    'Sent by the Public Alerts agent to everyone in the area (simulated)'].filter(Boolean).join(' · ');
  $('alertModal').classList.remove('hidden');
  if (!clear) beep();
  systemNotify(a);
}
$('amOk').onclick = () => { $('alertModal').classList.add('hidden'); alertState.showing = null; showNextAlert(); };

function renderAlerts(alerts) {
  alertState.last = alerts;
  const where = alertState.pos ? 'Showing alerts for your location.' : 'Showing alerts for the demo area. Use your location for alerts around you.';
  $('alertWhere').textContent = where;
  $('alertList').innerHTML = alerts.length ? alerts.map((a) => {
    const clear = a.status === 'all_clear';
    const badge = clear ? 'All clear' : a.inside ? 'You are in the area' : 'Nearby';
    return `<div class="alert-item ${clear ? 'clear' : a.inside ? 'inside' : ''}" data-id="${esc(a.warning_id)}">` +
      `<div class="top"><span>${CAT_ICON[a.category] || '\u{1F4E2}'} ${esc(a.title)}</span><span class="pill ${clear ? 'ok' : a.inside ? '' : 'wait'}">${badge}</span></div>` +
      `<div class="ar" dir="rtl" lang="ar">${esc(clear ? 'انتهى الخطر في هذه المنطقة.' : a.message_ar)}</div>` +
      `<div class="en">${esc(clear ? 'The danger in this area is over.' : a.message_en)}</div>` +
      `<div class="meta">${esc([fmtDist(a.distance_m), `area ${a.radius_m} m`, `sent ${fmtTime(a.sent_at)}`].filter(Boolean).join(' · '))}</div></div>`;
  }).join('') : '<p class="muted small">No emergency alerts right now.</p>';
  document.querySelectorAll('.alert-item').forEach((el) => {
    el.onclick = () => { const a = alertState.last.find((x) => x.warning_id === el.dataset.id); if (a) { alertState.queue.push(a); showNextAlert(); } };
  });

  const active = alerts.filter((a) => a.status === 'released' && a.inside);
  const strip = $('alertStrip');
  if (active.length) {
    strip.className = 'alert-strip';
    strip.textContent = `\u{1F4E2} Emergency alert in your area: ${active.length === 1 ? active[0].title : `${active.length} alerts`}. Tap to read.`;
    strip.onclick = () => { alertState.queue.push(...active); showNextAlert(); };
  } else strip.className = 'alert-strip hidden';
  $('notifyBtn').classList.toggle('hidden', !('Notification' in window) || Notification.permission !== 'default');
}

async function pollAlerts() {
  const p = alertPos();
  try {
    const data = await api(`/api/alerts?lat=${p.lat}&lon=${p.lon}`);
    for (const a of data.alerts) {
      const key = `${a.warning_id}:${a.status}`;
      if (alertState.seen.has(key)) continue;
      alertState.seen.add(key);
      // a new warning pops up only for people inside its area; the all-clear goes to whoever saw the warning
      if (a.status === 'released' ? a.inside : alertState.seen.has(`${a.warning_id}:released`)) alertState.queue.push(a);
    }
    saveSeen();
    renderAlerts(data.alerts);
    showNextAlert();
  } catch { /* server restarting; try again on the next tick */ }
}
$('alertLocBtn').onclick = () => {
  if (!navigator.geolocation) { alert('Location is not available in this browser.'); return; }
  navigator.geolocation.getCurrentPosition((g) => {
    alertState.pos = { lat: Number(g.coords.latitude.toFixed(5)), lon: Number(g.coords.longitude.toFixed(5)) };
    try { localStorage.setItem('safecity_pos', JSON.stringify(alertState.pos)); } catch { /* storage unavailable */ }
    pollAlerts();
  }, () => alert('Could not get your location. Alerts will use the demo area.'));
};
$('notifyBtn').onclick = async () => { try { await Notification.requestPermission(); } catch { /* ignore */ } beep(); renderAlerts(alertState.last); };
document.addEventListener('click', () => { if (!alertState.audio) { try { alertState.audio = new (window.AudioContext || window.webkitAudioContext)(); } catch { /* ignore */ } } }, { once: true });

pollAlerts();
setInterval(pollAlerts, ALERT_POLL_MS);

route();
