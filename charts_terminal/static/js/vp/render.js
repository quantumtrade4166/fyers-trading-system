// Volume Profile rendering: one painter shared by the visible-range / session profiles (chart
// overlays managed like indicators) and the fixed-range drawing tool.
import { profileOf, rowGrid, summarize, profileFromBars, profileFromTicks, periods, developing, rangeHL } from './calc.js';
import { isBrickType } from '../chart/types.js';
import { withAlpha } from '../draw/geom.js';
import { api } from '../core/api.js';
import { stream } from '../core/stream.js';

export const VP_COLORS = { up: '#089981', dn: '#f23645', poc: '#f23645', va: '#2962ff', dev: '#ff9800' };

/** Paint one profile.
 *  o: { y(price)->px, x0, x1 (the time span it belongs to), width px, placement 'left'|'right',
 *       colors {up, dn, poc, va}, opacity 0..1, volMode 'up/down'|'total', showPoc, showVA, linesX0, linesX1 } */
export function paintProfile(ctx, S, o) {
  if (!S || !(S.max > 0)) return;
  const g = S.grid, W = Math.max(2, o.width);
  const anchor = o.placement === 'right' ? o.x1 : o.x0, dir = o.placement === 'right' ? -1 : 1;
  for (let r = 0; r < g.n; r++) {
    const tot = S.tot[r];
    if (!(tot > 0)) continue;
    const yTop = o.y(g.lo + (r + 1) * g.step), yBot = o.y(g.lo + r * g.step);
    if (yTop === null || yBot === null) continue;
    let top = Math.min(yTop, yBot), h = Math.abs(yBot - yTop);
    if (h > 4) { top += 0.5; h -= 1; }
    h = Math.max(h, 1);
    const inVA = r >= S.vaLo && r <= S.vaHi;
    const a = inVA ? o.opacity : o.opacity * 0.45;
    const len = (tot / S.max) * W;
    if (o.volMode === 'total') {
      ctx.fillStyle = withAlpha(o.colors.va, a);
      fillBar(ctx, anchor, dir, 0, len, top, h);
    } else {
      const lu = (S.up[r] / tot) * len;
      ctx.fillStyle = withAlpha(o.colors.up, a); fillBar(ctx, anchor, dir, 0, lu, top, h);
      ctx.fillStyle = withAlpha(o.colors.dn, a); fillBar(ctx, anchor, dir, lu, len - lu, top, h);
    }
  }
  const lx0 = o.linesX0 ?? o.x0, lx1 = o.linesX1 ?? o.x1;
  const hline = (p, color, w, dash) => {
    const y = o.y(p);
    if (y === null) return;
    ctx.strokeStyle = color; ctx.lineWidth = w; ctx.setLineDash(dash);
    ctx.beginPath(); ctx.moveTo(lx0, Math.round(y) + 0.5); ctx.lineTo(lx1, Math.round(y) + 0.5); ctx.stroke();
  };
  if (o.showVA) { hline(S.vah, o.colors.va, 1, [4, 3]); hline(S.val, o.colors.va, 1, [4, 3]); }
  if (o.showPoc) hline(S.poc, o.colors.poc, 1.5, []);
  ctx.setLineDash([]);
}

function fillBar(ctx, anchor, dir, from, len, top, h) {
  if (len <= 0) return;
  const x = dir > 0 ? anchor + from : anchor - from - len;
  ctx.fillRect(x, top, len, h);
}

/** Bars of a chart as arrays (real OHLCV; never Heikin-Ashi or bricks). */
export function barsOf(pane) {
  const B = { t: [], o: [], h: [], l: [], c: [], v: [] };
  for (const b of pane.bars) { B.t.push(b[0]); B.o.push(b[1]); B.h.push(b[2]); B.l.push(b[3]); B.c.push(b[4]); B.v.push(b[5]); }
  return B;
}

export function sourceNote(pane) {
  return `estimated from ${pane.tf ? labelTf(pane.tf) : ''} candles`;
}
function labelTf(tf) { return tf.kind === 'm' ? (tf.n % 60 ? `${tf.n}m` : `${tf.n / 60}h`) : tf.kind === 's' ? `${tf.n}s` : tf.n === 1 ? tf.kind : `${tf.n}${tf.kind}`; }

/** Chart overlay for the VRVP / SVP "indicators". */
export class VPPrimitive {
  constructor(mgr, I) {
    this.mgr = mgr; this.pane = mgr.pane; this.I = I;
    this.cache = new Map();
    this.summary = null;
    this.ticks = null; this.tickNote = '';
    this._views = [{ zOrder: () => 'normal', renderer: () => ({ draw: (target) => target.useMediaCoordinateSpace(({ context, mediaSize }) => this.draw(context, mediaSize)) }) }];
    if (I.id === 'svp' && I.inputs.source === 'ticks') this._startTicks();
  }
  attached({ requestUpdate }) { this.requestUpdate = requestUpdate; }
  detached() { this.requestUpdate = null; clearInterval(this._tickTimer); }
  updateAllViews() {}
  paneViews() { return this._views; }
  invalidate() { this.cache.clear(); this.requestUpdate?.(); }

  /** Live-tick volume-at-price for today's session, when this terminal has watched the symbol since the open. */
  _startTicks() {
    const poll = async () => {
      const tok = this.pane.inst?.token;
      if (!tok || !stream.status.live?.bus) { this.ticks = null; this.tickNote = 'live feed not connected'; return; }
      try {
        const r = await api.vap(tok);
        this.ticks = r.rows?.length ? r : null;
        this.tickNote = this.ticks ? '' : 'no live ticks recorded yet';
        this.invalidate();
      } catch { this.ticks = null; }
    };
    poll();
    this._tickTimer = setInterval(poll, 5000);
  }

  _bars() {
    const p = this.pane;
    if (isBrickType(p.type)) return null;
    const key = `${p.bars.length}|${p.bars[0]?.[0]}|${p.bars.at(-1)?.[4]}|${p.bars.at(-1)?.[5]}`;
    if (this._bkey !== key) { this._bkey = key; this._B = barsOf(p); this.cache.clear(); }
    return this._B;
  }

  _opts() {
    const p = this.I.inputs, st = this.I.styles.plots;
    return {
      grid: { mode: p.rowMode, size: p.rows, tick: this.pane.inst?.tick || 0.05 }, pct: p.vaPct / 100,
      paint: { colors: { up: st.up.color, dn: st.dn.color, poc: st.poc.color, va: st.va.color }, opacity: p.opacity / 100,
        volMode: p.volume, showPoc: st.poc.visible, showVA: st.va.visible, placement: p.placement },
    };
  }

  draw(ctx, size) {
    const before = this.summary;
    this._draw(ctx, size);
    if (this.summary !== before && !this._legendQueued) {
      this._legendQueued = true;
      setTimeout(() => { this._legendQueued = false; this.mgr.renderLegendValues(); }, 0);
    }
  }

  _draw(ctx, size) {
    const I = this.I;
    this.summary = null;
    if (I.hidden || I.noVolume) return;
    const B = this._bars();
    if (!B || !B.t.length) return;
    const ts = this.pane.chart.timeScale(), s = this.pane.series;
    const y = (pr) => s.priceToCoordinate(pr);
    const O = this._opts();
    const r = ts.getVisibleLogicalRange();
    if (!r) return;
    const n = B.t.length;
    const i0 = Math.max(0, Math.ceil(r.from)), i1 = Math.min(n - 1, Math.floor(r.to));
    if (i1 < i0) return;
    if (I.id === 'vrvp') {
      const key = `${i0}|${i1}`;
      let S = this.cache.get(key);
      if (!S) { S = profileOf(B, i0, i1, { ...O.grid, pct: O.pct }); this.cache.clear(); this.cache.set(key, S); }
      this.summary = S;
      paintProfile(ctx, S, { ...O.paint, y, x0: 0, x1: size.width, width: size.width * I.inputs.widthPct / 100, linesX0: 0, linesX1: size.width });
      return;
    }
    // session / periodic profiles
    const bs = ts.options().barSpacing;
    const per = periods(B.t, I.inputs.period);
    let last = null;
    for (const [a, b] of per) {
      if (b < i0 || a > i1) continue;
      const isLast = b === n - 1;
      const key = `${a}|${b}${isLast ? `|${B.c[b]}|${B.v[b]}` : ''}`;
      let S = this.cache.get(key);
      if (!S) {
        S = this._periodProfile(B, a, b, O, isLast);
        if (S && I.inputs.developing) S.dev = developing(B, a, b, S.grid, O.pct);
        this.cache.set(key, S);
      }
      if (!S) continue;
      const x0 = ts.logicalToCoordinate(a) - bs / 2, x1 = ts.logicalToCoordinate(b) + bs / 2;
      paintProfile(ctx, S, { ...O.paint, y, x0, x1, width: (x1 - x0) * I.inputs.widthPct / 100 });
      if (S.dev) this._paintDev(ctx, S.dev, a, ts, y, O);
      last = S;
    }
    this.summary = last;
  }

  _periodProfile(B, a, b, O, isLast) {
    const I = this.I;
    let [lo, hi] = rangeHL(B, a, b);
    const today = Math.floor((Date.now() / 1000 + 19800) / 86400);
    const useTicks = I.inputs.source === 'ticks' && isLast && I.inputs.period === 'session' && this.ticks
      && Math.floor(B.t[a] / 86400) === today;
    if (useTicks) {
      // ticks only count when the terminal watched from (close to) the session open
      const since = this.ticks.since ?? Infinity;
      if (since > B.t[a] + 120) { this.tickNote = 'ticks only since the terminal started watching — using candles'; }
      else {
        for (const [p] of this.ticks.rows) { if (p < lo) lo = p; if (p > hi) hi = p; }
        const g = rowGrid(lo, hi, O.grid);
        const S = summarize(g, profileFromTicks(this.ticks.rows, g), O.pct);
        if (S) S.fromTicks = true;
        return S;
      }
    }
    const g = rowGrid(lo, hi, O.grid);
    return g ? summarize(g, profileFromBars(B, a, b, g), O.pct) : null;
  }

  _paintDev(ctx, dev, a, ts, y, O) {
    const st = this.I.styles.plots;
    const line = (arr, color) => {
      ctx.strokeStyle = color; ctx.lineWidth = 1; ctx.setLineDash([]);
      ctx.beginPath();
      let started = false, px = null;
      for (let k = 0; k < arr.length; k++) {
        const x = ts.logicalToCoordinate(a + k), yy = y(arr[k]);
        if (x === null || yy === null || !Number.isFinite(arr[k])) { started = false; continue; }
        if (!started) { ctx.moveTo(x, yy); started = true; } else { ctx.lineTo(x, y(arr[k - 1])); ctx.lineTo(x, yy); }
        px = x;
      }
      if (px !== null) ctx.stroke();
    };
    if (st.dev?.visible) { line(dev.vah, withAlpha(st.dev.color, 0.8)); line(dev.val, withAlpha(st.dev.color, 0.8)); }
    if (st.devpoc?.visible) line(dev.poc, st.devpoc.color);
  }
}
