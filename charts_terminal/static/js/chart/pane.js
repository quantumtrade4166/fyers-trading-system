// ChartPane — one interactive chart: data loading (history + lazy older pages + live ticks),
// chart types, volume, legend, range presets and price-scale modes.
// Other modules (drawings, indicators, volume profile, layouts) attach through the public
// members: chart, series, bars, inst, tf, events.

import {
  createChart, CandlestickSeries, BarSeries, LineSeries, AreaSeries, BaselineSeries, HistogramSeries,
  CrosshairMode, PriceScaleMode, LineType, ColorType, createTextWatermark,
} from '../../vendor/lightweight-charts.standalone.production.mjs';
import { api } from '../core/api.js';
import { stream } from '../core/stream.js';
import { parseTf, bucket, inSession, tfSeconds, tfLabel, fmtTime, nowChartTime, barCloseIn, fmtCountdown } from '../core/tf.js';
import { buildData, lastPoint, seriesKind, isBrickType } from './types.js';
import { Emitter, el, fmtNum, fmtVol, decimalsOf, toast } from '../core/util.js';
import { SessionBreaks } from './sessionbreaks.js';

const KIND_DEF = { Candlestick: CandlestickSeries, Bar: BarSeries, Line: LineSeries, Area: AreaSeries,
  Baseline: BaselineSeries };

export const RANGE_PRESETS = [
  { id: '1D', tf: '1', days: 1 }, { id: '5D', tf: '5', days: 5 }, { id: '1M', tf: '30', days: 31 },
  { id: '3M', tf: '60', days: 92 }, { id: '6M', tf: '120', days: 183 }, { id: 'YTD', tf: 'D', ytd: true },
  { id: '1Y', tf: 'D', days: 366 }, { id: '5Y', tf: 'W', days: 1827 }, { id: 'All', tf: 'M', all: true },
];

export class ChartPane {
  constructor(host, { settings, id = 'c0' } = {}) {
    this.id = id;
    this.settings = settings;
    this.events = new Emitter();
    this.inst = null;
    this.tf = parseTf('5');
    this.type = 'candles';
    this.bars = [];
    this.index = new Map();          // time -> bar index
    this.points = [];                // what the main series currently draws
    this.source = '';
    this.note = '';
    this.complete = false;
    this.loading = false;
    this.loadingOlder = false;
    this.pendingTicks = [];
    this._unsubTicks = null;
    this._gen = 0;                   // load generation (drops stale responses)
    this._rebuildQueued = false;
    this.scaleMode = 'normal';
    this.autoScale = true;

    this.root = el('div', 'pane');
    this.box = el('div', 'pane-chart');
    this.legendWrap = el('div', 'pane-legend');
    this.legend = el('div', 'lg-main');
    this.legendWrap.append(this.legend);
    this.msg = el('div', 'pane-msg');
    this.badge = el('div', 'pane-badge');
    this.bottom = el('div', 'pane-bottom');
    this.root.append(this.box, this.legendWrap, this.badge, this.msg, this.bottom);
    host.append(this.root);

    this.chart = createChart(this.box, this._chartOptions());
    this._spacing = `${this.settings.get().barSpacing}|${this.settings.get().rightOffset}`;
    this.watermark = createTextWatermark(this.chart.panes()[0], { visible: false, lines: [] });
    this.series = null;
    this._makeSeries();
    this.attachPrimitive(this.sessionBreaks = new SessionBreaks(this));
    this._buildBottom();

    this.chart.subscribeCrosshairMove((p) => this._onCrosshair(p));
    this.chart.timeScale().subscribeVisibleLogicalRangeChange((r) => this._onRange(r));
    this.chart.subscribeClick((p) => this.events.emit('click', p));
    this.root.addEventListener('mousedown', () => this.events.emit('activate', this), true);
    this._ro = new ResizeObserver(() => this.events.emit('resize'));
    this._ro.observe(this.box);
  }

  // ── options ───────────────────────────────────────────────────────────────
  _chartOptions() {
    const s = this.settings.get();
    return {
      autoSize: true,
      layout: { background: s.bgType === 'gradient' ? { type: ColorType.VerticalGradient, topColor: s.bg, bottomColor: s.bg2 } : { type: ColorType.Solid, color: s.bg },
        textColor: s.text, fontSize: s.fontSize,
        fontFamily: 'Inter, -apple-system, "Segoe UI", Roboto, sans-serif',
        panes: { separatorColor: s.border, separatorHoverColor: 'rgba(41,98,255,0.35)', enableResize: true },
        attributionLogo: true },
      grid: { vertLines: { color: s.grid, visible: s.gridV, style: s.gridStyle }, horzLines: { color: s.grid, visible: s.gridH, style: s.gridStyle } },
      crosshair: this._crosshairOpts(s),
      rightPriceScale: { borderColor: s.border, scaleMargins: { top: s.scaleTop / 100, bottom: s.scaleBottom / 100 } },
      timeScale: { borderColor: s.border, timeVisible: true, secondsVisible: false,
        rightOffset: s.rightOffset, barSpacing: s.barSpacing, minBarSpacing: 0.3 },
      localization: { timeFormatter: (t) => this._fmtCross(t) },
      handleScale: { axisPressedMouseMove: { time: true, price: true } },
      kineticScroll: { mouse: false, touch: true },
    };
  }

  // cursor modes from the drawing toolbar: cross (full crosshair), dot (no lines, labels only), arrow (off)
  _crosshairOpts(s) {
    const m = this.cursorMode || 'cross';
    const lines = m === 'cross';
    return {
      mode: m === 'arrowcur' ? CrosshairMode.Hidden : s.crosshairMagnet ? CrosshairMode.Magnet : CrosshairMode.Normal,
      vertLine: { color: s.crosshair, style: s.crosshairStyle, labelBackgroundColor: '#2a2e39', visible: lines, labelVisible: true },
      horzLine: { color: s.crosshair, style: s.crosshairStyle, labelBackgroundColor: '#2a2e39', visible: lines, labelVisible: true },
    };
  }

  setCursorMode(mode) {
    this.cursorMode = mode;
    this.chart.applyOptions({ crosshair: this._crosshairOpts(this.settings.get()) });
    this.box.style.cursor = mode === 'arrowcur' ? 'default' : mode === 'dot' ? 'crosshair' : '';
  }

  applySettings() {
    const o = this._chartOptions(), st = this.settings.get();
    // keep the user's zoom unless the spacing settings themselves changed
    if (this._spacing === `${st.barSpacing}|${st.rightOffset}`) { delete o.timeScale.barSpacing; delete o.timeScale.rightOffset; }
    this._spacing = `${st.barSpacing}|${st.rightOffset}`;
    this.chart.applyOptions(o);
    this._updateLegend(null);
    this._styleSeries();
    this._renderAll(false);
    this._updateWatermark();
  }

  _fmtCross(t) {
    const intraday = this.tf.kind === 's' || this.tf.kind === 'm';
    return fmtTime(t, intraday, this.tf.kind === 's');
  }

  _seriesOptions(kind) {
    const s = this.settings.get();
    const dec = decimalsOf(this.inst?.tick ?? 0.05);
    const pf = { type: 'price', precision: dec, minMove: this.inst?.tick || 0.05 };
    const common = { priceFormat: pf, lastValueVisible: s.lastValue, priceLineVisible: s.priceLine,
      priceLineColor: s.text, priceLineStyle: 2 };
    switch (kind) {
      case 'Candlestick': return { ...common, upColor: s.up, downColor: s.down,
        borderUpColor: s.borderUp, borderDownColor: s.borderDown, wickUpColor: s.wickUp,
        wickDownColor: s.wickDown, borderVisible: s.borderVisible, wickVisible: s.wickVisible };
      case 'Bar': return { ...common, upColor: s.up, downColor: s.down, thinBars: false, openVisible: true };
      case 'Line': return { ...common, color: s.line, lineWidth: 2,
        lineType: this.type === 'step' ? LineType.WithSteps : LineType.Simple };
      case 'Area': return { ...common, lineColor: s.line, topColor: 'rgba(41,98,255,0.28)',
        bottomColor: 'rgba(41,98,255,0.02)', lineWidth: 2 };
      case 'Baseline': return { ...common, baseValue: { type: 'price', price: this._baseValue || 0 },
        topLineColor: s.up, topFillColor1: 'rgba(8,153,129,0.28)', topFillColor2: 'rgba(8,153,129,0.05)',
        bottomLineColor: s.down, bottomFillColor1: 'rgba(242,54,69,0.05)', bottomFillColor2: 'rgba(242,54,69,0.28)',
        lineWidth: 2 };
      default: return common;
    }
  }

  _makeSeries() {
    const kind = seriesKind(this.type);
    const prims = this.series ? (this._primitives || []) : [];
    if (this.series) {
      prims.forEach((p) => { try { this.series.detachPrimitive(p); } catch { /* gone */ } });
      this.chart.removeSeries(this.series);
    }
    this.seriesKind = kind;
    this.series = this.chart.addSeries(KIND_DEF[kind], this._seriesOptions(kind), 0);
    prims.forEach((p) => this.series.attachPrimitive(p));
    this._applyScaleMode();
    this.events.emit('series', this.series);
  }

  /** Primitives (drawings, profiles) survive chart-type changes through this. */
  attachPrimitive(p) {
    this._primitives = this._primitives || [];
    this._primitives.push(p);
    this.series.attachPrimitive(p);
  }
  detachPrimitive(p) {
    this._primitives = (this._primitives || []).filter((x) => x !== p);
    try { this.series.detachPrimitive(p); } catch { /* already detached */ }
  }

  _styleSeries() {
    this.series.applyOptions(this._seriesOptions(this.seriesKind));
  }

  // ── symbol / timeframe / type ─────────────────────────────────────────────
  async setSymbol(inst, { keepRange = false } = {}) {
    if (!inst) return;
    if (this.inst && this.inst.token === inst.token) return;
    this.inst = inst;
    this._subscribe();
    this._styleSeries();
    this._updateWatermark();
    this.events.emit('symbol', inst);
    await this.load({ keepRange });
  }

  async setTf(text, opts = {}) {
    const tf = parseTf(text);
    if (tf.text === this.tf.text && !opts.force) return;
    this.tf = tf;
    this.chart.applyOptions({ timeScale: { secondsVisible: tf.kind === 's' } });
    this._updateWatermark();
    this.events.emit('tf', tf);
    await this.load(opts);
  }

  setType(type) {
    if (type === this.type) return;
    const kindChanged = seriesKind(type) !== this.seriesKind;
    this.type = type;
    if (kindChanged) this._makeSeries(); else this._styleSeries();
    this._renderAll(false);
    this._styleSeries();
    this.events.emit('type', type);
  }

  _subscribe() {
    if (this._unsubTicks) this._unsubTicks();
    const tok = this.inst.token;
    this._unsubTicks = stream.onTicks(tok, (ticks, q) => this._onTicks(ticks, q));
  }

  // ── loading ───────────────────────────────────────────────────────────────
  async load({ keepRange = false, count } = {}) {
    if (!this.inst) return;
    const gen = ++this._gen;
    const vr = keepRange ? this.chart.timeScale().getVisibleRange() : null;
    this.loading = true;
    this.pendingTicks = [];
    this._showMsg('Loading…');
    try {
      const r = await api.bars(this.inst.token, this.tf.text, null, count || this._pageSize());
      if (gen !== this._gen) return;
      this.bars = r.bars;
      this.source = r.source;
      this.note = r.note || '';
      this.complete = r.complete;
      this._reindex();
      this._applyPending((r.source.startsWith('local') || r.source === 'kite-cache' || r.source === 'nse-eod') ? 0 : r.as_of || 0);
      this._hideMsg();
      if (!this.bars.length) this._showMsg(r.note || 'No data for this symbol and timeframe.');
      this._renderAll(true);
      if (vr) { try { this.chart.timeScale().setVisibleRange(vr); } catch { /* out of range */ } }
      else this.resetView();
    } catch (e) {
      if (gen !== this._gen) return;
      this.bars = [];
      this._reindex();
      this._renderAll(true);
      this.source = 'error';
      this.note = e.message;
      // intraday needs Kite but daily candles exist offline: show daily instead of an error
      if (/needs Kite/i.test(e.message) && /pick 1D/.test(e.message) && this.tf.kind !== 'D') {
        toast(`${this.inst?.symbol || ''}: intraday candles need Kite (it logs in at 09:00 IST on trading days) — showing daily candles.`, 'info', 7000);
        this.setTf('D');
        return;
      }
      this._showMsg(e.message, true, this._fallbackTfs(e.message));
    } finally {
      if (gen === this._gen) this.loading = false;
      this._updateBadge();
      this.events.emit('data', this);
    }
  }

  _pageSize() {
    const tf = this.tf;
    if (tf.kind === 's') return 3000;
    if (tf.kind === 'm') return tf.n <= 5 ? 1500 : 1000;
    return 800;
  }

  async loadOlder() {
    if (this.loadingOlder || this.complete || !this.bars.length || this.tf.kind === 's') return;
    this.loadingOlder = true;
    const gen = this._gen;
    try {
      const r = await api.bars(this.inst.token, this.tf.text, this.bars[0][0], this._pageSize());
      if (gen !== this._gen) return;
      const older = r.bars.filter((b) => b[0] < this.bars[0][0]);
      this.complete = r.complete || older.length === 0;
      if (older.length) {
        this.bars = older.concat(this.bars);
        this._reindex();
        this._renderAll(false);
        this.events.emit('data', this);
      }
    } catch (e) {
      this.note = `Older data: ${e.message}`;
      this._updateBadge();
    } finally { this.loadingOlder = false; }
  }

  /** Make sure bars back to chart time `t` are loaded (go-to-date, range presets). */
  async ensureFrom(t, maxPages = 12) {
    for (let i = 0; i < maxPages && !this.complete && this.bars.length && this.bars[0][0] > t; i++) {
      await this.loadOlder();
    }
  }

  _reindex() {
    this.index = new Map();
    for (let i = 0; i < this.bars.length; i++) this.index.set(this.bars[i][0], i);
  }

  _hasVolume() { return this.bars.some((b) => b[5] > 0); }

  // ── live ticks ────────────────────────────────────────────────────────────
  _onTicks(ticks, q) {
    if (q) this.lastQuote = q;
    if (this.loading) { this.pendingTicks.push(...ticks); return; }
    if (!this.bars.length && this.tf.kind !== 's') return;
    const changed = this._applyTicks(ticks, q);
    if (changed) this._renderLast(changed === 'new');
    this.events.emit('tick', this);
  }

  /** Ticks that arrived while the history request was in flight. Those older than the server's
   *  answer (as_of) are already inside it — adding them again would double-count their volume. */
  _applyPending(asOf) {
    const fresh = this.pendingTicks.filter((x) => x[0] >= asOf);
    if (fresh.length) this._applyTicks(fresh, this.lastQuote);
    this.pendingTicks = [];
  }

  /** Fold ticks into bars. Returns '' (nothing), 'upd' (last bar changed) or 'new' (bar added). */
  _applyTicks(ticks, q) {
    let res = '';
    const ex = this.inst.exchange;
    const intraday = this.tf.kind === 'm';
    for (const [t, p, dv] of ticks) {
      if (intraday && !inSession(t, ex)) continue;     // pre-open / after-close: no intraday candle
      const b = bucket(t, this.tf, ex);
      const last = this.bars[this.bars.length - 1];
      if (!last || b > last[0]) {
        this.bars.push([b, p, p, p, p, dv, q?.oi || 0]);
        this.index.set(b, this.bars.length - 1);
        res = 'new';
      } else if (b === last[0]) {
        if (p > last[2]) last[2] = p;
        if (p < last[3]) last[3] = p;
        last[4] = p;
        last[5] += dv;
        if (q?.oi) last[6] = q.oi;
        if (!res) res = 'upd';
      }
    }
    return res;
  }

  // ── rendering ─────────────────────────────────────────────────────────────
  _dataOpts() {
    const s = this.settings.get();
    return { up: s.up, down: s.down, renkoBox: s.renkoBox || 0, step: tfSeconds(this.tf),
      tick: this.inst?.tick || 0.05 };
  }

  _renderAll(fresh) {
    const opts = this._dataOpts();
    this.points = buildData(this.type, this.bars, opts);
    this.renkoBox = opts.usedBox;
    if (this.type === 'baseline' && this.bars.length) {
      this._baseValue = this.bars[Math.max(0, this.bars.length - 200)][4];
      this.series.applyOptions(this._seriesOptions('Baseline'));
    }
    this.series.setData(this.points);
    this._updateLegend(null);
    this.events.emit('render', { fresh });
  }

  _renderLast(isNew) {
    if (isBrickType(this.type)) { this._queueRebuild(); return; }
    const opts = this._dataOpts();
    const prev = this.points.length >= 2 ? this.points[this.points.length - (isNew ? 1 : 2)] : null;
    const pt = lastPoint(this.type, this.bars, opts, prev);
    if (!pt) { this._queueRebuild(); return; }
    if (isNew || !this.points.length) this.points.push(pt); else this.points[this.points.length - 1] = pt;
    this.series.update(pt);
    const b = this.bars[this.bars.length - 1];
    if (!this._hover) this._updateLegend(null);
    this.events.emit('render', { live: true, isNew });
  }

  _queueRebuild() {
    if (this._rebuildQueued) return;
    this._rebuildQueued = true;
    requestAnimationFrame(() => { this._rebuildQueued = false; this._renderAll(false); });
  }

  // ── legend / crosshair ────────────────────────────────────────────────────
  _onCrosshair(p) {
    this._hover = !!(p && p.time !== undefined && p.point);
    this._updateLegend(this._hover ? p.time : null);
    this.events.emit('crosshair', p);
  }

  barAt(time) {
    const i = this.index.get(time);
    return i === undefined ? null : this.bars[i];
  }

  _updateLegend(time) {
    const inst = this.inst;
    if (!inst) { this.legend.innerHTML = ''; return; }
    let b = time !== null ? this.barAt(time) : this.bars[this.bars.length - 1];
    let i = b ? this.index.get(b[0]) : -1;
    if (isBrickType(this.type) || this.type === 'heikin') {
      const pt = time !== null ? this.points.find((x) => x.time === time) : this.points[this.points.length - 1];
      if (pt) b = [pt.time, pt.open, pt.high, pt.low, pt.close, b ? b[5] : 0, 0];
    }
    const dec = decimalsOf(inst.tick);
    const s = this.settings.get();
    const live = stream.status.live?.bus && this.lastQuote && (Date.now() / 1000 + 19800 - this.lastQuote.t) < 120;
    const title = `<span class="lg-sym">${esc(inst.symbol)}</span><span class="lg-dot">·</span>` +
      `<span class="lg-tf">${tfLabel(this.tf.text)}</span><span class="lg-dot">·</span>` +
      `<span class="lg-ex">${inst.exchange}</span>` +
      (live ? '<span class="lg-live" title="Live ticks from the Kite tick bus">●</span>' : '');
    let vals = '';
    if (b && (s.legendOHLC || s.legendChange || s.legendVol)) {
      const prevC = i > 0 ? this.bars[i - 1][4] : b[1];
      const ch = b[4] - prevC;
      const cls = ch >= 0 ? 'up' : 'dn';
      const f = (x) => fmtNum(x, dec);
      if (s.legendOHLC) vals = `<span class="lg-k">O</span><span class="${cls}">${f(b[1])}</span>` +
        `<span class="lg-k">H</span><span class="${cls}">${f(b[2])}</span>` +
        `<span class="lg-k">L</span><span class="${cls}">${f(b[3])}</span>` +
        `<span class="lg-k">C</span><span class="${cls}">${f(b[4])}</span>`;
      if (s.legendChange) vals += `<span class="${cls}">${ch >= 0 ? '+' : ''}${f(ch)} (${prevC ? ((ch / prevC) * 100).toFixed(2) : '0.00'}%)</span>`;
      if (s.legendVol && b[5] > 0) vals += `<span class="lg-k">Vol</span><span class="${cls}">${fmtVol(b[5])}</span>`;
      if (b[6] > 0) vals += `<span class="lg-k">OI</span><span>${fmtVol(b[6])}</span>`;
    }
    this.legend.innerHTML = `<div class="lg-row">${title}<span class="lg-vals">${vals}</span></div>` +
      (this.extraLegend || '');
    this.events.emit('legend', { time, bar: b });
  }

  _updateBadge() {
    const src = { kite: 'Kite', 'local-archive': 'Offline archive', 'local-daily': 'Offline daily (bhavcopy)', 'kite-cache': 'Saved Kite data', 'nse-eod': 'NSE end-of-day', 'live-ticks': 'Live ticks', error: 'Error' }[this.source] || '';
    this.badge.className = `pane-badge src-${this.source}`;
    this.badge.textContent = src;
    this.badge.title = this.note || '';
    this.badge.style.display = src ? '' : 'none';
  }

  _updateWatermark() {
    const s = this.settings.get();
    this.watermark.applyOptions({ visible: !!(s.watermark && this.inst), horzAlign: 'center', vertAlign: 'center',
      lines: this.inst ? [{ text: `${this.inst.symbol}, ${tfLabel(this.tf.text)}`, color: s.watermarkColor, fontSize: 44 }] : [] });
  }

  _showMsg(t, err = false, actions = []) {
    this.msg.textContent = '';
    const box = document.createElement('div');
    box.className = 'pm-box';
    box.append(Object.assign(document.createElement('div'), { textContent: t }));
    if (actions.length) {
      const row = document.createElement('div');
      row.className = 'pm-actions';
      for (const [label, tf] of actions) {
        const b = Object.assign(document.createElement('button'), { className: 'btn primary', textContent: label });
        b.onclick = () => this.setTf(tf);
        row.append(b);
      }
      box.append(row);
    }
    this.msg.append(box);
    this.msg.className = `pane-msg show${err ? ' err' : ''}`;
  }

  /** Timeframes that can load when this one cannot (from the server's reason). */
  _fallbackTfs(reason) {
    const out = [];
    const m = /is (\d+)-minute bars; pick a multiple of (\d+)/.exec(reason || '');
    if (m && this.tf.kind === 'm') {
      const base = +m[1], n = Math.max(base, Math.round(this.tf.n / base) * base);
      out.push([`Show ${n}m instead`, String(n)]);
    }
    if (/needs Kite|daily, weekly and monthly charts are available/i.test(reason || '') && this.tf.kind !== 'D') out.push(['Show 1D instead', 'D']);
    return out;
  }
  _hideMsg() { this.msg.className = 'pane-msg'; }

  // ── view controls ─────────────────────────────────────────────────────────
  _onRange(r) {
    if (!r) return;
    if (r.from < 30 && !this.loading) this.loadOlder();
    if (this.type === 'baseline' && this.points.length) {
      const i = Math.max(0, Math.min(this.points.length - 1, Math.round(r.from)));
      const v = this.points[i].value;
      if (v && v !== this._baseValue) {
        this._baseValue = v;
        this.series.applyOptions({ baseValue: { type: 'price', price: v } });
      }
    }
    this.events.emit('range', r);
  }

  resetView() {
    const ts = this.chart.timeScale();
    const s = this.settings.get();
    ts.applyOptions({ barSpacing: s.barSpacing, rightOffset: s.rightOffset });
    ts.scrollToRealTime();
    this.setAutoScale(true);
  }

  fitAll() { this.chart.timeScale().fitContent(); this.setAutoScale(true); }

  setAutoScale(on) {
    this.autoScale = on;
    this.chart.priceScale('right').applyOptions({ autoScale: on });
    this._refreshBottom();
  }

  setScaleMode(mode) {
    this.scaleMode = this.scaleMode === mode ? 'normal' : mode;
    this._applyScaleMode();
    this._refreshBottom();
    this.events.emit('scale', this.scaleMode);
  }

  _applyScaleMode() {
    const m = { normal: PriceScaleMode.Normal, log: PriceScaleMode.Logarithmic,
      percent: PriceScaleMode.Percentage, indexed: PriceScaleMode.IndexedTo100 }[this.scaleMode];
    this.chart.priceScale('right').applyOptions({ mode: m });
  }

  async applyPreset(id) {
    const p = RANGE_PRESETS.find((x) => x.id === id);
    if (!p || !this.inst) return;
    await this.setTf(p.tf);
    if (!this.bars.length) return;
    const last = this.bars[this.bars.length - 1][0];
    let from;
    if (p.all) from = -Infinity;
    else if (p.ytd) from = Date.UTC(new Date(last * 1000).getUTCFullYear(), 0, 1) / 1000;
    else {
      // count back trading days present in the data (1D = the last session, 5D = last 5 sessions)
      if (p.days <= 5) {
        const days = [...new Set(this.bars.map((b) => b[0] - (b[0] % 86400)))];
        from = days[Math.max(0, days.length - p.days)];
      } else from = last - p.days * 86400;
    }
    if (p.all) { while (!this.complete) { const n = this.bars.length; await this.loadOlder(); if (this.bars.length === n) break; } }
    else await this.ensureFrom(from);
    const first = this.bars.findIndex((b) => b[0] >= from);
    const ts = this.chart.timeScale();
    if (first <= 0 && p.all) ts.fitContent();
    else ts.setVisibleLogicalRange({ from: Math.max(0, first), to: this.bars.length - 1 + 3 });
    this.setAutoScale(true);
    this._activePreset = id;
    this._refreshBottom();
  }

  /** Scroll so that chart time t is in view (loads older data if needed). */
  async goTo(t) {
    await this.ensureFrom(t - tfSeconds(this.tf) * 50, 40);
    let i = this.bars.findIndex((b) => b[0] >= t);
    if (i < 0) i = this.bars.length - 1;
    const ts = this.chart.timeScale();
    const r = ts.getVisibleLogicalRange();
    const w = r ? r.to - r.from : 100;
    ts.setVisibleLogicalRange({ from: i - w / 2, to: i + w / 2 });
  }

  _buildBottom() {
    const left = el('div', 'pb-left');
    for (const p of RANGE_PRESETS) {
      const b = el('button', 'pb-btn', p.id);
      b.title = `Show ${p.id} (${tfLabel(p.tf)} bars)`;
      b.onclick = () => this.applyPreset(p.id);
      b.dataset.preset = p.id;
      left.append(b);
    }
    const goto = el('button', 'pb-btn pb-goto', '⤓ Go to');
    goto.title = 'Go to date';
    goto.onclick = () => this.events.emit('goto-request', this);
    left.append(goto);
    const right = el('div', 'pb-right');
    this.clock = el('span', 'pb-clock');
    const mk = (id, label, title) => {
      const b = el('button', 'pb-btn pb-scale', label);
      b.title = title;
      b.dataset.scale = id;
      b.onclick = () => (id === 'auto' ? this.setAutoScale(!this.autoScale) : this.setScaleMode(id));
      return b;
    };
    right.append(this.clock, mk('percent', '%', 'Percent scale'), mk('log', 'log', 'Logarithmic scale'),
      mk('indexed', '100', 'Indexed to 100'), mk('auto', 'auto', 'Auto-fit the price scale'));
    this.bottom.append(left, right);
    this._refreshBottom();
    this.countdown = el('div', 'pane-cd');
    this.countdown.title = 'Time left until this bar closes';
    this.root.append(this.countdown);
    this._clockTimer = setInterval(() => {
      this.clock.textContent = `${fmtTime(nowChartTime(), true, true).slice(4)} IST`;
      this._paintCountdown();
    }, 1000);
  }

  /** Time to the bar's close, under the last-price label on the price scale (like TradingView). */
  _paintCountdown() {
    const c = this.countdown, b = this.bars?.[this.bars.length - 1];
    const left = b && this.series && this.inst ? barCloseIn(this.tf, this.inst.exchange) : null;
    const y = left !== null ? this.series.priceToCoordinate(b[4]) : null;
    const w = this.chart.priceScale('right').width();
    if (left === null || y === null || !w || y < 0 || y > this.box.clientHeight || this.settings.get().lastValue === false) {
      c.hidden = true; return;
    }
    c.hidden = false;
    c.textContent = fmtCountdown(left);
    c.style.width = `${w}px`;
    c.style.left = `${this.box.offsetLeft + this.box.clientWidth - w}px`;
    c.style.top = `${this.box.offsetTop + y + 10}px`;
    c.style.background = b[4] >= b[1] ? this.settings.get().up : this.settings.get().down;
  }

  _refreshBottom() {
    this.bottom.querySelectorAll('.pb-scale').forEach((b) => {
      const id = b.dataset.scale;
      b.classList.toggle('on', id === 'auto' ? this.autoScale : this.scaleMode === id);
    });
    this.bottom.querySelectorAll('[data-preset]').forEach((b) =>
      b.classList.toggle('on', b.dataset.preset === this._activePreset));
  }

  async screenshot() {
    const canvas = this.chart.takeScreenshot();
    const out = document.createElement('canvas');
    out.width = canvas.width; out.height = canvas.height + 28;
    const g = out.getContext('2d');
    const s = this.settings.get();
    g.fillStyle = s.bg; g.fillRect(0, 0, out.width, out.height);
    g.drawImage(canvas, 0, 28);
    g.fillStyle = s.text; g.font = '600 13px Inter, Segoe UI, sans-serif';
    const b = this.bars[this.bars.length - 1];
    g.fillText(`${this.inst?.symbol || ''} · ${tfLabel(this.tf.text)} · ${this.inst?.exchange || ''}` +
      (b ? `   O ${b[1]}  H ${b[2]}  L ${b[3]}  C ${b[4]}` : '') + `   ${fmtTime(nowChartTime())} IST`, 10, 19);
    return out;
  }

  /** Serializable view state for workspaces. */
  state() {
    const r = this.chart.timeScale().getVisibleRange();
    return { token: this.inst?.token, symbol: this.inst?.symbol, exchange: this.inst?.exchange,
      tf: this.tf.text, type: this.type, scaleMode: this.scaleMode, range: r };
  }

  destroy() {
    if (this._unsubTicks) this._unsubTicks();
    clearInterval(this._clockTimer);
    this._ro.disconnect();
    this.events.emit('destroy', this);
    this.chart.remove();
    this.root.remove();
  }
}

function esc(s) { return String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c])); }
