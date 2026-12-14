// Alerts (TradingView-style): create / edit dialog, the Alerts side panel (list + log), dashed
// lines on charts at price-alert levels, and trigger notifications (toast, sound, desktop).
// Alerts live on the server and are checked there against real market data: price and day-volume
// alerts on every live tick, indicator and bar-volume alerts at each bar close (Kite history, with
// the same indicator code the charts run). Nothing here decides whether an alert fires.
import { api } from '../core/api.js';
import { stream } from '../core/stream.js';
import { el, esc, toast, fmtNum, fmtVol } from '../core/util.js';
import { IND, titleOf } from '../ind/defs.js';

const OPS = [['cross', 'Crossing'], ['cross_up', 'Crossing up'], ['cross_down', 'Crossing down'], ['gt', 'Greater than'], ['lt', 'Less than']];
const FREQS = [['once', 'Only once'], ['once_per_bar', 'Once per bar'], ['once_per_min', 'Once per minute']];
const TFS = [['1', '1 minute'], ['3', '3 minutes'], ['5', '5 minutes'], ['10', '10 minutes'], ['15', '15 minutes'],
  ['30', '30 minutes'], ['60', '1 hour'], ['120', '2 hours'], ['240', '4 hours'], ['D', '1 day']];
const BELL = '<svg viewBox="0 0 20 20" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.3"><path d="M5.5 13.5V9a4.5 4.5 0 0 1 9 0v4.5l1.5 1.5h-12z"/><path d="M8.5 17a1.6 1.6 0 0 0 3 0"/></svg>';
export const ALERT_ICON = BELL;

let ctx = null;                       // { panes(), active(), indsOf(pane), openToken(token) }
const state = { items: [], caps: {}, log: [], ver: 0 };
const listeners = new Set();
const changed = () => { state.ver++; listeners.forEach((f) => f()); };

export async function refreshAlerts() {
  try {
    const r = await api.get('/api/alerts');
    state.items = r.items; state.caps = r.caps || {};
  } catch (e) { state.error = e.message; }
  changed();
}

// ── condition sources from the chart ────────────────────────────────────────
function sourcesFor(pane) {
  const out = [{ key: 'price', label: 'Price', spec: { type: 'price' } },
    { key: 'vbar', label: 'Volume (bar)', spec: { type: 'volume', scope: 'bar' } },
    { key: 'vday', label: 'Volume (day total)', spec: { type: 'volume', scope: 'day' } }];
  const im = pane && ctx.indsOf(pane);
  for (const I of im?.list || []) {
    const def = IND[I.id];
    if (!def || def.primitive) continue;
    const t = titleOf(def, I.inputs);
    const plots = def.plots.filter((p) => (!p.kind || ['line', 'hist', 'area', 'dots'].includes(p.kind))
      && !(p.id === 'ma' && I.inputs.maType === 'None'));                    // switched-off smoothing line
    for (const p of plots) {
      const label = plots.length > 1 ? `${t} · ${p.title}` : t;
      out.push({ key: `ind:${I.uid}:${p.id}`, label, overlay: !!def.overlay && def.group !== 'volume', ind: I.id, spec: { type: 'ind', ind: I.id, inputs: { ...I.inputs }, plot: p.id, label } });
    }
  }
  return out;
}
const specKey = (s, list) => {
  if (!s) return 'price';
  if (s.type === 'price') return 'price';
  if (s.type === 'volume') return s.scope === 'day' ? 'vday' : 'vbar';
  if (s.type === 'value') return 'value';
  const hit = list.find((x) => x.spec.type === 'ind' && x.spec.ind === s.ind && x.spec.plot === s.plot && JSON.stringify(x.spec.inputs) === JSON.stringify(s.inputs));
  return hit ? hit.key : 'saved';
};

// ── create / edit dialog ────────────────────────────────────────────────────
export function openAlertDialog({ pane = ctx?.active(), alert = null, price = null } = {}) {
  const inst = alert ? { token: alert.token, symbol: alert.symbol, exchange: alert.exchange } : pane?.inst;
  if (!inst) { toast('Open a chart first'); return; }
  document.querySelector('.al-dlg')?.remove();
  const usePane = pane && pane.inst?.token === inst.token ? pane : null;
  const src = sourcesFor(usePane);
  if (alert) {                                   // an alert's own indicator lines, even if the chart has no such indicator now
    for (const s of [alert.left, alert.right]) {
      if (s?.type === 'ind' && specKey(s, src) === 'saved') src.push({ key: `saved:${src.length}`, label: s.label || `${s.ind}.${s.plot}`, spec: s });
    }
  }
  const lastClose = usePane?.bars?.length ? usePane.bars[usePane.bars.length - 1][4] : null;
  const a = alert ? JSON.parse(JSON.stringify(alert)) : {
    token: inst.token, op: 'cross', freq: 'once', left: { type: 'price' },
    right: { type: 'value', value: price ?? lastClose ?? 0 },
    tf: (usePane && (usePane.tf.kind === 'm' || (usePane.tf.kind === 'D' && usePane.tf.n === 1))) ? usePane.tf.text : '5',
    notify: { sound: true, desktop: true },
  };
  if (alert && alert.name === alert.text) a.name = '';            // auto name: rebuilt from the new condition
  const back = el('div', 'modal-back al-dlg');
  back.innerHTML = `<div class="modal al-modal"><div class="modal-head"><span>${alert ? 'Edit' : 'Create'} alert on ${esc(inst.symbol)}</span><button class="x">✕</button></div>
    <div class="modal-body al-body"></div>
    <div class="modal-foot"><span class="al-err"></span><span class="wl-fill"></span><button class="btn cancel">Cancel</button><button class="btn primary">${alert ? 'Save' : 'Create'}</button></div></div>`;
  document.body.append(back);
  const body = back.querySelector('.al-body');
  const keyOf = (s) => (s?.type === 'ind' ? (src.find((x) => x.spec === s)?.key || specKey(s, src)) : specKey(s, src));
  const sel = (opts, cur) => { const s = el('select'); opts.forEach(([v, t]) => s.append(new Option(t, v, false, String(v) === String(cur)))); return s; };
  const row = (label, ...ctl) => { const r = el('div', 'ds-row'); r.innerHTML = `<span>${label}</span>`; const w = el('span', 'ds-ctl'); w.append(...ctl); r.append(w); body.append(r); return r; };

  const render = () => {
    body.innerHTML = '';
    const L = sel(src.map((x) => [x.key, x.label]), keyOf(a.left));
    L.onchange = () => { a.left = src.find((x) => x.key === L.value).spec; if (a.left.type === 'volume' && a.left.scope === 'day') a.right = { type: 'value', value: a.right.value ?? 0 }; render(); };
    row('Condition', L);
    const O = sel(OPS, a.op); O.onchange = () => { a.op = O.value; };
    row('', O);
    // the other side must be on the same scale: price with price-overlay lines (MAs, bands, VWAP),
    // an oscillator with its own other lines (RSI with its MA), volume only with numbers
    const L0 = src.find((x) => x.key === keyOf(a.left));
    const same = (x) => {
      if (x.key === L0?.key || a.left.type === 'volume' || x.spec.type === 'volume') return false;
      if (a.left.type === 'price') return x.spec.type === 'ind' && x.overlay;
      if (L0?.overlay) return x.spec.type === 'price' || (x.spec.type === 'ind' && x.overlay);
      return x.spec.type === 'ind' && x.ind === L0?.ind;
    };
    const rightOpts = [['value', 'Value'], ...src.filter(same).map((x) => [x.key, x.label])];
    const R = sel(rightOpts, keyOf(a.right));
    if (a.left.type === 'volume') R.disabled = true;
    R.onchange = () => { a.right = R.value === 'value' ? { type: 'value', value: lastClose ?? 0 } : src.find((x) => x.key === R.value).spec; render(); };
    const ctl = [R];
    if (a.right.type === 'value') {
      const v = el('input'); v.type = 'number'; v.step = 'any'; v.value = a.right.value; v.className = 'al-val';
      v.oninput = () => { a.right = { type: 'value', value: v.value === '' ? null : +v.value }; };
      v.addEventListener('keydown', (e) => e.stopPropagation());
      ctl.push(v);
    }
    row('', ...ctl);
    const realtime = (a.left.type === 'price' || (a.left.type === 'volume' && a.left.scope === 'day')) && a.right.type === 'value';
    const T = sel(TFS, a.tf); T.onchange = () => { a.tf = T.value; };
    const tfRow = row('Interval', T);
    if (realtime) tfRow.title = 'Live alerts are checked on every tick; the interval sets what "Once per bar" means';
    body.append(el('div', 'ds-hint', realtime
      ? 'Checked on every live tick from the Kite feed.'
      : 'Checked when each bar of this interval closes, on Kite data, with the same indicator code the chart uses.'));
    const F = sel(realtime ? FREQS : FREQS.filter(([v]) => v !== 'once_per_min'), a.freq); F.onchange = () => { a.freq = F.value; };
    row('Trigger', F);
    const exp = el('input'); exp.type = 'datetime-local'; exp.value = a.expires ? a.expires.slice(0, 16) : '';
    exp.onchange = () => { a.expires = exp.value || null; };
    const noExp = el('button', 'btn', 'No expiry'); noExp.onclick = () => { exp.value = ''; a.expires = null; };
    row('Expires (IST)', exp, noExp);
    const name = el('input'); name.placeholder = 'Optional — a name is made from the condition'; name.value = a.name || ''; name.className = 'al-name';
    name.oninput = () => { a.name = name.value; };
    name.addEventListener('keydown', (e) => e.stopPropagation());
    row('Alert name', name);
    const msg = el('textarea'); msg.rows = 2; msg.placeholder = 'Message shown when it triggers'; msg.value = a.message || '';
    msg.oninput = () => { a.message = msg.value; };
    msg.addEventListener('keydown', (e) => e.stopPropagation());
    const mr = el('div', 'ds-row al-msg'); mr.innerHTML = '<span>Message</span>'; mr.append(msg); body.append(mr);
    const ck = (k, label) => { const l = el('label', 'al-ck'); const i = el('input'); i.type = 'checkbox'; i.checked = a.notify?.[k] !== false; i.onchange = () => { a.notify = { ...(a.notify || {}), [k]: i.checked }; }; l.append(i, label); return l; };
    const wa = ck('whatsapp', ' WhatsApp');
    wa.querySelector('input').checked = !!a.notify?.whatsapp;
    const waHint = el('span', 'al-wa-hint muted');
    row('Notify', ck('sound', ' Sound'), ck('desktop', ' Desktop pop-up'), wa, waHint);
    api.get('/api/whatsapp').then((st) => {
      if (!st.configured) {
        waHint.textContent = 'not set up yet';
        waHint.title = `WhatsApp needs ${(st.missing || []).join(', ') || 'setup'} in deployment/.env on the VPS`;
      } else {
        const t = el('button', 'btn tiny', 'Send test');
        t.title = `Sends a test message to ${st.to}`;
        t.onclick = async () => { t.disabled = true; const r = await api.req('POST', '/api/whatsapp/test', {}).catch((e) => ({ ok: false, msg: e.message })); toast(r.msg, r.ok ? 'info' : 'err', 6000); t.disabled = false; };
        waHint.append(t);
        if (st.last_error) { waHint.title = `Last error: ${st.last_error}`; }
      }
    }).catch(() => {});
  };
  render();
  const close = () => { back.remove(); document.removeEventListener('keydown', key, true); };
  const key = (e) => { if (e.key === 'Escape') { e.stopPropagation(); close(); } };
  document.addEventListener('keydown', key, true);
  back.querySelector('.x').onclick = close;
  back.querySelector('.cancel').onclick = close;
  back.querySelector('.primary').onclick = async () => {
    const err = back.querySelector('.al-err');
    if (a.right.type === 'value' && !Number.isFinite(a.right.value)) { err.textContent = 'Enter a number to compare with'; return; }
    const id = alert?.id || Math.random().toString(16).slice(2, 14);
    if (a.expires && a.expires.length === 16) a.expires += ':00';
    try {
      await api.put(`/api/alerts/${id}`, { ...a, rearm: !!alert });
      if (a.notify?.desktop && 'Notification' in window && Notification.permission === 'default') Notification.requestPermission();
      close();
      toast(alert ? 'Alert saved' : `Alert created on ${inst.symbol}`);
      refreshAlerts();
    } catch (e) { err.textContent = e.message; }
  };
}

// ── side panel ──────────────────────────────────────────────────────────────
const PILL = { active: 'ok', waiting: 'warn', triggered: '', inactive: '', expired: 'bad' };
const STATE_LABEL = { active: 'Active', waiting: 'Waiting', triggered: 'Triggered', inactive: 'Stopped', expired: 'Expired' };

export class AlertsPanel {
  constructor(root) {
    this.root = root;
    this.view = 'list';
    root.innerHTML = `<div class="wl-head al-head"><span class="wl-title">Alerts</span><span class="pill al-count">0</span><span class="wl-fill"></span>
      <button class="sb-btn al-add" title="Create alert (Alt+A)">${BELL}<span>+</span></button></div>
      <div class="al-views"><button data-v="list" class="on">Alerts</button><button data-v="log">Log</button><span class="wl-fill"></span><button class="al-clear" title="Clear the log">Clear log</button></div>
      <div class="al-note"></div><div class="al-rows"></div>`;
    root.querySelector('.al-add').onclick = () => openAlertDialog();
    root.querySelectorAll('.al-views [data-v]').forEach((b) => { b.onclick = () => { this.view = b.dataset.v; this.render(); if (this.view === 'log') this.loadLog(); }; });
    root.querySelector('.al-clear').onclick = async () => {
      if (!confirm('Clear the alert log?')) return;
      await api.del('/api/alerts/log').catch(() => {});
      this.loadLog();
    };
    listeners.add(() => this.render());
    stream.onAlert(() => { if (this.view === 'log') this.loadLog(); });
  }
  activate() { refreshAlerts(); if (this.view === 'log') this.loadLog(); clearInterval(this._t); this._t = setInterval(() => refreshAlerts(), 10000); }
  deactivate() { clearInterval(this._t); }

  async loadLog() {
    try { state.log = (await api.get('/api/alerts/log')).items; } catch (e) { state.log = []; }
    this.render();
  }

  render() {
    const R = this.root;
    R.querySelectorAll('.al-views [data-v]').forEach((b) => b.classList.toggle('on', b.dataset.v === this.view));
    R.querySelector('.al-clear').style.display = this.view === 'log' && state.log.length ? '' : 'none';
    R.querySelector('.al-count').textContent = state.items.filter((a) => a.active).length;
    const notes = [];
    const c = state.caps;
    if (c.bus === false) notes.push('Live tick feed is not connected: price alerts wait until it is.');
    if (c.kite === false) notes.push(`No Kite session (${c.kite_error || 'token missing'}): bar-close alerts wait for it.`);
    if (c.node === false) notes.push('Node.js is missing on the server: indicator alerts are not possible.');
    if ('Notification' in window && Notification.permission === 'default') notes.push('<a href="#" class="al-perm">Enable desktop notifications</a>');
    const nb = R.querySelector('.al-note');
    nb.innerHTML = notes.map((n) => `<div>${n}</div>`).join('');
    nb.querySelector('.al-perm')?.addEventListener('click', (e) => { e.preventDefault(); Notification.requestPermission().then(() => this.render()); });
    const box = R.querySelector('.al-rows');
    box.innerHTML = '';
    if (this.view === 'list') {
      if (!state.items.length) { box.innerHTML = `<div class="lm-empty">No alerts yet. Use the ${BELL} button on the top bar or Alt+A.</div>`; return; }
      for (const a of state.items) {
        const st = a.status || {};
        const r = el('div', `al-row${a.active ? '' : ' off'}`);
        r.innerHTML = `<div class="al-l1"><span class="pill ${PILL[st.state] || ''}">${STATE_LABEL[st.state] || st.state}</span><b>${esc(a.symbol)}</b><span class="al-tf">${a.mode === 'realtime' ? 'live' : esc(/^\d+$/.test(a.tf) ? `${a.tf}m` : '1D')}</span><span class="wl-fill"></span>
          <button class="al-tog" title="${a.active ? 'Stop' : 'Restart'}">${a.active ? '❚❚' : '▶'}</button><button class="al-edit" title="Edit">✎</button><button class="al-del" title="Delete">✕</button></div>
          <div class="al-l2">${esc(a.name)}</div>
          <div class="al-l3">${esc(st.note || '')}${a.fired ? ` · triggered ${a.fired}×` : ''}${a.expires ? ` · expires ${esc(a.expires.replace('T', ' ').slice(0, 16))}` : ''}</div>`;
        r.onclick = () => ctx.openToken(a.token);
        r.querySelector('.al-tog').onclick = async (e) => { e.stopPropagation(); try { await api.req('POST', `/api/alerts/${a.id}/toggle`); } catch (er) { toast(er.message, 'err'); } refreshAlerts(); };
        r.querySelector('.al-edit').onclick = (e) => { e.stopPropagation(); openAlertDialog({ alert: a }); };
        r.querySelector('.al-del').onclick = async (e) => { e.stopPropagation(); if (!confirm(`Delete alert "${a.name}"?`)) return; await api.del(`/api/alerts/${a.id}`).catch(() => {}); refreshAlerts(); };
        box.append(r);
      }
    } else {
      if (!state.log.length) { box.innerHTML = '<div class="lm-empty">No alert has triggered yet.</div>'; return; }
      for (const x of state.log) {
        const r = el('div', 'al-row');
        r.innerHTML = `<div class="al-l1"><b>${esc(x.symbol)}</b><span class="al-tf">${esc(x.time)}</span></div>
          <div class="al-l2">${esc(x.text)} <span class="al-v">at ${esc(fmtValue(x))}</span></div>${x.message ? `<div class="al-l3">${esc(x.message)}</div>` : ''}`;
        r.onclick = () => ctx.openToken(x.token || state.items.find((a) => a.id === x.alert_id)?.token);
        box.append(r);
      }
    }
  }
}

function fmtValue(x) {
  if (x.value === null || x.value === undefined) return '—';
  return /Volume/.test(x.text) && !/Price/.test(x.text) ? fmtVol(x.value) : fmtNum(x.value, 2);
}

// ── chart lines at price-alert levels ───────────────────────────────────────
const lines = new WeakMap();           // pane -> { series, sig, items: [priceLine] }
function syncLines() {
  for (const p of ctx.panes()) {
    if (!p.series || !p.inst) continue;
    const mine = state.items.filter((a) => a.active && a.token === p.inst.token && a.left.type === 'price' && a.right.type === 'value');
    const sig = `${p.inst.token}|${mine.map((a) => `${a.id}:${a.right.value}`).join(',')}`;
    const cur = lines.get(p);
    if (cur && cur.series === p.series && cur.sig === sig) continue;
    if (cur && cur.series === p.series) cur.items.forEach((l) => { try { p.series.removePriceLine(l); } catch { /* gone */ } });
    const items = mine.map((a) => p.series.createPriceLine({ price: a.right.value, color: '#f7a600', lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: 'Alert' }));
    lines.set(p, { series: p.series, sig, items });
  }
}

// ── notifications ───────────────────────────────────────────────────────────
let audio = null;
function beep() {
  try {
    audio = audio || new (window.AudioContext || window.webkitAudioContext)();
    const o = audio.createOscillator(), g = audio.createGain();
    o.connect(g); g.connect(audio.destination);
    o.frequency.value = 880; g.gain.setValueAtTime(0.0001, audio.currentTime);
    g.gain.exponentialRampToValueAtTime(0.2, audio.currentTime + 0.02);
    g.gain.exponentialRampToValueAtTime(0.0001, audio.currentTime + 0.5);
    o.start(); o.stop(audio.currentTime + 0.55);
  } catch { /* no audio */ }
}

function onTrigger(m) {
  const text = `🔔 ${m.text}${m.message ? ` — ${m.message}` : ''} (${m.time})`;
  toast(text, 'alert', 12000);
  if (m.notify?.sound !== false) beep();
  if (m.notify?.desktop !== false && 'Notification' in window && Notification.permission === 'granted') {
    try { new Notification(`Alert: ${m.symbol}`, { body: `${m.text}${m.message ? `\n${m.message}` : ''}`, tag: `${m.alert_id}-${m.t}` }); } catch { /* blocked */ }
  }
  refreshAlerts();
}

export function initAlerts(c) {
  ctx = c;
  stream.onAlert(onTrigger);
  listeners.add(syncLines);
  setInterval(syncLines, 1000);          // charts change series on type / symbol switches
  setInterval(refreshAlerts, 30000);     // alerts changed in another tab / by a trigger
  refreshAlerts();
}
