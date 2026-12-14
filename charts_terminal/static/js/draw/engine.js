// Drawing engine: one DrawingLayer per chart pane, one shared DrawStore per (layout, symbol).
// Anchors are {t: chart time, p: price}. Mapping time -> x goes through the bar index (logical),
// interpolating inside gaps and extrapolating with the bar length beyond the data, so drawings stay
// on the same candles across zoom, scroll, timeframe and chart-type changes, and can reach the future.
import { api } from '../core/api.js';
import { Emitter, debounce, fmtNum, fmtVol, decimalsOf } from '../core/util.js';
import { tfSeconds, fmtTime } from '../core/tf.js';
import { TOOL } from './tools.js';
import { sessionOf, tradingSecs, fromTradingSecs, barTradingSecs } from './timemap.js';
import { dist } from './geom.js';

let _seq = 0;
const uid = () => `d${Date.now().toString(36)}${(_seq++).toString(36)}`;
const strip = (o) => JSON.parse(JSON.stringify(o, (k, v) => (k.startsWith('_') ? undefined : v)));

export const DEFAULT_STYLE = { color: '#2962ff', width: 2, dash: 0, fillOpacity: 0.15 };

/** Global drawing-mode state shared by every pane (the left toolbar edits it). */
export const drawState = {
  events: new Emitter(),
  tool: null, magnet: false, stay: false, hideAll: false, lockAll: false,
  lastStyle: {},                    // last style used per tool id (new drawings inherit it)
  set(p) { Object.assign(this, p); this.events.emit('change', this); },
  /** Remember a drawing's look for the next one of its kind — saved, so it survives reloads and devices. */
  rememberStyle(type, style) {
    const { text, ...keep } = style || {};
    this.lastStyle[type] = JSON.parse(JSON.stringify(keep));
    saveStyles();
  },
};
const saveStyles = debounce(() => api.save('prefs', 'drawstyle', drawState.lastStyle).catch(() => {}), 800);
api.load('prefs', 'drawstyle').then((v) => { if (v && typeof v === 'object') Object.assign(drawState.lastStyle, v); }).catch(() => {});

// ── store: drawings of one symbol in one layout, shared by every pane showing it ──
class DrawStore {
  constructor(key) {
    this.key = key;
    this.items = [];
    this.undo = [];
    this.redo = [];
    this.events = new Emitter();
    this.loaded = false;
    this._save = debounce(() => this.persist(), 500);
  }
  async load() {
    if (this.loaded) return;
    try {
      const b = await api.load('drawings', this.key);
      this.items = Array.isArray(b?.items) ? b.items : [];
    } catch { this.items = []; }
    this.loaded = true;
    this.events.emit('change');
  }
  persist() {
    const items = strip(this.items);
    const p = items.length ? api.save('drawings', this.key, { v: 1, items }) : api.remove('drawings', this.key);
    p.catch((e) => console.warn('saving drawings failed', e));
  }
  snapshot() { this.undo.push(JSON.stringify(strip(this.items))); if (this.undo.length > 200) this.undo.shift(); this.redo = []; }
  changed() { this._save(); this.events.emit('change'); }
  doUndo() { if (!this.undo.length) return false; this.redo.push(JSON.stringify(strip(this.items))); this.items = JSON.parse(this.undo.pop()); this.changed(); return true; }
  doRedo() { if (!this.redo.length) return false; this.undo.push(JSON.stringify(strip(this.items))); this.items = JSON.parse(this.redo.pop()); this.changed(); return true; }
  get(id) { return this.items.find((d) => d.id === id); }
}
const STORES = new Map();
export function storeFor(layout, token) {
  const key = `${layout}/${token}`;
  if (!STORES.has(key)) STORES.set(key, new DrawStore(key));
  return STORES.get(key);
}

// ── LWC primitive that paints all drawings of a pane ──
class Primitive {
  constructor(layer) {
    this.layer = layer;
    this._views = [{ zOrder: () => 'top', renderer: () => ({ draw: (target) => target.useMediaCoordinateSpace(({ context, mediaSize }) => layer.render(context, mediaSize)) }) }];
  }
  attached({ requestUpdate }) { this.requestUpdate = requestUpdate; }
  detached() { this.requestUpdate = null; }
  updateAllViews() {}
  paneViews() { return this._views; }
  priceAxisViews() { return this.layer.axisViews('p'); }
  timeAxisViews() { return this.layer.axisViews('t'); }
  hitTest(x, y) {
    const L = this.layer;
    if (drawState.tool) return { cursorStyle: 'crosshair', externalId: 'draw', zOrder: 'top' };
    const h = L.hit({ x, y });
    if (!h) return null;
    return { cursorStyle: h.handle !== undefined ? 'pointer' : (h.d.locked || drawState.lockAll) ? 'default' : 'move', externalId: h.d.id, zOrder: 'top' };
  }
}

export class DrawingLayer {
  constructor(pane, layoutKey = 'default') {
    this.pane = pane;
    this.layout = layoutKey;
    this.events = new Emitter();
    this.store = null;
    this.selected = null;
    this.creating = null;          // {d, idx, n, moved}
    this.drag = null;
    this.prim = new Primitive(this);
    pane.attachPrimitive(this.prim);
    this._unstore = null;
    pane.events.on('symbol', () => this.bindSymbol());
    pane.events.on('render', () => this.update());
    this._unDraw = drawState.events.on('change', () => { if (!drawState.tool) this.cancelCreate(); this.update(); });

    const box = pane.box;
    this._down = (e) => this.onDown(e);
    box.addEventListener('pointerdown', this._down, true);
    box.addEventListener('mousedown', (e) => { if (this._swallow) { e.stopPropagation(); e.preventDefault(); } }, true);
    box.addEventListener('touchstart', (e) => { if (this._swallow) e.stopPropagation(); }, { capture: true, passive: true });
    box.addEventListener('dblclick', (e) => this.onDbl(e), true);
    this._move = (e) => this.onMove(e);
    this._up = (e) => this.onUp(e);
    box.addEventListener('pointermove', (e) => { if (this.creating && !this.drag) this.onMove(e); });
  }

  update() { this.prim.requestUpdate?.(); }

  /** Called before the chart is removed (multi-chart layouts shrink). */
  dispose() {
    this._unDraw?.();
    this._unstore?.();
    window.removeEventListener('pointermove', this._move);
    window.removeEventListener('pointerup', this._up);
    this.creating = null; this.drag = null;
  }

  async bindSymbol() {
    if (this._unstore) this._unstore();
    if (this.selected) this.select(null);
    this.creating = null;
    const tok = this.pane.inst?.token;
    if (!tok) return;
    this.store = storeFor(this.layout, tok);
    this._unstore = this.store.events.on('change', () => {
      if (this.selected && !this.store.get(this.selected)) this.select(null);
      this.update();
      this.events.emit('change');
    });
    await this.store.load();
    this.update();
    this.events.emit('change');
  }

  get items() { return this.store ? this.store.items : []; }

  // ── mapping ──
  M(size) {
    const p = this.pane, ts = p.chart.timeScale(), s = p.series;
    const pts = p.points;
    const n = pts.length;
    // outside the loaded bars: count trading time (session, weekdays), never nights and weekends
    const sess = sessionOf(p.inst?.exchange), unit = barTradingSecs(p.tf, sess);
    const U = (t) => tradingSecs(t, sess) / unit;
    const l = (t) => {
      if (!n) return 0;
      if (t <= pts[0].time) return U(t) - U(pts[0].time);
      if (t >= pts[n - 1].time) return n - 1 + U(t) - U(pts[n - 1].time);
      let lo = 0, hi = n - 1;
      while (hi - lo > 1) { const m = (lo + hi) >> 1; if (pts[m].time <= t) lo = m; else hi = m; }
      // between two bars: trading time too, so a point in a night / weekend gap sits on the next open on every
      // timeframe, a daily point (00:00) on that day's first intraday bar, and an intraday point at its share of the day
      const a = U(pts[lo].time), b = U(pts[hi].time);
      return b > a ? lo + Math.min(1, Math.max(0, (U(t) - a) / (b - a))) : lo;
    };
    const t = (L) => {
      if (!n) return 0;
      if (L <= 0) return fromTradingSecs(tradingSecs(pts[0].time, sess) + L * unit, sess);
      if (L >= n - 1) return fromTradingSecs(tradingSecs(pts[n - 1].time, sess) + (L - (n - 1)) * unit, sess);
      const i = Math.floor(L), f = L - i;
      if (!f) return pts[i].time;
      const a = tradingSecs(pts[i].time, sess), b = tradingSecs(pts[i + 1].time, sess);
      return fromTradingSecs(a + f * (b - a), sess);
    };
    const dec = decimalsOf(p.inst?.tick ?? 0.05);
    return {
      w: size?.width ?? 0, h: size?.height ?? 0, l, t,
      xl: (L) => ts.logicalToCoordinate(L),
      x: (tt) => ts.logicalToCoordinate(l(tt)),
      y: (pr) => s.priceToCoordinate(pr),
      p: (y) => s.coordinateToPrice(y),
      lFromX: (x) => ts.coordinateToLogical(x),
      fmt: (v) => fmtNum(v, dec), vol: fmtVol, tick: p.inst?.tick || 0.05,
      bars: p.bars,
      span: (sec) => {
        const d = Math.floor(sec / 86400), h = Math.floor((sec % 86400) / 3600), m = Math.round((sec % 3600) / 60);
        return [d ? `${d}d` : '', h ? `${h}h` : '', m && d < 2 ? `${m}m` : ''].filter(Boolean).join(' ') || '0m';
      },
      selected: false,
    };
  }

  px(d, M) { return d.pts.map((a) => ({ x: M.x(a.t), y: M.y(a.p) })); }

  /** Anchor under a pixel position (snapped to a bar; magnet snaps price to that bar's O/H/L/C). */
  anchorAt(x, y, M, { magnet = drawState.magnet } = {}) {
    let L = M.lFromX(x);
    if (L === null) L = 0;
    L = Math.round(L);
    let pr = M.p(y);
    if (magnet && !['renko', 'linebreak'].includes(this.pane.type)) {
      const t0 = M.t(L);
      const b = this.pane.barAt(t0);
      if (b) {
        let best = pr, bd = Infinity;
        for (const v of [b[1], b[2], b[3], b[4]]) { const dd = Math.abs(M.y(v) - y); if (dd < bd) { bd = dd; best = v; } }
        pr = best;
      }
    }
    return { t: M.t(L), p: pr };
  }

  // ── rendering ──
  render(ctx, size) {
    this._size = size;
    if (!this.store || !this.pane.points.length) return;
    const M = this.M(size);
    if (!drawState.hideAll) {
      for (const d of this.items) {
        if (d.hidden) continue;
        const tool = TOOL[d.type];
        if (!tool) continue;
        const P = this.px(d, M);
        if (P.some((q) => q.x === null || q.y === null)) continue;
        M.selected = d.id === this.selected || d === this.creating?.d;
        ctx.save();
        try { tool.draw(ctx, P, d, M); } catch (e) { console.warn(d.type, e); }
        ctx.restore();
        if (M.selected) this.drawHandles(ctx, tool, P, d);
      }
    }
    if (this.creating && !this.items.includes(this.creating.d)) {
      const d = this.creating.d, tool = TOOL[d.type];
      const P = this.px(d, M);
      if (!P.some((q) => q.x === null || q.y === null)) {
        M.selected = true;
        ctx.save(); tool.draw(ctx, P, d, M); ctx.restore();
        this.drawHandles(ctx, tool, P, d);
      }
    }
  }

  drawHandles(ctx, tool, P, d) {
    const hs = tool.handles ? tool.handles(P, d) : P;
    ctx.save();
    for (const h of hs) {
      ctx.beginPath(); ctx.arc(h.x, h.y, 5, 0, Math.PI * 2);
      ctx.fillStyle = (d.locked || drawState.lockAll) ? '#787b86' : '#ffffff';
      ctx.fill(); ctx.lineWidth = 1.5; ctx.strokeStyle = d.style.color || '#2962ff'; ctx.setLineDash([]); ctx.stroke();
    }
    ctx.restore();
  }

  axisViews(kind) {
    if (!this.store || drawState.hideAll || !this.pane.points.length) return [];
    const M = this.M(this._size);
    const out = [];
    const view = (coord, text, bg) => ({
      coordinate: () => coord, text: () => text, textColor: () => '#ffffff', backColor: () => bg,
      visible: () => true, tickVisible: () => true,
    });
    for (const d of this.items) {
      if (d.hidden) continue;
      const tool = TOOL[d.type];
      const sel = d.id === this.selected;
      if (kind === 'p') {
        const list = sel ? d.pts.map((a) => ({ p: a.p })) : (tool?.axis ? tool.axis(d) : []);
        for (const a of list) { const y = M.y(a.p); if (y !== null) out.push(view(y, M.fmt(a.p), d.style.color)); }
      } else {
        const list = sel ? d.pts.map((a) => ({ t: a.t })) : (tool?.axisT ? tool.axisT(d) : []);
        const intraday = this.pane.tf.kind === 's' || this.pane.tf.kind === 'm';
        for (const a of list) { const x = M.x(a.t); if (x !== null) out.push(view(x, fmtTime(Math.round(a.t), intraday), d.style.color)); }
      }
    }
    return out;
  }

  // ── hit testing ──
  hit(p) {
    if (!this.store || drawState.hideAll || !this._size) return null;
    const M = this.M(this._size);
    const sel = this.selected && this.store.get(this.selected);
    if (sel && !sel.hidden) {
      const tool = TOOL[sel.type];
      const P = this.px(sel, M);
      const hs = tool.handles ? tool.handles(P, sel) : P;
      for (let i = 0; i < hs.length; i++) if (dist(p, hs[i]) <= 7) return { d: sel, handle: i };
    }
    for (let i = this.items.length - 1; i >= 0; i--) {
      const d = this.items[i];
      if (d.hidden) continue;
      const tool = TOOL[d.type];
      const P = this.px(d, M);
      if (P.some((q) => q.x === null || q.y === null)) continue;
      M.selected = d.id === this.selected;
      try { if (tool.hit(p, P, d, M)) return { d }; } catch { /* partial drawing */ }
    }
    return null;
  }

  // ── pointer handling ──
  local(e) {
    const r = this.pane.box.getBoundingClientRect();
    return { x: e.clientX - r.left, y: e.clientY - r.top };
  }
  inPane(p) {
    const sz = this.pane.chart.paneSize(0);
    return p.x >= 0 && p.y >= 0 && p.x < sz.width && p.y < sz.height;
  }
  swallow(e) {
    this._swallow = true;
    e.stopPropagation(); e.preventDefault();
    setTimeout(() => { this._swallow = false; }, 0);
  }

  onDown(e) {
    if (e.button !== 0 || !this.store || !this.pane.points.length) return;
    const p = this.local(e);
    if (!this.inPane(p)) return;
    const M = this.M(this._size);
    if (this.creating) { this.swallow(e); this.creatingClick(p, M); return; }
    if (drawState.tool) { this.swallow(e); this.startCreate(drawState.tool, p, M, e); return; }
    const h = this.hit(p);
    if (!h) { if (this.selected) this.select(null); return; }
    this.swallow(e);
    this.select(h.d.id);
    if (h.d.locked || drawState.lockAll) return;
    const a = this.anchorAt(p.x, p.y, M, { magnet: false });
    this.drag = { d: h.d, handle: h.handle, start: { L: M.l(a.t), p: a.p }, orig: JSON.parse(JSON.stringify(strip(h.d.pts))), snap: false };
    window.addEventListener('pointermove', this._move);
    window.addEventListener('pointerup', this._up, { once: true });
  }

  onMove(e) {
    const p = this.local(e);
    const M = this.M(this._size);
    if (this.creating) {
      const c = this.creating;
      const a = this.anchorAt(p.x, p.y, M);
      if (c.n === 0) {                                   // brush
        const last = c.d.pts[c.d.pts.length - 1];
        const lp = { x: M.x(last.t), y: M.y(last.p) };
        if (dist(lp, p) > 3) c.d.pts.push({ t: M.t(M.lFromX(p.x)), p: M.p(p.y) });
      } else c.d.pts[c.idx] = a;
      if (c.downAt && dist(c.downAt, p) > 4) c.moved = true;
      this.update();
      return;
    }
    if (!this.drag) return;
    const g = this.drag, d = g.d, tool = TOOL[d.type];
    if (!g.snap) { this.store.snapshot(); g.snap = true; }
    if (g.handle !== undefined) {
      const a = this.anchorAt(p.x, p.y, M);
      if (tool.moveHandle) { d.pts = JSON.parse(JSON.stringify(g.orig)); tool.moveHandle(d, g.handle, a); }
      else d.pts[g.handle] = a;
    } else {
      const now = this.anchorAt(p.x, p.y, M, { magnet: false });
      const dl = Math.round(M.l(now.t) - g.start.L), dp = now.p - g.start.p;
      d.pts = g.orig.map((o) => ({ t: d.type === 'brush' ? M.t(M.l(o.t) + dl) : M.t(Math.round(M.l(o.t)) + dl), p: o.p + dp }));
    }
    this.update();
  }

  onUp() {
    window.removeEventListener('pointermove', this._move);
    if (this.drag) {
      if (this.drag.snap) this.store.changed();
      this.drag = null;
    }
    if (this.creating) {
      const c = this.creating;
      if (c.n === 0) { this.finishCreate(); return; }
      if (c.n === 2 && c.idx === 1 && c.moved) this.finishCreate();   // press-drag-release creates a 2-point tool
    }
  }

  startCreate(type, p, M) {
    const tool = TOOL[type];
    const a = this.anchorAt(p.x, p.y, M);
    const style = { ...DEFAULT_STYLE, ...(tool.defaults || {}), ...JSON.parse(JSON.stringify(drawState.lastStyle[type] || {})) };
    const d = { id: uid(), type, pts: [a], style, locked: false, hidden: false };
    if (tool.n === 1) {
      if (tool.init) tool.init(d, M, a);
      this.creating = { d, n: 1, idx: 0 };
      this.finishCreate();
      return;
    }
    if (tool.n === 0) {
      d.pts = [{ t: M.t(M.lFromX(p.x)), p: M.p(p.y) }];
      this.creating = { d, n: 0, idx: 0 };
      window.addEventListener('pointermove', this._move);
      window.addEventListener('pointerup', this._up, { once: true });
      return;
    }
    d.pts = [a, { ...a }];
    this.creating = { d, n: tool.n, idx: 1, downAt: p, moved: false };
    window.addEventListener('pointerup', this._up, { once: true });
    this.update();
  }

  creatingClick(p, M) {
    const c = this.creating;
    c.d.pts[c.idx] = this.anchorAt(p.x, p.y, M);
    if (c.idx + 1 < c.n) { c.idx += 1; c.d.pts[c.idx] = { ...c.d.pts[c.idx - 1] }; c.moved = false; c.downAt = p; this.update(); return; }
    this.finishCreate();
  }

  finishCreate() {
    const c = this.creating;
    if (!c) return;
    window.removeEventListener('pointermove', this._move);
    this.creating = null;
    const d = c.d;
    if (d.type === 'brush' && d.pts.length < 2) { this.update(); return; }
    this.store.snapshot();
    this.store.items.push(d);
    this.store.changed();
    this.select(d.id);
    if (!drawState.stay) drawState.set({ tool: null });
    if (TOOL[d.type].editText) this.events.emit('edit-text', d);
  }

  cancelCreate() {
    if (!this.creating) return;
    this.creating = null;
    window.removeEventListener('pointermove', this._move);
    this.update();
  }

  onDbl(e) {
    const p = this.local(e);
    if (!this.inPane(p)) return;
    const h = this.hit(p);
    if (!h) return;
    e.stopPropagation(); e.preventDefault();
    this.select(h.d.id);
    this.events.emit('settings', h.d);
  }

  // ── commands (used by the style bar, object tree and keyboard) ──
  select(id) {
    this.selected = id;
    this.update();
    this.events.emit('select', id ? this.store.get(id) : null);
  }
  current() { return this.selected && this.store ? this.store.get(this.selected) : null; }

  mutate(id, fn) {
    const d = this.store?.get(id);
    if (!d) return;
    this.store.snapshot();
    fn(d);
    if (d.style) drawState.rememberStyle(d.type, d.style);
    this.store.changed();
    this.events.emit('select', this.current());
  }
  remove(id) {
    if (!this.store?.get(id)) return;
    this.store.snapshot();
    this.store.items = this.store.items.filter((d) => d.id !== id);
    if (this.selected === id) this.selected = null;
    this.store.changed();
    this.events.emit('select', null);
  }
  clone(id) {
    const d = this.store?.get(id);
    if (!d) return;
    const M = this.M(this._size);
    const c = JSON.parse(JSON.stringify(strip(d)));
    c.id = uid();
    c.pts = c.pts.map((a) => ({ t: M.t(Math.round(M.l(a.t)) + 3), p: a.p }));
    this.store.snapshot();
    this.store.items.push(c);
    this.store.changed();
    this.select(c.id);
  }
  reorder(id, where) {
    const arr = this.store?.items;
    const i = arr?.findIndex((d) => d.id === id);
    if (i === undefined || i < 0) return;
    this.store.snapshot();
    const [d] = arr.splice(i, 1);
    if (where === 'front') arr.push(d); else arr.unshift(d);
    this.store.changed();
  }
  clearAll() {
    if (!this.store?.items.length) return;
    this.store.snapshot();
    this.store.items = [];
    this.selected = null;
    this.store.changed();
    this.events.emit('select', null);
  }
  undo() { return this.store?.doUndo(); }
  redo() { return this.store?.doRedo(); }
}
