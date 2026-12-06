// IndicatorManager — the indicators on one chart: computes them from the chart's real bars,
// draws each plot as a chart series (overlay on the price pane or in its own pane), draws band
// fills and level lines, keeps them current as ticks arrive, and shows a legend row per indicator.
import { LineSeries, HistogramSeries } from '../../vendor/lightweight-charts.standalone.production.mjs';
import { IND, defaultsFor, titleOf } from './defs.js';
import { isBrickType } from '../chart/types.js';
import { futureTimes } from '../core/tf.js';
import { Emitter, el, esc, fmtNum, fmtVol, decimalsOf, popMenu } from '../core/util.js';
import { DRAW_ICONS } from '../ui/drawicons.js';
import { withAlpha } from '../draw/geom.js';
import { VPPrimitive, sourceNote } from '../vp/render.js';

// A line the user coloured like the background (white on the light theme, black on the dark one)
// would vanish: draw it in the theme's text colour instead. Display only — the saved colour stays.
function rgbOf(c) {
  let m = /^#([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(c || '');
  if (m) { const h = m[1].length === 3 ? m[1].replace(/./g, '$&$&') : m[1]; return [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16)); }
  m = /rgba?\((\d+),\s*(\d+),\s*(\d+)/.exec(c || '');
  return m ? [+m[1], +m[2], +m[3]] : null;
}
const lum = ([r, g, b]) => [r, g, b].map((x) => { x /= 255; return x <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4; })
  .reduce((a, x, i) => a + x * [0.2126, 0.7152, 0.0722][i], 0);
export function visibleColor(color, bg, text) {
  const a = rgbOf(color), b = rgbOf(bg);
  if (!a || !b) return color;
  const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05) < 1.35 ? text : color;
}

let UID = 0;
const fin = (x) => Number.isFinite(x);
const LIVE_MS = 250;

/** Fills between two plots (or two levels) of one indicator, drawn under its lines. */
class FillPrimitive {
  constructor(mgr, inst) {
    this.mgr = mgr; this.inst = inst;
    this._views = [{ zOrder: () => 'bottom', renderer: () => ({ draw: () => {}, drawBackground: (target) => target.useMediaCoordinateSpace(({ context, mediaSize }) => this.draw(context, mediaSize)) }) }];
  }
  attached({ series, requestUpdate }) { this.series = series; this.requestUpdate = requestUpdate; }
  detached() { this.series = null; }
  updateAllViews() {}
  paneViews() { return this._views; }

  draw(ctx, size) {
    const I = this.inst, def = IND[I.id], st = I.styles;
    if (I.hidden || !this.series || !I.out) return;
    const ts = this.mgr.pane.chart.timeScale();
    const y = (v) => this.series.priceToCoordinate(v);
    for (const f of def.fills || []) {
      const fs = st.fills[f.id];
      if (!fs?.visible) continue;
      const la = st.levels[f.a], lb = st.levels[f.b];
      if (la && lb) {                                       // band between two levels (RSI 70/30 …)
        if (!la.visible && !lb.visible) continue;
        const y1 = y(la.value), y2 = y(lb.value);
        if (y1 === null || y2 === null) continue;
        ctx.fillStyle = withAlpha(fs.color, fs.opacity);
        ctx.fillRect(0, Math.min(y1, y2), size.width, Math.abs(y2 - y1));
        continue;
      }
      const A = I.data[f.a], B = I.data[f.b];
      if (!A || !B || !st.plots[f.a]?.visible || !st.plots[f.b]?.visible) continue;
      // both arrays share times (same shift); walk visible pairs
      const r = ts.getVisibleLogicalRange();
      const n = Math.min(A.length, B.length);
      const from = Math.max(0, Math.floor(r ? r.from : 0) - 2), to = Math.min(n - 1, Math.ceil(r ? r.to : n) + 2);
      let prev = null;
      for (let i = from; i <= to; i++) {
        const a = A[i], b = B[i];
        if (!a || !b || !fin(a.value) || !fin(b.value)) { prev = null; continue; }
        const x = ts.timeToCoordinate(a.time);
        const ya = y(a.value), yb = y(b.value);
        if (x === null || ya === null || yb === null) { prev = null; continue; }
        if (prev) {
          const up = (prev.va + a.value) >= (prev.vb + b.value);
          ctx.fillStyle = withAlpha(fs.color2 && !up ? fs.color2 : fs.color, fs.opacity);
          ctx.beginPath();
          ctx.moveTo(prev.x, prev.ya); ctx.lineTo(x, ya); ctx.lineTo(x, yb); ctx.lineTo(prev.x, prev.yb);
          ctx.closePath(); ctx.fill();
        }
        prev = { x, ya, yb, va: a.value, vb: b.value };
      }
    }
  }
}

export class IndicatorManager {
  constructor(pane, { defaults = () => ({}) } = {}) {
    this.pane = pane;
    this.list = [];
    this.events = new Emitter();
    this.userDefaults = defaults;
    this._liveTimer = null;
    this.legendMain = el('div', 'lg-inds');
    pane.legendWrap.append(this.legendMain);
    pane.events.on('render', (e) => (e?.live ? this._scheduleLive(e.isNew) : this.recompute(true)));
    pane.events.on('legend', ({ time }) => { this._hoverTime = time; this.renderLegendValues(); });
    pane.events.on('resize', () => this.placeLegends());
    pane.root.addEventListener('pointerup', () => requestAnimationFrame(() => this.placeLegends()));   // pane separator drags
    pane.events.on('symbol', () => this.list.forEach((I) => this._applyFormats(I)));
    this._offSettings = pane.settings.events.on('change', () => this._recolor());
  }

  // ── public API ────────────────────────────────────────────────────────────
  add(id, saved = null) {
    const def = IND[id];
    if (!def) return null;
    const base = defaultsFor(def);
    const ud = this.userDefaults()[id];
    const I = {
      uid: ++UID, id,
      inputs: { ...base.inputs, ...(ud?.inputs || {}), ...(saved?.inputs || {}) },
      styles: mergeStyles(base.styles, ud?.styles, saved?.styles),
      hidden: !!saved?.hidden, series: {}, data: {}, out: null, prims: [], priceLines: [],
    };
    const wantPane = saved ? saved.pane : def.overlay ? 0 : this.pane.chart.panes().length;
    this._build(I, wantPane);
    this.list.push(I);
    this._compute(I, this._bars(), true);
    this._afterLayout();
    this.events.emit('change');
    return I;
  }

  remove(uid) {
    const I = this.get(uid);
    if (!I) return;
    this._teardown(I);
    this.list = this.list.filter((x) => x !== I);
    this._afterLayout();
    this.events.emit('change');
  }

  clear() { [...this.list].forEach((I) => this._teardown(I)); this.list = []; this._afterLayout(); this.events.emit('change'); }

  get(uid) { return this.list.find((x) => x.uid === uid); }

  /** Stop timers before the chart is removed (no chart calls: it is about to go). */
  _vis(color) { const s = this.pane.settings.get(); return visibleColor(color, s.bg, s.text); }

  /** Theme / background changed: re-check line colours against the new background. */
  _recolor() {
    for (const I of this.list) {
      const def = IND[I.id];
      for (const p of def.plots || []) {
        const s = I.series?.[p.id], ps = I.styles.plots[p.id];
        if (s && ps && !def.pointColor) s.applyOptions({ color: this._vis(ps.color) });
      }
    }
    this.renderLegendValues();
  }

  dispose() {
    this._offSettings?.();
    clearTimeout(this._liveTimer); this._liveTimer = null; this._disposed = true;
    this.list.forEach((I) => I.vp && clearInterval(I.vp._tickTimer));
  }
  paneOf(I) { const s = Object.values(I.series)[0]; return s ? s.getPane().paneIndex() : 0; }

  /** Re-apply inputs/styles after the settings dialog changes them (rebuilds series and levels). */
  update(I) {
    const paneIdx = this.paneOf(I);
    // build the new series before removing the old ones, so a pane holding only this indicator
    // never becomes empty (the chart would delete it and the indicator would land elsewhere)
    const old = { series: I.series, prims: I.prims, vp: I.vp };
      I.vp = null;
    I.series = {}; I.prims = []; I.priceLines = [];
    this._build(I, paneIdx);
    this._teardown({ ...old, legendEl: I.legendEl, data: {} });
    I.legendEl = null;
    I.data = {};
    this._compute(I, this._bars(), true);
    this._afterLayout();
    this.events.emit('change');
  }

  setHidden(I, hidden) { I.hidden = hidden; this.update(I); }

  moveTo(I, target) {
    const n = this.pane.chart.panes().length;
    const idx = target === 'new' ? n : target;
    if (IND[I.id].scale) {                     // own price scale on the price pane: rebuild in the target pane
      const old = { series: I.series, prims: I.prims, vp: I.vp };
      I.vp = null;
      I.series = {}; I.prims = []; I.priceLines = [];
      this._build(I, idx);
      this._teardown({ ...old, legendEl: I.legendEl });
      I.legendEl = null; I.data = {};
      this._compute(I, this._bars(), true);
      this._afterLayout();
      this.events.emit('change');
      return;
    }
    Object.values(I.series).forEach((s) => s.moveToPane(idx));
    this._afterLayout();
    this.events.emit('change');
  }

  state() {
    return this.list.map((I) => ({ id: I.id, inputs: I.inputs, styles: I.styles, hidden: I.hidden, pane: this.paneOf(I) }));
  }

  load(arr) {
    this.clear();
    for (const s of arr || []) {
      if (!IND[s.id]) continue;
      try { this.add(s.id, s); } catch (e) { console.error(`indicator ${s.id} could not be restored`, e); }
    }
  }

  // ── series ────────────────────────────────────────────────────────────────
  _priceFormat(I) {
    const def = IND[I.id];
    if (def.volFormat) return { type: 'volume' };
    const prec = def.precision ?? decimalsOf(this.pane.inst?.tick ?? 0.05);
    return { type: 'price', precision: prec, minMove: 1 / 10 ** prec };
  }

  _build(I, paneIdx) {
    const def = IND[I.id], st = I.styles, chart = this.pane.chart;
    if (def.primitive) {                       // volume profiles: drawn straight onto the price pane
      I.vp = new VPPrimitive(this, I);
      this.pane.attachPrimitive(I.vp);
      return;
    }
    const pf = this._priceFormat(I);
    let idx = paneIdx;
    const scaleId = def.scale && idx === 0 ? def.scale.id : 'right';
    for (const p of def.plots) {
      const ps = st.plots[p.id];
      const vis = !I.hidden && ps.visible;
      let s;
      if (p.kind === 'hist') {
        s = chart.addSeries(HistogramSeries, { color: this._vis(ps.color), priceFormat: pf, priceLineVisible: false, lastValueVisible: vis && !def.scale, visible: vis, priceScaleId: scaleId }, idx);
      } else {
        s = chart.addSeries(LineSeries, {
          color: this._vis(ps.color), lineWidth: ps.width, lineStyle: ps.dash || 0, priceFormat: pf,
          priceLineVisible: false, lastValueVisible: vis, crosshairMarkerVisible: p.kind !== 'dots', visible: vis,
          lineVisible: p.kind !== 'dots', pointMarkersVisible: p.kind === 'dots', pointMarkersRadius: p.kind === 'dots' ? Math.max(1, ps.width) : undefined,
          lineType: p.kind === 'step' ? 1 : 0, priceScaleId: scaleId,
        }, idx);
      }
      idx = s.getPane().paneIndex();           // a new pane gets its real index once created
      I.series[p.id] = s;
    }
    if (scaleId !== 'right') chart.priceScale(scaleId, idx).applyOptions({ scaleMargins: { top: def.scale.top, bottom: def.scale.bottom }, visible: false });
    const first = Object.values(I.series)[0];
    // levels (70 / 30 …) as price lines; keep them inside the autoscale range
    for (const l of def.levels || []) {
      const ls = st.levels[l.id];
      if (!ls.visible || I.hidden) continue;
      I.priceLines.push(first.createPriceLine({ price: ls.value, color: ls.color, lineWidth: 1, lineStyle: ls.dash ?? 2, axisLabelVisible: false, title: '' }));
    }
    const lv = (def.levels || []).map((l) => st.levels[l.id]).filter((x) => x.visible).map((x) => x.value);
    if (lv.length || def.range) {
      const lo = Math.min(...lv, ...(def.range ? [def.range[0]] : [])), hi = Math.max(...lv, ...(def.range ? [def.range[1]] : []));
      first.applyOptions({ autoscaleInfoProvider: (orig) => {
        const r = orig();
        if (!r || !r.priceRange) return { priceRange: { minValue: lo, maxValue: hi } };
        return { ...r, priceRange: { minValue: Math.min(r.priceRange.minValue, lo), maxValue: Math.max(r.priceRange.maxValue, hi) } };
      } });
    }
    if (def.fills?.length) {
      const prim = new FillPrimitive(this, I);
      first.attachPrimitive(prim);
      I.prims.push([first, prim]);
    }
  }

  _teardown(I) {
    const chart = this.pane.chart;
    if (I.vp) { this.pane.detachPrimitive(I.vp); I.vp = null; }
    I.prims.forEach(([s, p]) => { try { s.detachPrimitive(p); } catch { /* gone */ } });
    Object.values(I.series).forEach((s) => { try { chart.removeSeries(s); } catch { /* gone */ } });
    I.series = {}; I.prims = []; I.priceLines = []; I.data = {};
    I.legendEl?.remove(); I.legendEl = null;
  }

  _applyFormats(I) { const pf = this._priceFormat(I); Object.values(I.series).forEach((s) => s.applyOptions({ priceFormat: pf })); }

  /** Remove sub-panes left empty, size panes, re-place legends. */
  _afterLayout() {
    const chart = this.pane.chart;
    for (let i = chart.panes().length - 1; i > 0; i--) if (!chart.panes()[i].getSeries().length) chart.removePane(i);
    const panes = chart.panes();
    if (panes.length > 1) {
      panes[0].setStretchFactor(Math.max(2, panes.length));
      for (let i = 1; i < panes.length; i++) panes[i].setStretchFactor(1);
    }
    this.renderLegend();
    this.placeLegends();
    requestAnimationFrame(() => this.placeLegends());
    setTimeout(() => this.placeLegends(), 60);          // after the chart re-lays out its panes
  }

  // ── data ──────────────────────────────────────────────────────────────────
  _bars() {
    const p = this.pane;
    const B = { t: [], o: [], h: [], l: [], c: [], v: [] };
    if (p.type === 'heikin' || isBrickType(p.type)) {
      const brick = isBrickType(p.type);
      for (const pt of p.points) {
        B.t.push(pt.time); B.o.push(pt.open); B.h.push(pt.high); B.l.push(pt.low); B.c.push(pt.close);
        B.v.push(brick ? 0 : (p.barAt(pt.time)?.[5] || 0));
      }
    } else {
      for (const b of p.bars) { B.t.push(b[0]); B.o.push(b[1]); B.h.push(b[2]); B.l.push(b[3]); B.c.push(b[4]); B.v.push(b[5]); }
    }
    B.hasVolume = B.v.some((x) => x > 0);
    return B;
  }

  recompute(full = true) {
    if (!this.list.length) return;
    const B = this._bars();
    this.list.forEach((I) => { try { this._compute(I, B, full); } catch (e) { console.error(`indicator ${I.id} failed`, e); } });
    this.renderLegendValues();
  }

  _scheduleLive() {
    if (document.hidden) {                 // background tab: no indicator work; catch up when shown
      if (!this._staleHidden) {
        this._staleHidden = true;
        document.addEventListener('visibilitychange', () => { this._staleHidden = false; if (!this._disposed) this.recompute(false); }, { once: true });
      }
      return;
    }
    if (this._liveTimer) return;
    this._liveTimer = setTimeout(() => { this._liveTimer = null; this.recompute(false); }, LIVE_MS);
  }

  _compute(I, B, full) {
    const def = IND[I.id];
    I.noVolume = def.needsVolume && !B.hasVolume;
    I.tIndex = new Map(B.t.map((t, i) => [t, i]));
    if (def.primitive) { I.out = {}; I.vp?.invalidate(); return; }
    I.out = I.noVolume || !B.t.length ? {} : def.calc(B, I.inputs);
    const shift = def.shift ? def.shift(I.inputs) : {};
    const maxShift = Math.max(0, ...Object.values(shift));
    const fut = maxShift && B.t.length ? futureTimes(B.t[B.t.length - 1], maxShift, this.pane.tf, this.pane.inst?.exchange) : [];
    const times = B.t.concat(fut);
    for (const p of def.plots) {
      const vals = I.out[p.id];
      const s = I.series[p.id];
      if (!s) continue;
      const k = shift[p.id] || 0;
      const data = [];
      const n = B.t.length;
      // every plot of an indicator gets a point (value or blank) for every bar and future slot,
      // so fills can pair points by index
      for (let j = 0; j < times.length; j++) {
        const i = j - k;
        const v = vals && i >= 0 && i < n ? vals[i] : NaN;
        if (!fin(v)) { data.push({ time: times[j] }); continue; }
        const pt = { time: times[j], value: v };
        if (def.pointColor) { const c = def.pointColor(p.id, i, I.out, I.styles); if (c) pt.color = c; }
        data.push(pt);
      }
      if (p.kind !== 'hist') {
        // the chart joins a line across blank points; a point's colour paints the segment that
        // starts at it, so make the segment leaving the last point before each gap invisible
        let nextReal = false;
        for (let j = data.length - 1; j >= 0; j--) {
          const real = data[j].value !== undefined;
          if (real && nextReal && j + 1 < data.length && data[j + 1].value === undefined) data[j].color = 'rgba(0,0,0,0)';
          if (real) nextReal = true;
        }
      }
      const prev = I.data[p.id];
      I.data[p.id] = data;
      const sameShape = !full && prev && prev.length === data.length && prev[0]?.time === data[0]?.time && k >= 0;
      if (sameShape) {
        // only the newest bar can have changed: update the last real point (and any later blanks)
        const last = n - 1 + k;
        if (last >= 0 && last < data.length) {
          if (last === data.length - 1) s.update(data[last]);
          else s.setData(data);
        }
      } else s.setData(data);
    }
    I.prims.forEach(([, p]) => p.requestUpdate?.());
  }

  // ── legend ────────────────────────────────────────────────────────────────
  renderLegend() {
    this.legendMain.innerHTML = '';
    this._subLegends?.forEach((x) => x.remove());
    this._subLegends = [];
    const byPane = new Map();
    for (const I of this.list) {
      const pi = this.paneOf(I);
      if (!byPane.has(pi)) byPane.set(pi, []);
      byPane.get(pi).push(I);
    }
    for (const [pi, arr] of byPane) {
      let host = this.legendMain;
      if (pi > 0) {
        host = el('div', 'pane-legend sub-legend');
        host.dataset.pane = pi;
        this.pane.root.append(host);
        this._subLegends.push(host);
      }
      arr.forEach((I) => host.append(this._legendRow(I)));
    }
    this.renderLegendValues();
  }

  placeLegends() {
    const rootTop = this.pane.root.getBoundingClientRect().top;
    const panes = this.pane.chart.panes();
    for (const h of this._subLegends || []) {
      const node = panes[+h.dataset.pane]?.getHTMLElement();      // null until the chart lays the pane out
      if (!node) { h.style.display = 'none'; continue; }
      h.style.display = '';
      h.style.top = `${node.getBoundingClientRect().top - rootTop + 4}px`;
    }
  }

  _legendRow(I) {
    const def = IND[I.id];
    const row = el('div', `li-row${I.hidden ? ' off' : ''}`);
    row.innerHTML = `<span class="li-title">${esc(titleOf(def, I.inputs))}</span><span class="li-vals"></span><span class="li-btns"></span>`;
    const btns = row.querySelector('.li-btns');
    const mk = (icon, title, fn) => { const b = el('button', 'li-btn'); b.innerHTML = DRAW_ICONS[icon] || icon; b.title = title; b.onclick = (e) => { e.stopPropagation(); fn(e); }; btns.append(b); };
    mk(I.hidden ? 'eyeoff' : 'eye', I.hidden ? 'Show' : 'Hide', () => this.setHidden(I, !I.hidden));
    mk('gear', 'Settings', () => this.events.emit('settings', I));
    mk('trash', 'Remove', () => this.remove(I.uid));
    mk('<svg viewBox="0 0 18 18" width="18" height="18"><circle cx="4" cy="9" r="1.4" fill="currentColor"/><circle cx="9" cy="9" r="1.4" fill="currentColor"/><circle cx="14" cy="9" r="1.4" fill="currentColor"/></svg>', 'More', (e) => this._moreMenu(I, e.currentTarget));
    row.querySelector('.li-title').ondblclick = () => this.events.emit('settings', I);
    I.legendEl = row;
    return row;
  }

  _moreMenu(I, anchor) {
    const pi = this.paneOf(I), n = this.pane.chart.panes().length;
    const items = [];
    if (IND[I.id].primitive) {
      popMenu(anchor, [{ label: 'Settings…', value: 'settings' }, { label: 'Save as default for new', value: 'default' }, { sep: true }, { label: 'Remove', value: 'remove' }], (v) => {
        if (v === 'settings') this.events.emit('settings', I); else if (v === 'default') this.events.emit('save-default', I); else this.remove(I.uid);
      });
      return;
    }
    if (pi !== 0) items.push({ label: 'Move to price chart', value: 'main' });
    if (pi > 1) items.push({ label: 'Move to pane above', value: 'up' });
    if (pi > 0 && pi < n - 1) items.push({ label: 'Move to pane below', value: 'down' });
    const alone = this.list.filter((x) => this.paneOf(x) === pi).length === 1 && Object.keys(I.series).length && pi > 0;
    if (!alone) items.push({ label: 'Move to new pane below', value: 'new' });
    items.push({ sep: true }, { label: 'Settings…', value: 'settings' }, { label: 'Save as default for new', value: 'default' },
      { label: 'Duplicate', value: 'dup' }, { sep: true }, { label: 'Remove', value: 'remove' });
    popMenu(anchor, items, (v) => {
      if (v === 'main') this.moveTo(I, 0);
      else if (v === 'up') this.moveTo(I, pi - 1);
      else if (v === 'down') this.moveTo(I, pi + 1);
      else if (v === 'new') this.moveTo(I, 'new');
      else if (v === 'settings') this.events.emit('settings', I);
      else if (v === 'default') this.events.emit('save-default', I);
      else if (v === 'dup') this.add(I.id, { inputs: { ...I.inputs }, styles: JSON.parse(JSON.stringify(I.styles)), pane: IND[I.id].overlay ? pi : this.pane.chart.panes().length });
      else if (v === 'remove') this.remove(I.uid);
    });
  }

  renderLegendValues() {
    for (const I of this.list) {
      const box = I.legendEl?.querySelector('.li-vals');
      if (!box) continue;
      const def = IND[I.id];
      if (I.noVolume) { box.innerHTML = '<span class="li-note">no volume data for this symbol</span>'; continue; }
      if (I.hidden) { box.innerHTML = ''; continue; }
      if (def.primitive) {
        const S = I.vp?.summary, f = (v) => fmtNum(v, decimalsOf(this.pane.inst?.tick ?? 0.05));
        const src = S?.fromTicks ? 'estimated from live ticks' : sourceNote(this.pane);
        box.innerHTML = S ? `<span style="color:${esc(I.styles.plots.poc.color)}" title="Point of control">POC ${f(S.poc)}</span>` +
          `<span style="color:${esc(I.styles.plots.va.color)}" title="Value area high / low (${I.inputs.vaPct}% of volume)">VAH ${f(S.vah)} VAL ${f(S.val)}</span>` +
          `<span class="li-src" title="No Indian broker API gives trade-by-trade data, so this profile spreads each candle's volume evenly over its high–low range. It is an estimate, not exchange volume-at-price.">${esc(src)}${I.vp?.tickNote && I.inputs.source === 'ticks' ? ` · ${esc(I.vp.tickNote)}` : ''}</span>`
          : `<span class="li-note">${isBrickType(this.pane.type) ? 'not available on Renko / Line break' : ''}</span>`;
        continue;
      }
      const n = I.tIndex ? I.tIndex.size : 0;
      let i = this._hoverTime !== null && this._hoverTime !== undefined ? I.tIndex?.get(this._hoverTime) : n - 1;
      const shift = def.shift ? def.shift(I.inputs) : {};
      const fmt = (v) => (def.volFormat ? fmtVol(v) : fmtNum(v, def.precision ?? decimalsOf(this.pane.inst?.tick ?? 0.05)));
      const parts = [];
      for (const p of def.plots) {
        const ps = I.styles.plots[p.id];
        if (!ps.visible || !I.out?.[p.id]) continue;
        const vals = I.out[p.id];
        let v = NaN;
        if (i !== undefined && i !== null) {
          const src = i - (shift[p.id] || 0);       // value drawn at this bar's time
          v = src >= 0 && src < vals.length ? vals[src] : NaN;
        }
        if (def.id === 'supertrend' && !fin(v)) continue;
        let color = this._vis(ps.color);
        if (def.pointColor && fin(v)) color = def.pointColor(p.id, i - (shift[p.id] || 0), I.out, I.styles) || color;
        parts.push(`<span style="color:${esc(color)}">${fin(v) ? fmt(v) : '∅'}</span>`);
      }
      box.innerHTML = parts.join('');
    }
  }
}

function mergeStyles(base, ...over) {
  const out = JSON.parse(JSON.stringify(base));
  for (const o of over) {
    if (!o) continue;
    for (const k of ['plots', 'levels', 'fills']) for (const [id, v] of Object.entries(o[k] || {})) if (out[k][id]) Object.assign(out[k][id], v);
  }
  return out;
}
