// Charts Terminal — app shell: toolbars, active chart, drawings, sidebar (watchlist, object tree,
// symbol info), keyboard shortcuts, last-state restore.
import { api } from './core/api.js';
import { stream } from './core/stream.js';
import { settings } from './core/settings.js';
import { TF_GROUPS, parseTf, tfLabel, tfLong } from './core/tf.js';
import { el, esc, popMenu, toast, downloadCanvas, debounce, dismissable } from './core/util.js';
import { ChartPane } from './chart/pane.js';
import { CHART_TYPES } from './chart/types.js';
import { DrawingLayer, drawState } from './draw/engine.js';
import { SHORTCUTS } from './draw/tools.js';
import { openSearch } from './ui/search.js';
import { ICONS } from './ui/icons.js';
import { DRAW_ICONS } from './ui/drawicons.js';
import { InfoPanel } from './ui/infopanel.js';
import { DrawBar } from './ui/drawbar.js';
import { StyleBar, openSettings, editText } from './ui/drawprops.js';
import { ObjectTree } from './ui/objecttree.js';
import { Watchlist } from './ui/watchlist.js';
import { IndicatorManager } from './ind/manager.js';
import { openIndicators, openIndSettings } from './ind/dialogs.js';
import { IND, titleOf } from './ind/defs.js';
import { LAYOUT, LAYOUTS, layoutIcon, buildLayout } from './ui/layout.js';
import { isBrickType } from './chart/types.js';
import { FnoPanel } from './ui/fno.js';
import { openChain } from './ui/chain.js';
import { initBasket, onBasket, basketCount, openBasket, openPositions, addLeg } from './ui/basket.js';
import { openChartSettings } from './ui/chartsettings.js';
import { AlertsPanel, openAlertDialog, initAlerts, ALERT_ICON } from './ui/alerts.js';

const DEFAULT_SYMBOL = { token: 256265, symbol: 'NIFTY 50', exchange: 'NSE', kind: 'INDEX', name: 'NIFTY 50', root: 'NIFTY', tick: 0.05, lot: 1 };
const LAYOUT_KEY = 'default';

export const app = {
  panes: [], layers: new Map(), inds: new Map(), active: null, indDefaults: {},
  prefs: { favTfs: ['1', '5', '15', '60', 'D'], sideTab: 'watchlist' },
  side: {},
  layout: { id: '1', ratios: {}, sync: { symbol: false, tf: true, crosshair: true, time: false }, max: null },
  hover: null, syncing: false,
};
window.app = app;
const layer = () => app.layers.get(app.active);
const inds = () => app.inds.get(app.active);

const chartState = (p) => ({ ...p.state(), indicators: app.inds.get(p)?.state() || [] });
const layoutState = () => ({ id: app.layout.id, ratios: app.layout.ratios, sync: { ...app.layout.sync },
  active: Math.max(0, app.panes.indexOf(app.active)), charts: app.panes.map(chartState) });
const saveLast = debounce(() => {
  const p = app.active;
  if (!p?.inst || app.restoring) return;
  api.save('prefs', 'last', { ...app.prefs, workspace: app.workspace, chart: chartState(p), layout: layoutState() }).catch(() => {});
  if (app.workspace) api.save('workspace', app.workspace, captureWorkspace()).catch(() => {});   // workspaces save themselves
}, 800);

// ── workspaces: the whole environment under a name ─────────────────────────
// Saved: layout (charts, symbols, intervals, types, indicators + settings, divider sizes, sync),
// chart appearance, toolbar intervals, sidebar tab / sizes, open watchlist, F&O list view,
// cursor. Watchlists, F&O favourites, drawings and alerts are shared by every workspace (kept
// per user / per symbol), so switching never loses them.
function captureWorkspace() {
  const { favTfs, sideTab, wlHeight, sideWidth, cursor } = app.prefs;
  return { type: 'workspace', version: 1, layout: layoutState(), settings: { ...settings.get() },
    prefs: { favTfs, sideTab, wlHeight, sideWidth, cursor }, watchlist: app.side.watch?.cur?.id || null,
    fno: app.side.fno ? { ...app.side.fno.prefs } : null };
}

async function applyWorkspace(name, ws) {
  if (ws.settings) settings.replace(ws.settings);
  Object.assign(app.prefs, ws.prefs || {});
  app.workspace = name;
  app.side.applyWidth(); app.side.applyHeight();
  if (ws.prefs?.cursor) { setCursor(ws.prefs.cursor); app.side.drawbar.cursor = ws.prefs.cursor; app.side.drawbar.render(); }
  if (ws.fno && app.side.fno) { Object.assign(app.side.fno.prefs, ws.fno); app.side.fno.savePrefs(); app.side.fno.renderRows(); }
  if (ws.watchlist && app.side.watch.lists.some((l) => l.id === ws.watchlist)) await app.side.watch.open(ws.watchlist);
  if (ws.prefs?.sideTab) app.side.showTab(ws.prefs.sideTab);
  const L = ws.layout;
  if (L?.id && LAYOUT[L.id] && L.charts?.length) {
    Object.assign(app.layout.sync, L.sync || {});
    await setLayout(L.id, { charts: L.charts, ratios: L.ratios, active: L.active || 0 });
  }
  renderTfButtons(); renderWorkspaceButton();
  saveLast();
}

async function switchWorkspace(name) {
  if (name === app.workspace) return;
  let ws;
  try { ws = await api.load('workspace', name); } catch (e) { toast(`Could not open "${name}": ${e.message}`, 'err'); return; }
  if (app.workspace) await api.save('workspace', app.workspace, captureWorkspace()).catch(() => {});
  await applyWorkspace(name, ws);
  toast(`Workspace "${name}"`);
}

async function saveWorkspace(name = app.workspace, { switchTo = true } = {}) {
  if (!name) return;
  try {
    await api.save('workspace', name, captureWorkspace());
    if (switchTo) { app.workspace = name; renderWorkspaceButton(); saveLast(); }
    toast(`Workspace "${name}" saved`);
  } catch (e) { toast(`Could not save: ${e.message}`, 'err'); }
}

function renderWorkspaceButton() {
  const b = document.getElementById('tb-ws');
  b.querySelector('span').textContent = app.workspace || 'Workspace';
  b.title = `Workspace "${app.workspace || '—'}" — saves itself as you work. Switch, save as, rename, delete (Ctrl+S saves now)`;
}

async function workspaceMenu(anchor) {
  let items = [];
  try { items = (await api.list('workspace', 1)).items.filter((x) => x.body?.type === 'workspace'); } catch { /* none */ }
  const ask = (q, def = '') => { const n = prompt(q, def); return n && n.trim() ? n.trim() : null; };
  const exists = (n) => items.some((x) => x.key === n);
  const menu = [{ header: 'Workspaces' }];
  for (const it of items.sort((a, b) => a.key.localeCompare(b.key))) {
    const x = el('button', 'lm-del', '✕');
    x.title = it.key === app.workspace ? 'This is the open workspace — switch to another one to delete it' : 'Delete this workspace';
    x.disabled = it.key === app.workspace;
    x.onclick = async (e) => {
      e.stopPropagation();
      if (!confirm(`Delete the workspace "${it.key}"? This cannot be undone.`)) return;
      await api.remove('workspace', it.key).catch(() => {});
      document.querySelectorAll('.pop-menu').forEach((m) => m._close?.());
      toast(`Deleted "${it.key}"`);
    };
    const L = it.body.layout;
    menu.push({ label: it.key, value: `open:${it.key}`, active: it.key === app.workspace, extra: x,
      hint: `${L?.charts?.length || 1} chart${(L?.charts?.length || 1) > 1 ? 's' : ''} · ${(L?.charts || []).map((c) => c.symbol).filter(Boolean).slice(0, 2).join(', ')}` });
  }
  menu.push({ sep: true }, { label: 'Save now', value: 'save', hint: 'Ctrl+S' }, { label: 'Save as new workspace…', value: 'saveas' },
    { label: 'Rename…', value: 'rename' }, { label: 'New workspace (one NIFTY 50 chart)…', value: 'new' });
  popMenu(anchor, menu, async (v) => {
    if (v.startsWith('open:')) return switchWorkspace(v.slice(5));
    if (v === 'save') return saveWorkspace();
    if (v === 'saveas') {
      const n = ask('Name of the new workspace (e.g. Intraday, Options analysis, Swing)');
      if (!n) return;
      if (exists(n) && !confirm(`"${n}" exists. Replace it with the current screen?`)) return;
      return saveWorkspace(n);
    }
    if (v === 'rename') {
      const n = ask('New name', app.workspace);
      if (!n || n === app.workspace) return;
      if (exists(n)) { toast(`"${n}" already exists`, 'err'); return; }
      const old = app.workspace;
      await saveWorkspace(n);
      await api.remove('workspace', old).catch(() => {});
      return;
    }
    if (v === 'new') {
      const n = ask('Name of the new workspace');
      if (!n) return;
      if (exists(n)) { toast(`"${n}" already exists`, 'err'); return; }
      if (app.workspace) await api.save('workspace', app.workspace, captureWorkspace()).catch(() => {});
      const ws = { ...captureWorkspace(), layout: { id: '1', ratios: {}, sync: { ...app.layout.sync }, active: 0, charts: [{ token: DEFAULT_SYMBOL.token, tf: '5', defaultVolume: true }] } };
      await api.save('workspace', n, ws);
      await applyWorkspace(n, ws);
    }
  }, 'ws-menu');
}

// ── top toolbar ────────────────────────────────────────────────────────────
function renderTfButtons() {
  const box = document.getElementById('tb-tfs');
  box.innerHTML = '';
  const cur = app.active?.tf.text;
  const favs = [...app.prefs.favTfs];
  if (cur && !favs.includes(cur)) favs.push(cur);
  for (const t of favs) {
    const b = el('button', `tb-btn tb-tf${t === cur ? ' on' : ''}`, tfLabel(t));
    b.title = tfLong(t);
    b.onclick = () => app.active.setTf(t);
    box.append(b);
  }
}

function order(t) { const tf = parseTf(t); return { s: 0, m: 1, D: 2, W: 3, M: 4 }[tf.kind] * 1e6 + tf.n; }

function tfMenu(anchor) {
  const cur = app.active?.tf.text;
  const items = [];
  for (const g of TF_GROUPS) {
    items.push({ header: g.label });
    for (const t of g.items) {
      const star = el('span', `pm-star${app.prefs.favTfs.includes(t) ? ' on' : ''}`, '★');
      star.title = 'Add to / remove from the toolbar';
      star.onclick = (e) => {
        e.stopPropagation();
        const f = app.prefs.favTfs;
        app.prefs.favTfs = f.includes(t) ? f.filter((x) => x !== t) : [...f, t].sort((a, b) => order(a) - order(b));
        star.classList.toggle('on');
        renderTfButtons();
        saveLast();
      };
      items.push({ label: tfLong(t), value: t, active: t === cur, extra: star, hint: t.endsWith('S') ? 'live only' : '' });
    }
  }
  items.push({ sep: true }, { label: 'Custom… (e.g. 7, 20S, 6H, 2D)', value: '__custom' });
  popMenu(anchor, items, (v) => (v === '__custom' ? askTf('') : app.active.setTf(v)), 'tf-menu');
}

function askTf(initial) {
  document.querySelector('.tf-ask')?.remove();
  const box = el('div', 'tf-ask');
  box.innerHTML = '<div class="tfa-title">Change interval</div><input spellcheck="false"><div class="tfa-hint">1–1439 minutes · S seconds · H hours · D · W · M</div>';
  document.body.append(box);
  const input = box.querySelector('input');
  input.value = initial;
  const done = (ok) => {
    const v = input.value.trim();
    box.remove();
    if (!ok || !v) return;
    try { app.active.setTf(parseTf(v).text); } catch (e) { toast(e.message, 'err'); }
  };
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter') done(true); else if (e.key === 'Escape') done(false); e.stopPropagation(); });
  input.addEventListener('blur', () => done(false));
  setTimeout(() => { input.focus(); input.setSelectionRange(input.value.length, input.value.length); });
}

function renderTypeButton() {
  const t = CHART_TYPES.find((x) => x.id === app.active?.type) || CHART_TYPES[0];
  const b = document.getElementById('tb-type');
  b.innerHTML = ICONS[t.icon];
  b.title = `Chart type: ${t.label}`;
}

function typeMenu(anchor) {
  popMenu(anchor, CHART_TYPES.map((t) => ({ label: t.label, value: t.id, active: t.id === app.active.type })), (v) => {
    app.active.setType(v); renderTypeButton(); saveLast();
  }, 'type-menu');
  document.querySelectorAll('.type-menu .pm-item').forEach((r, i) => r.insertAdjacentHTML('afterbegin', ICONS[CHART_TYPES[i].icon]));
}

function renderSymbol() {
  const i = app.active?.inst;
  document.getElementById('tb-symbol-text').textContent = i ? i.symbol : '—';
  document.title = i ? `${i.symbol} · ${tfLabel(app.active.tf.text)} — Charts Terminal` : 'Charts Terminal';
}

function renderUndo() {
  const s = layer()?.store;
  document.getElementById('tb-undo').disabled = !s?.undo.length;
  document.getElementById('tb-redo').disabled = !s?.redo.length;
}

function renderStatus(s) {
  const box = document.getElementById('tb-status');
  const live = s.live;
  const fresh = live && live.last_tick_age_s !== null && live.last_tick_age_s < 30;
  const pill = (cls, text, title) => `<span class="pill ${cls}" title="${esc(title)}">${text}</span>`;
  box.innerHTML =
    pill(!s.connected ? 'bad' : 'ok', s.connected ? 'Server' : 'Server ✕', s.connected ? 'Connected to the charts service' : 'Reconnecting to the charts service…') +
    pill(!live?.bus ? 'bad' : fresh ? 'ok' : 'warn', live?.bus ? (fresh ? 'Live' : 'Live (quiet)') : 'Live ✕',
      live?.bus ? `Kite tick bus connected · ${live.tokens_watched} symbols watched · daily budget ${live.budget_used}/${live.budget}` +
        (fresh ? '' : ' · no ticks in the last 30 s (market closed?)') : 'Kite tick bus not reachable — live updates off (it runs on the VPS on trading days)') +
    pill(s.kite ? 'ok' : 'warn', s.kite ? 'History: Kite' : 'History: offline', s.kite ? 'Kite historical API available' : `Kite history unavailable: ${s.kiteError || ''} — using the local archive where it exists`);
}

function search(initial = '') { openSearch({ initial, onPick: (r) => app.active.setSymbol(r) }); }

function goToDialog(pane) {
  document.querySelector('.goto-dlg')?.remove();
  const back = el('div', 'modal-back goto-dlg');
  const last = pane.bars.length ? new Date(pane.bars[pane.bars.length - 1][0] * 1000).toISOString().slice(0, 10) : '';
  back.innerHTML = `<div class="modal small"><div class="modal-head"><span>Go to</span><button class="x">✕</button></div>
    <div class="modal-body"><label>Date <input type="date" value="${last}"></label>
    <label>Time (IST) <input type="time" value="09:15"></label></div>
    <div class="modal-foot"><button class="btn cancel">Cancel</button><button class="btn primary">Go to</button></div></div>`;
  document.body.append(back);
  const close = () => back.remove();
  back.querySelector('.x').onclick = close;
  back.querySelector('.cancel').onclick = close;
  back.querySelector('.primary').onclick = async () => {
    const d = back.querySelector('input[type=date]').value;
    const tm = back.querySelector('input[type=time]').value || '09:15';
    close();
    if (d) await pane.goTo(Date.parse(`${d}T${tm}:00Z`) / 1000);
  };
}

// ── panes + drawing layers ─────────────────────────────────────────────────
const THEME_ICONS = {
  light: '<svg viewBox="0 0 20 20" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.3"><circle cx="10" cy="10" r="3.5"/><path d="M10 2v2M10 16v2M2 10h2M16 10h2M4.3 4.3l1.4 1.4M14.3 14.3l1.4 1.4M4.3 15.7l1.4-1.4M14.3 5.7l1.4-1.4"/></svg>',
  dark: '<svg viewBox="0 0 20 20" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.3"><path d="M15.5 12.5A6.5 6.5 0 0 1 7.5 4.5a6.5 6.5 0 1 0 8 8Z"/></svg>',
};
let paneSeq = 0;
const MAX_ICON = '<svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.3"><path d="M2.5 6V2.5H6M10 2.5h3.5V6M13.5 10v3.5H10M6 13.5H2.5V10"/></svg>';
const RESTORE_ICON = '<svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.3"><path d="M6 2.5V6H2.5M13.5 6H10V2.5M10 13.5V10h3.5M2.5 10H6v3.5"/></svg>';

function addPane(host) {
  const p = new ChartPane(host, { settings, id: `c${paneSeq++}` });
  app.panes.push(p);
  if (app.prefs.cursor) p.setCursorMode(app.prefs.cursor);
  const mx = el('button', 'pane-max');
  mx.innerHTML = MAX_ICON; mx.title = 'Maximize this chart (Alt+Enter)';
  mx.onmousedown = (e) => e.stopPropagation();
  mx.onclick = (e) => { e.stopPropagation(); toggleMax(p); };
  p.root.append(mx);
  p.maxBtn = mx;
  p.root.addEventListener('pointerenter', () => { app.hover = p; });
  p.root.addEventListener('pointerleave', () => { if (app.hover === p) { app.hover = null; clearCross(p); } });
  p.events.on('crosshair', (e) => syncCrosshair(p, e));
  p.events.on('range', () => syncRange(p));
  const L = new DrawingLayer(p, LAYOUT_KEY);
  app.layers.set(p, L);
  p.events.on('activate', () => setActive(p));
  p.events.on('symbol', () => {
    if (p === app.active) { renderSymbol(); app.side.info.show(p.inst); highlightLists(p.inst.token); renderChainButton(); }
    if (app.layout.sync.symbol) propagate(p, (q) => q.setSymbol(p.inst, { keepRange: true }));
    saveLast();
  });
  p.events.on('tf', () => {
    if (p === app.active) { renderTfButtons(); renderSymbol(); }
    if (app.layout.sync.tf) propagate(p, (q) => q.setTf(p.tf.text));
    saveLast();
  });
  p.events.on('type', () => { if (p === app.active) renderTypeButton(); saveLast(); });
  p.events.on('goto-request', () => goToDialog(p));
  L.events.on('select', (d) => { if (p === app.active) app.side.style.show(d); });
  L.events.on('change', () => { if (p === app.active) { renderUndo(); if (app.prefs.sideTab === 'tree') app.side.tree.render(); } });
  L.events.on('settings', (d) => openSettings(L, d));
  L.events.on('edit-text', (d) => editText(L, d));
  const IM = new IndicatorManager(p, { defaults: () => app.indDefaults });
  app.inds.set(p, IM);
  IM.events.on('change', () => { saveLast(); if (p === app.active) app.side.drawbar?.refresh(); });
  IM.events.on('settings', (I) => openIndSettings(IM, I, { onSaveDefault: saveIndDefault }));
  IM.events.on('save-default', saveIndDefault);
  return p;
}

async function saveIndDefault(I) {
  app.indDefaults[I.id] = { inputs: { ...I.inputs }, styles: JSON.parse(JSON.stringify(I.styles)) };
  try { await api.save('prefs', 'inddefaults', app.indDefaults); toast(`New ${IND[I.id].short} indicators will use ${titleOf(IND[I.id], I.inputs)} and these colours`); }
  catch (e) { toast(`Could not save: ${e.message}`, 'err'); }
}

function setActive(p) {
  if (app.active === p) return;
  const prev = app.active;
  if (prev) app.layers.get(prev)?.select(null);
  app.active = p;
  app.panes.forEach((x) => x.root.classList.toggle('active', x === p));
  renderSymbol(); renderTfButtons(); renderTypeButton(); renderUndo(); app.side.drawbar?.refresh();
  if (p.inst) { app.side.info.show(p.inst); highlightLists(p.inst.token); }
  renderChainButton();
  app.side.style.show(layer()?.current());
  if (app.prefs.sideTab === 'tree') app.side.tree.render();
  saveLast();
}

function removePane(p) {
  app.layers.get(p)?.dispose(); app.inds.get(p)?.dispose();
  app.layers.delete(p); app.inds.delete(p);
  if (app.hover === p) app.hover = null;
  p.destroy();
}

// ── multi-chart: layouts, sync, maximize ───────────────────────────────────
function propagate(src, fn) {
  if (app.syncing || app.restoring || app.panes.length < 2) return;
  app.syncing = true;
  try { app.panes.forEach((q) => { if (q !== src) fn(q); }); } finally { app.syncing = false; }
}

const TF_SECS = { s: 1, m: 60, D: 86400, W: 7 * 86400, M: 31 * 86400 };
/** The bar of chart q that contains time t (bars hold their start time), or null. */
function timeIn(q, t) {
  const b = q.bars;
  if (!b.length || t < b[0][0]) return null;
  let lo = 0, hi = b.length - 1;
  while (lo < hi) { const m = (lo + hi + 1) >> 1; if (b[m][0] <= t) lo = m; else hi = m - 1; }
  if (lo === b.length - 1 && t >= b[lo][0] + TF_SECS[q.tf.kind] * q.tf.n) return null;
  return b[lo][0];
}

function clearCross(src) {
  if (!app.layout.sync.crosshair) return;
  app.panes.forEach((q) => { if (q !== src) q.chart.clearCrosshairPosition(); });
}

function syncCrosshair(src, e) {
  if (!app.layout.sync.crosshair || app.panes.length < 2 || src !== app.hover) return;
  for (const q of app.panes) {
    if (q === src) continue;
    const t = e && e.point && e.time !== undefined && !isBrickType(q.type) && !isBrickType(src.type) ? timeIn(q, e.time) : null;
    if (t === null || !q.series) { q.chart.clearCrosshairPosition(); continue; }
    // same symbol: the same price line; otherwise that chart's close at that time
    const same = q.inst?.token === src.inst?.token && !e.paneIndex;
    const price = same ? src.series.coordinateToPrice(e.point.y) : q.barAt(t)?.[4];
    if (price === null || price === undefined) { q.chart.clearCrosshairPosition(); continue; }
    q.chart.setCrosshairPosition(price, t, q.series);
  }
}

function syncRange(src) {
  if (!app.layout.sync.time || src !== app.hover) return;
  const r = src.chart.timeScale().getVisibleRange();
  if (!r) return;
  propagate(src, (q) => {
    if (!q.bars.length) return;
    try { q.chart.timeScale().setVisibleRange(r); } catch { /* range outside its data */ }
    if (r.from < q.bars[0][0] && !q.loading && !q.complete) q.ensureFrom(r.from).then(() => { try { q.chart.timeScale().setVisibleRange(r); } catch { /* */ } });
  });
}

function setSync(key, on) {
  app.layout.sync[key] = on;
  if (on && key === 'symbol' && app.active?.inst) propagate(app.active, (q) => q.setSymbol(app.active.inst, { keepRange: true }));
  if (on && key === 'tf' && app.active) propagate(app.active, (q) => q.setTf(app.active.tf.text));
  if (!on && key === 'crosshair') clearCross(null);
  saveLast();
}

function toggleMax(p = app.active) {
  const host = document.getElementById('charts');
  host.querySelectorAll('.max-path').forEach((n) => n.classList.remove('max-path'));
  if (app.layout.max === p || app.panes.length < 2 || !p) {
    app.layout.max = null; host.classList.remove('lay-max');
  } else {
    app.layout.max = p; host.classList.add('lay-max');
    for (let n = p.root.parentElement; n && n !== host; n = n.parentElement) n.classList.add('max-path');
    setActive(p);
  }
  app.panes.forEach((q) => {
    const on = app.layout.max === q;
    q.maxBtn.innerHTML = on ? RESTORE_ICON : MAX_ICON;
    q.maxBtn.title = on ? 'Restore the layout (Alt+Enter)' : 'Maximize this chart (Alt+Enter)';
  });
}

/** Opens a chart from saved state c: {token|inst, tf, type, scaleMode, indicators}. */
async function restoreChart(p, c = {}) {
  let inst = c.inst || null;
  if (!inst && c.token) { try { inst = await api.instrument(c.token); } catch { /* expired contract */ } }
  if (c.type) p.setType(c.type);
  if (c.scaleMode && c.scaleMode !== 'normal') p.setScaleMode(c.scaleMode);
  p.tf = parseTf(c.tf || '5');
  p.chart.applyOptions({ timeScale: { secondsVisible: p.tf.kind === 's' } });
  if (c.indicators?.length) app.inds.get(p).load(c.indicators);
  else if (c.defaultVolume) app.inds.get(p).add('vol');
  await p.setSymbol(inst || DEFAULT_SYMBOL);
}

/** Switch to layout `id`. Without `charts` the current charts are kept (the active one always) and
 *  new ones copy the active chart's symbol and interval; with `charts` every chart is rebuilt. */
async function setLayout(id, { charts = null, ratios = null, active = 0 } = {}) {
  const L = LAYOUT[id];
  if (!L) return;
  if (app.layout.max) toggleMax(app.layout.max);
  const host = document.getElementById('charts');
  if (id !== app.layout.id || charts) app.layout.ratios = {};
  if (ratios) app.layout.ratios = JSON.parse(JSON.stringify(ratios));
  app.layout.id = id;
  let keep = charts ? [] : app.panes.slice();
  if (charts) app.panes.forEach(removePane);
  else {
    const ai = keep.indexOf(app.active);
    if (ai >= L.n) { keep.splice(ai, 1); keep.splice(L.n - 1, 0, app.active); }
    keep.splice(L.n).forEach(removePane);
  }
  app.panes = keep;
  const cells = buildLayout(host, id, app.layout.ratios, () => saveLast());
  host.className = `layout-${id}`;
  app.panes.forEach((p, i) => cells[i].append(p.root));
  const tmpl = app.active && app.panes.includes(app.active) ? app.active : null;
  const jobs = [];
  app.restoring = true;
  for (let i = app.panes.length; i < L.n; i++) {
    const p = addPane(cells[i]);
    const c = charts ? charts[i] || {} : tmpl ? { inst: tmpl.inst, tf: tmpl.tf.text, type: tmpl.type, defaultVolume: true } : {};
    jobs.push(restoreChart(p, c));
  }
  if (!app.panes.includes(app.active)) app.active = null;
  setActive(charts ? app.panes[Math.min(active, app.panes.length - 1)] : app.active || app.panes[0]);
  renderLayoutButton();
  try { await Promise.all(jobs); } finally { app.restoring = false; }
  saveLast();
}

function renderLayoutButton() {
  const b = document.getElementById('tb-layout');
  b.innerHTML = layoutIcon(app.layout.id, 22);
  b.title = `Chart layout: ${LAYOUT[app.layout.id].label} — layouts, sync, saved layouts`;
}

/** Spot + nearest future + ATM call + ATM put of the active chart's underlying, in a 2 × 2 grid. */
function highlightLists(token) { app.side.watch.highlight(token); app.side.fno?.highlight(token); }

// ── F&O: option chain, new chart panels ────────────────────────────────────
const instInfo = new Map();          // token -> /api/instrument answer (underlying, has_derivatives)
async function infoOf(inst) {
  if (!instInfo.has(inst.token)) instInfo.set(inst.token, api.instrument(inst.token).catch(() => null));
  return instInfo.get(inst.token);
}

async function renderChainButton() {
  const b = document.getElementById('tb-chain');
  const inst = app.active?.inst;
  const info = inst ? await infoOf(inst) : null;
  if (inst !== app.active?.inst) return;
  const ok = !!(info?.has_derivatives && info.underlying);
  b.disabled = !ok;
  b.title = ok ? `Option chain for ${info.underlying.root} (futures and options of ${info.underlying.symbol})` : `${inst?.symbol || 'This symbol'} has no options`;
}

/** Option chain for `root`; the active chart's last price is the ATM fallback when it shows that underlying. */
async function openChainFor(root, expiry = null) {
  let refPrice = null, refLabel = '';
  const p = app.active;
  if (p?.inst && p.bars.length) {
    const info = await infoOf(p.inst);
    if (info?.underlying?.root === root) { refPrice = p.bars.at(-1)[4]; refLabel = `${p.inst.symbol} chart's last`; }
  }
  openChain({ root, expiry, refPrice, refLabel, onPick: (c) => app.active.setSymbol(c), onNewPanel: openInNewPanel, onBasket: addLeg });
}

const GROW = { 2: '2h', 3: '3l', 4: '4', 5: '6', 6: '6', 7: '8', 8: '8' };
/** Show `inst` in another chart: grow the layout by one chart (up to 8), else reuse the last inactive chart. */
async function openInNewPanel(inst) {
  const n = app.panes.length;
  let target;
  if (n < 8) {
    const before = new Set(app.panes);
    await setLayout(GROW[n + 1]);
    target = app.panes.find((p) => !before.has(p));
  } else {
    target = [...app.panes].reverse().find((p) => p !== app.active);
    toast('All 8 chart panels are in use — replaced the last one');
  }
  if (!target) return;
  await target.setSymbol(inst);
  setActive(target);
}

async function quickOptionSet() {
  const cur = app.active?.inst;
  if (!cur) return;
  try {
    const info = await api.instrument(cur.token);
    const spot = info.underlying;
    if (!spot || !info.has_derivatives) { toast(`${cur.symbol} has no futures or options`, 'err'); return; }
    const d = await api.derivatives(spot.root);
    const today = new Date(Date.now() + 19800e3).toISOString().slice(0, 10);
    const exp = d.expiries.map((e) => e.expiry).find((e) => e >= today);
    const fut = d.futures.find((f) => (f.expiry || '') >= today);
    if (!exp) { toast(`No live option expiry for ${spot.root}`, 'err'); return; }
    if (app.layout.sync.symbol) { app.layout.sync.symbol = false; toast('Symbol sync turned off so each chart keeps its own contract'); }
    await setLayout('4');
    const [a, b, c, e] = app.panes;
    await a.setSymbol(spot);
    const px = a.bars.at(-1)?.[4];
    if (!px) { toast(`No price for ${spot.symbol} — cannot pick the ATM strike`, 'err'); return; }
    const ch = await api.chain(spot.root, exp);
    const atm = ch.strikes.reduce((best, s) => (Math.abs(s.strike - px) < Math.abs(best.strike - px) ? s : best), ch.strikes[0]);
    await Promise.all([fut ? b.setSymbol(fut) : null, atm?.CE ? c.setSymbol(atm.CE) : null, atm?.PE ? e.setSymbol(atm.PE) : null]);
    toast(`ATM ${atm.strike} (${spot.symbol} last ${px}) · expiry ${exp}${fut ? '' : ' · no future listed'}`);
  } catch (err) { toast(`Could not build the option set: ${err.message}`, 'err'); }
}

async function layoutMenu(anchor) {
  document.querySelectorAll('.pop-menu').forEach((m) => m._close?.());
  const m = el('div', 'pop-menu lay-menu');
  const head = (t) => m.append(el('div', 'pm-head', t));
  head('Layout');
  const grid = el('div', 'lm-grid');
  for (const L of LAYOUTS) {
    const b = el('button', `lm-lay${L.id === app.layout.id ? ' on' : ''}`);
    b.innerHTML = layoutIcon(L.id, 26); b.title = L.label; b.dataset.id = L.id;
    b.onclick = () => { close(); setLayout(L.id); };
    grid.append(b);
  }
  m.append(grid);
  m.append(el('div', 'pm-sep'));
  head('Sync across charts');
  for (const [k, label, hint] of [['symbol', 'Symbol', ''], ['tf', 'Interval', ''], ['crosshair', 'Crosshair', ''], ['time', 'Date range', 'scroll / zoom']]) {
    const r = el('label', 'pm-item lm-check');
    r.innerHTML = `<input type="checkbox"${app.layout.sync[k] ? ' checked' : ''}><span>${label}</span>${hint ? `<span class="pm-hint">${hint}</span>` : ''}`;
    r.querySelector('input').onchange = (e) => setSync(k, e.target.checked);
    m.append(r);
  }
  m.append(el('div', 'lm-note', 'Drawings are shared by every chart showing the same symbol.'));
  m.append(el('div', 'pm-sep'));
  const item = (label, hint, fn, disabled = false) => {
    const r = el('div', `pm-item${disabled ? ' dis' : ''}`);
    r.innerHTML = `<span>${esc(label)}</span>${hint ? `<span class="pm-hint">${esc(hint)}</span>` : ''}`;
    if (!disabled) r.onclick = () => { close(); fn(); };
    m.append(r); return r;
  };
  item(app.layout.max ? 'Restore layout' : 'Maximize active chart', 'Alt+Enter', () => toggleMax(app.active), app.panes.length < 2);
  item('Spot · Future · ATM CE · ATM PE', app.active?.inst ? (app.active.inst.root || '') : '', quickOptionSet, !app.active?.inst);
  m.append(el('div', 'pm-sep'));
  head('Saved layouts');
  const list = el('div', 'lm-saved');
  m.append(list);
  const save = el('div', 'lm-save');
  save.innerHTML = '<input placeholder="Name this layout…" spellcheck="false"><button class="btn primary">Save</button>';
  m.append(save);
  const input = save.querySelector('input');
  const doSave = async () => {
    const name = input.value.trim();
    if (!name) { input.focus(); return; }
    try { await api.save('workspace', name, { type: 'layout', ...layoutState() }); toast(`Layout "${name}" saved`); input.value = ''; fill(); }
    catch (e) { toast(`Could not save: ${e.message}`, 'err'); }
  };
  save.querySelector('button').onclick = doSave;
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter') doSave(); e.stopPropagation(); });
  const fill = async () => {
    list.innerHTML = '<div class="lm-empty">Loading…</div>';
    let items = [];
    try { items = (await api.list('workspace', 1)).items.filter((x) => x.body?.type === 'layout'); } catch { /* none */ }
    list.innerHTML = items.length ? '' : '<div class="lm-empty">None yet — arrange charts, then name and save below.</div>';
    for (const it of items) {
      const r = el('div', 'pm-item lm-row');
      r.innerHTML = `${layoutIcon(it.body.id, 18)}<span>${esc(it.key)}</span><span class="pm-hint">${it.body.charts.map((c) => esc(c.symbol || '')).join(' · ')}</span>`;
      const x = el('button', 'lm-del', '✕'); x.title = 'Delete this saved layout';
      x.onclick = async (e) => { e.stopPropagation(); if (!confirm(`Delete saved layout "${it.key}"?`)) return; await api.remove('workspace', it.key).catch(() => {}); fill(); };
      r.append(x);
      r.onclick = () => { close(); loadSavedLayout(it.body); };
      list.append(r);
    }
  };
  document.body.append(m);
  const ar = anchor.getBoundingClientRect();
  m.style.left = `${Math.min(ar.left, innerWidth - m.offsetWidth - 8)}px`;
  m.style.top = `${ar.bottom + 4}px`;
  const close = dismissable(m, () => m.remove());
  m._close = close;
  await fill();
}

async function loadSavedLayout(body) {
  Object.assign(app.layout.sync, body.sync || {});
  await setLayout(body.id, { charts: body.charts, ratios: body.ratios, active: body.active || 0 });
}

function setCursor(mode) {
  app.prefs.cursor = mode;
  app.panes.forEach((p) => p.setCursorMode(mode));
}

// ── sidebar ────────────────────────────────────────────────────────────────
const SIDE_TABS = [
  { id: 'watchlist', title: 'Watchlist and details', icon: '<svg viewBox="0 0 28 28" width="26" height="26" fill="none" stroke="currentColor" stroke-width="1.3"><path d="M6 8h16M6 14h16M6 20h10"/></svg>' },
  { id: 'fno', title: 'NSE F&O stocks: futures, options, option chain', icon: '<svg viewBox="0 0 28 28" width="26" height="26" fill="none" stroke="currentColor" stroke-width="1.3"><path d="M5 21V7M5 21h18"/><path d="M8 17l4-5 3 3 6-7"/><text x="15" y="25" font-size="6" fill="currentColor" stroke="none" font-family="sans-serif">F&amp;O</text></svg>' },
  { id: 'alerts', title: 'Alerts and alert log', icon: ALERT_ICON.replace(/width="18" height="18"/, 'width="26" height="26"') },
  { id: 'tree', title: 'Object tree (drawings)', icon: DRAW_ICONS.tree },
];

function buildSidebar() {
  const body = document.getElementById('side-body');
  const tabs = document.getElementById('side-tabs');
  const pWatch = el('div', 'side-page wl-page');
  const pTree = el('div', 'side-page');
  const pFno = el('div', 'side-page fno-page');
  const pAlerts = el('div', 'side-page al-page');
  body.append(pWatch, pFno, pAlerts, pTree);
  app.side.alerts = new AlertsPanel(pAlerts);
  app.side.fno = new FnoPanel(pFno, { onOpen: (i) => app.active.setSymbol(i), onNewPanel: openInNewPanel,
    onChain: openChainFor, getActiveToken: () => app.active?.inst?.token });
  const top = el('div', 'wl-top'), split = el('div', 'wl-split'), bottom = el('div', 'wl-bottom');
  pWatch.append(top, split, bottom);
  app.side.watch = new Watchlist(top, { onOpen: (i) => app.active.setSymbol(i), getActiveToken: () => app.active?.inst?.token,
    onChain: (root) => openChainFor(root), onNewPanel: openInNewPanel });
  app.side.info = new InfoPanel(bottom);
  app.side.tree = new ObjectTree(pTree, layer);
  // drag the divider between list and details
  split.onpointerdown = (e) => {
    const r = pWatch.getBoundingClientRect();
    const mv = (ev) => { const h = Math.max(120, Math.min(r.height - 80, ev.clientY - r.top)); top.style.flex = `0 0 ${h}px`; app.prefs.wlHeight = h; };
    window.addEventListener('pointermove', mv);
    window.addEventListener('pointerup', () => { window.removeEventListener('pointermove', mv); saveLast(); }, { once: true });
    e.preventDefault();
  };
  const pages = { watchlist: pWatch, fno: pFno, alerts: pAlerts, tree: pTree };
  const show = (id) => {
    const same = app.prefs.sideTab === id && !document.getElementById('sidebar').classList.contains('collapsed');
    document.getElementById('sidebar').classList.toggle('collapsed', same);
    app.prefs.sideTab = id;
    Object.entries(pages).forEach(([k, v]) => { v.style.display = k === id ? '' : 'none'; });
    tabs.querySelectorAll('.side-tab').forEach((b) => b.classList.toggle('on', b.dataset.id === id && !same));
    if (id === 'tree') app.side.tree.render();
    if (id === 'fno' && !same) app.side.fno.activate(); else app.side.fno.deactivate();
    if (id === 'alerts' && !same) app.side.alerts.activate(); else app.side.alerts.deactivate();
    app.panes.forEach((p) => p.events.emit('resize'));
    saveLast();
  };
  for (const t of SIDE_TABS) {
    const b = el('button', 'side-tab');
    b.innerHTML = t.icon; b.title = t.title; b.dataset.id = t.id;
    b.onclick = () => show(t.id);
    tabs.append(b);
  }
  app.side.showTab = (id) => { app.prefs.sideTab = null; show(id); };
  app.side.applyHeight = () => { if (app.prefs.wlHeight) top.style.flex = `0 0 ${app.prefs.wlHeight}px`; };
  // drag the sidebar's left edge to make it wider (F&O columns, option details)
  const sb = document.getElementById('sidebar');
  const grip = el('div'); grip.id = 'side-resize'; grip.title = 'Drag to resize the panel';
  sb.append(grip);
  app.side.applyWidth = () => { if (app.prefs.sideWidth) sb.style.width = `${app.prefs.sideWidth}px`; };
  grip.onpointerdown = (e) => {
    e.preventDefault();
    const right = sb.getBoundingClientRect().right;
    grip.classList.add('drag');
    const mv = (ev) => { app.prefs.sideWidth = Math.round(Math.max(260, Math.min(innerWidth * 0.5, right - ev.clientX))); app.side.applyWidth(); };
    window.addEventListener('pointermove', mv);
    window.addEventListener('pointerup', () => { grip.classList.remove('drag'); window.removeEventListener('pointermove', mv); saveLast(); }, { once: true });
  };
}

// ── keyboard ───────────────────────────────────────────────────────────────
/** Up / down arrows: open the previous / next symbol of the list on show (watchlist, or the F&O list). */
function stepList(dir) {
  const side = document.getElementById('sidebar');
  const fno = app.prefs.sideTab === 'fno' && !side?.classList.contains('collapsed') && app.side.fno;
  const box = fno ? app.side.fno.root : app.side.watch.body;
  const all = [...box.querySelectorAll(fno ? '.fno-row' : '.wl-row')];
  const shown = all.filter((r) => r.offsetParent !== null);       // skips folded sections; all rows when the panel is shut
  const rows = shown.length ? shown : all;
  if (!rows.length) return;
  const i = rows.findIndex((r) => r.classList.contains('active'));
  const next = rows[i < 0 ? 0 : Math.max(0, Math.min(rows.length - 1, i + dir))];
  if (next === rows[i]) return;
  const key = fno ? `[data-sym="${CSS.escape(next.dataset.sym || '')}"]` : `[data-token="${next.dataset.token}"]`;
  next.click();                                       // the F&O list re-renders its rows on a click
  (box.querySelector(`${fno ? '.fno-row' : '.wl-row'}${key}`) || next).scrollIntoView({ block: 'nearest' });
}

function onKey(e) {
  const tag = (e.target.tagName || '').toLowerCase();
  if (tag === 'input' || tag === 'textarea' || tag === 'select' || e.target.isContentEditable) return;
  if (document.querySelector('.modal-back')) return;
  const L = layer();
  const k = e.key;
  if ((e.ctrlKey || e.metaKey) && (k === 'z' || k === 'Z') && !e.shiftKey) { L?.undo(); e.preventDefault(); return; }
  if ((e.ctrlKey || e.metaKey) && (k === 'y' || ((k === 'z' || k === 'Z') && e.shiftKey))) { L?.redo(); e.preventDefault(); return; }
  if (k === 'Escape') { if (drawState.tool) drawState.set({ tool: null }); else L?.select(null); return; }
  if ((k === 'Delete' || k === 'Backspace') && L?.selected) { L.remove(L.selected); e.preventDefault(); return; }
  if (e.altKey) {
    const combo = `Alt+${k.toUpperCase()}`;
    if (combo === 'Alt+ENTER') { toggleMax(app.active); e.preventDefault(); return; }
    if (combo === 'Alt+R') { app.active?.resetView(); e.preventDefault(); return; }
    if (SHORTCUTS[combo]) { app.side.drawbar.pick(SHORTCUTS[combo]); e.preventDefault(); return; }
    if (combo === 'Alt+A') { openAlertDialog({ pane: app.active }); e.preventDefault(); return; }
    if (combo === 'Alt+W') { app.side.watch.addCurrent(app.active?.inst); e.preventDefault(); return; }
    return;
  }
  if ((e.ctrlKey || e.metaKey) && (k === 's' || k === 'S')) { saveWorkspace(); e.preventDefault(); return; }
  if (e.ctrlKey || e.metaKey) return;
  if (k === '/') { openIndicators(inds()); e.preventDefault(); return; }
  if ((k === 'ArrowUp' || k === 'ArrowDown') && !e.shiftKey) { stepList(k === 'ArrowDown' ? 1 : -1); e.preventDefault(); return; }
  if (/^[a-zA-Z]$/.test(k)) { search(k); e.preventDefault(); return; }
  if (/^[0-9,]$/.test(k)) { askTf(k === ',' ? '' : k); e.preventDefault(); }
}

// ── boot ───────────────────────────────────────────────────────────────────
async function boot() {
  await settings.load();
  const applyBody = () => {
    const s = settings.get();
    document.body.className = `theme-${s.theme}${s.legendInds ? '' : ' no-ind-legend'}`;
    const t = document.getElementById('tb-theme');
    t.innerHTML = s.theme === 'light' ? THEME_ICONS.dark : THEME_ICONS.light;
    t.title = s.theme === 'light' ? 'Switch to the dark theme' : 'Switch to the light theme';
  };
  settings.events.on('change', () => { applyBody(); app.panes.forEach((p) => p.applySettings()); saveLast(); });
  applyBody();

  let last = null;
  try { last = await api.load('prefs', 'last'); } catch { /* first run */ }
  try { app.indDefaults = (await api.load('prefs', 'inddefaults')) || {}; } catch { /* none saved */ }
  if (last) Object.assign(app.prefs, { favTfs: last.favTfs?.length ? last.favTfs : app.prefs.favTfs, sideTab: last.sideTab || 'watchlist', wlHeight: last.wlHeight, sideWidth: last.sideWidth, cursor: last.cursor, volumeAdded: last.volumeAdded });

  buildSidebar();
  app.side.style = new StyleBar(document.getElementById('stylebar-host'), layer);
  app.side.drawbar = new DrawBar(document.getElementById('drawbar'), {
    getLayer: layer,
    getInds: () => inds(),
    onCursor: setCursor,
    onClearAll: () => {
      const L = layer();
      const n = L?.items.length || 0;
      if (!n) { toast('No drawings on this symbol'); return; }
      if (confirm(`Remove all ${n} drawing${n === 1 ? '' : 's'} on ${app.active.inst.symbol}? (Ctrl+Z brings them back)`)) L.clearAll();
    },
  });
  if (app.prefs.cursor) { app.side.drawbar.cursor = app.prefs.cursor; app.side.drawbar.render(); }

  document.getElementById('tb-symbol').onclick = () => search('');
  document.getElementById('tb-tf-more').onclick = (e) => tfMenu(e.currentTarget);
  document.getElementById('tb-type').onclick = (e) => typeMenu(e.currentTarget);
  document.getElementById('tb-ind').onclick = () => openIndicators(inds());
  document.getElementById('tb-layout').onclick = (e) => layoutMenu(e.currentTarget);
  document.getElementById('tb-settings').onclick = () => openChartSettings();
  const tbAlert = document.getElementById('tb-alert');
  tbAlert.innerHTML = `${ALERT_ICON}<span>Alert</span>`;
  tbAlert.onclick = () => openAlertDialog({ pane: app.active });
  initAlerts({
    panes: () => app.panes, active: () => app.active, indsOf: (p) => app.inds.get(p),
    openToken: async (tok) => { if (!tok) return; try { app.active.setSymbol(await api.instrument(tok)); } catch (e) { toast(e.message, 'err'); } },
  });
  document.getElementById('tb-ws').onclick = (e) => workspaceMenu(e.currentTarget);
  document.getElementById('tb-theme').onclick = () => settings.setTheme(settings.get().theme === 'light' ? 'dark' : 'light');
  const bkBtn = document.getElementById('tb-basket');
  bkBtn.onclick = () => openBasket(bkBtn);
  onBasket(() => { const n = basketCount(), c = bkBtn.querySelector('.tb-count'); c.hidden = !n; c.textContent = n; });
  initBasket();
  const posBtn = document.getElementById('tb-pos');
  posBtn.onclick = () => openPositions(posBtn);
  document.getElementById('tb-chain').onclick = async () => {
    const info = app.active?.inst && await infoOf(app.active.inst);
    if (info?.has_derivatives && info.underlying) openChainFor(info.underlying.root);
  };
  document.getElementById('tb-fit').onclick = () => app.active.fitAll();
  document.getElementById('tb-reset').onclick = () => app.active.resetView();
  document.getElementById('tb-undo').innerHTML = DRAW_ICONS.undo;
  document.getElementById('tb-redo').innerHTML = DRAW_ICONS.redo;
  document.getElementById('tb-undo').onclick = () => layer()?.undo();
  document.getElementById('tb-redo').onclick = () => layer()?.redo();
  document.getElementById('tb-shot').onclick = async () => {
    const c = await app.active.screenshot();
    downloadCanvas(c, `${app.active.inst?.symbol || 'chart'}_${app.active.tf.text}_${new Date().toISOString().slice(0, 19).replace(/[:T]/g, '')}.png`);
  };
  document.addEventListener('keydown', onKey);
  stream.onStatus(renderStatus);

  app.side.showTab(app.prefs.sideTab || 'watchlist');
  if (matchMedia('(max-width: 900px)').matches) {    // small screens: the chart first, the panel on demand
    document.getElementById('sidebar').classList.add('collapsed');
    document.querySelectorAll('.side-tab').forEach((b) => b.classList.remove('on'));
    app.side.fno.deactivate(); app.side.alerts.deactivate();
  }
  app.side.applyHeight();
  app.side.applyWidth();
  const lay = last?.layout;
  const watchReady = app.side.watch.init();
  if (lay?.id && LAYOUT[lay.id] && lay.charts?.length) {
    Object.assign(app.layout.sync, lay.sync || {});
    await setLayout(lay.id, { charts: lay.charts, ratios: lay.ratios, active: lay.active || 0 });
  } else {
    await setLayout('1', { charts: [last?.chart || { defaultVolume: true }] });
  }
  if (!app.prefs.volumeAdded) {             // Volume is an indicator now; add it once, like a default chart
    const im = app.inds.get(app.panes[0]);
    if (!im.list.some((I) => I.id === 'vol')) im.add('vol');
    app.prefs.volumeAdded = true;
  }
  renderTfButtons(); renderTypeButton();
  await watchReady;
  if (app.active?.inst) app.side.watch.highlight(app.active.inst.token);
  app.workspace = last?.workspace || null;
  if (!app.workspace) {                     // first run: what is on screen becomes "Default"
    app.workspace = 'Default';
    await api.save('workspace', 'Default', captureWorkspace()).catch(() => {});
  }
  renderWorkspaceButton();
  saveLast();
}

Object.assign(app, { captureWorkspace, switchWorkspace, saveWorkspace, setLayout, toggleMax, setSync, quickOptionSet, loadSavedLayout, layoutState, openInNewPanel, openChainFor });
boot();
