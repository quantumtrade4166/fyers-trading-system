// Indicator catalogue: inputs, plots, levels, fills and the calculation for each indicator.
//   plot.kind: line | hist | dots | step     overlay: drawn on the price pane
//   calc(B, inp) -> { [plotId]: number[] , ... }   B = { t, o, h, l, c, v } arrays
//   shift: { [plotId]: bars }  (positive = drawn into the future)
//   pointColor(plotId, i, out, inp, st) -> colour for one point (histograms, two-colour lines)
import * as C from './calc.js';

const SRC = ['close', 'open', 'high', 'low', 'hl2', 'hlc3', 'ohlc4'];
const MA_TYPES = ['SMA', 'EMA', 'WMA', 'RMA'];
const int = (id, label, def, min = 1, max = 2000) => ({ id, label, type: 'int', def, min, max });
const flt = (id, label, def, min = 0, max = 1000, step = 0.1) => ({ id, label, type: 'float', def, min, max, step });
const src = (def = 'close') => ({ id: 'src', label: 'Source', type: 'select', def, options: SRC });
const sel = (id, label, def, options) => ({ id, label, type: 'select', def, options });
const bool = (id, label, def) => ({ id, label, type: 'bool', def });
const line = (id, title, color, width = 1, extra = {}) => ({ id, title, kind: 'line', color, width, ...extra });
const hl = (id, title, value, color = '#787b86', dash = 2) => ({ id, title, value, color, dash });
const band = (id, title, a, b, color, opacity = 0.1) => ({ id, title, a, b, color, opacity });

function VP_INPUTS({ widthPct, placement, opacity = 45 }) {
  return [
    { ...sel('rowMode', 'Row size', 'rows', ['rows', 'ticks']), noTitle: true },
    int('rows', 'Number of rows / ticks per row', 24, 1, 1000),
    int('vaPct', 'Value area volume %', 70, 1, 100),
    { ...sel('volume', 'Volume', 'up/down', ['up/down', 'total']), noTitle: true },
    { ...int('widthPct', 'Width (% of the box)', widthPct, 2, 100), noTitle: true },
    { ...sel('placement', 'Placement', placement, ['left', 'right']), noTitle: true },
    { ...int('opacity', 'Opacity %', opacity, 5, 100), noTitle: true },
  ];
}
function VP_PLOTS() {
  return [{ id: 'up', title: 'Up volume', kind: 'area', color: '#089981' }, { id: 'dn', title: 'Down volume', kind: 'area', color: '#f23645' },
    line('poc', 'POC', '#f23645'), line('va', 'Value area (VAH / VAL, total colour)', '#2962ff')];
}

export const GROUP_LABELS = { trend: 'Trend', momentum: 'Momentum', volatility: 'Volatility', volume: 'Volume' };

export const INDICATORS = [
  // ── trend ──
  { id: 'sma', name: 'Moving Average Simple', short: 'SMA', group: 'trend', overlay: true, aliases: ['ma', 'moving average'],
    desc: 'Average of the last N closes.',
    inputs: [int('len', 'Length', 9), src()], plots: [line('ma', 'MA', '#2962ff')],
    calc: (B, p) => ({ ma: C.sma(C.source(B, p.src), p.len) }) },
  { id: 'ema', name: 'Moving Average Exponential', short: 'EMA', group: 'trend', overlay: true, aliases: ['exponential'],
    desc: 'Moving average that weights recent prices more.',
    inputs: [int('len', 'Length', 9), src()], plots: [line('ma', 'EMA', '#2962ff')],
    calc: (B, p) => ({ ma: C.ema(C.source(B, p.src), p.len) }) },
  { id: 'wma', name: 'Moving Average Weighted', short: 'WMA', group: 'trend', overlay: true, aliases: ['weighted'],
    desc: 'Linearly weighted moving average.',
    inputs: [int('len', 'Length', 9), src()], plots: [line('ma', 'WMA', '#2962ff')],
    calc: (B, p) => ({ ma: C.wma(C.source(B, p.src), p.len) }) },
  { id: 'vwap', name: 'VWAP', short: 'VWAP', group: 'trend', overlay: true, needsVolume: true, aliases: ['volume weighted average price'],
    desc: 'Volume-weighted average price, reset each session / week / month.',
    inputs: [sel('anchor', 'Anchor period', 'session', ['session', 'week', 'month']), src('hlc3'), { ...flt('mult', 'Bands multiplier (0 = off)', 0, 0, 10, 0.5), noTitle: true }],
    plots: [line('vwap', 'VWAP', '#2962ff', 2), line('up', 'Upper band', '#089981'), line('dn', 'Lower band', '#089981')],
    fills: [band('f', 'Bands fill', 'up', 'dn', '#089981', 0.06)],
    calc: (B, p) => { const r = C.vwap(B, p.anchor, p.src, p.mult); return p.mult ? r : { vwap: r.vwap }; } },
  { id: 'supertrend', name: 'Supertrend', short: 'Supertrend', group: 'trend', overlay: true, aliases: ['st'],
    desc: 'ATR trailing band that flips with the trend.',
    inputs: [int('len', 'ATR length', 10), flt('mult', 'Factor', 3, 0.1, 50, 0.1)],
    plots: [line('up', 'Up trend', '#089981', 2), line('dn', 'Down trend', '#f23645', 2)],
    calc: (B, p) => {
      const r = C.supertrend(B, p.len, p.mult);
      // break the line at each flip so up and down segments never join
      return { up: r.line.map((x, i) => (r.dir[i] === 1 ? x : NaN)), dn: r.line.map((x, i) => (r.dir[i] === -1 ? x : NaN)), dir: r.dir };
    } },
  { id: 'ichimoku', name: 'Ichimoku Cloud', short: 'Ichimoku', group: 'trend', overlay: true, aliases: ['ichi', 'kumo'],
    desc: 'Conversion, base, leading spans (cloud) and lagging span.',
    inputs: [int('conv', 'Conversion line length', 9), int('base', 'Base line length', 26), int('spanB', 'Leading span B length', 52), int('disp', 'Displacement', 26)],
    plots: [line('tenkan', 'Conversion line', '#2962ff'), line('kijun', 'Base line', '#b71c1c'), line('lag', 'Lagging span', '#43a047'),
      line('spanA', 'Leading span A', '#a5d6a7'), line('spanB', 'Leading span B', '#ef9a9a')],
    fills: [{ ...band('cloud', 'Cloud', 'spanA', 'spanB', '#43a047', 0.1), color2: '#f44336' }],
    calc: (B, p) => C.ichimoku(B, p.conv, p.base, p.spanB, p.disp),
    shift: (p) => ({ spanA: p.disp - 1, spanB: p.disp - 1, lag: -(p.disp - 1) }) },
  { id: 'psar', name: 'Parabolic SAR', short: 'SAR', group: 'trend', overlay: true, aliases: ['sar', 'parabolic'],
    desc: 'Stop-and-reverse dots that trail the trend.',
    inputs: [flt('start', 'Start', 0.02, 0.001, 1, 0.01), flt('inc', 'Increment', 0.02, 0.001, 1, 0.01), flt('max', 'Max value', 0.2, 0.01, 1, 0.01)],
    plots: [{ id: 'sar', title: 'SAR', kind: 'dots', color: '#2962ff', width: 2 }],
    calc: (B, p) => ({ sar: C.psar(B, p.start, p.inc, p.max) }) },
  { id: 'adx', name: 'Average Directional Index', short: 'ADX', group: 'trend', aliases: ['dmi', 'directional movement', '+di', '-di'],
    desc: 'Trend strength (ADX) with +DI and −DI.',
    inputs: [int('adxLen', 'ADX smoothing', 14), int('diLen', 'DI length', 14), bool('showDi', 'Show +DI / −DI', true)],
    plots: [line('adx', 'ADX', '#ff5252', 2), line('plus', '+DI', '#2962ff'), line('minus', '−DI', '#ff6d00')],
    levels: [hl('h25', 'Trend threshold', 25)], precision: 2,
    calc: (B, p) => { const r = C.dmi(B, p.diLen, p.adxLen); return p.showDi ? r : { adx: r.adx }; } },

  // ── momentum ──
  { id: 'rsi', name: 'Relative Strength Index', short: 'RSI', group: 'momentum', aliases: ['rsi'],
    desc: 'Wilder RSI: speed of price changes, 0–100.',
    inputs: [int('len', 'Length', 14), src(), sel('maType', 'Smoothing line', 'None', ['None', 'SMA', 'EMA', 'WMA']), int('maLen', 'Smoothing length', 14)],
    plots: [line('rsi', 'RSI', '#7e57c2', 2), line('ma', 'RSI-based MA', '#f7c35c')],
    levels: [hl('up', 'Upper band', 70), hl('mid', 'Middle band', 50, '#787b86', 3), hl('dn', 'Lower band', 30)],
    fills: [band('bg', 'Background', 'up', 'dn', '#7e57c2', 0.08)], range: [0, 100], precision: 2,
    calc: (B, p) => { const r = C.rsi(C.source(B, p.src), p.len); return { rsi: r, ma: p.maType === 'None' ? null : C.ma(p.maType, r, p.maLen) }; } },
  { id: 'macd', name: 'MACD', short: 'MACD', group: 'momentum', aliases: ['moving average convergence divergence'],
    desc: 'Difference of two EMAs, its signal line and histogram.',
    inputs: [int('fast', 'Fast length', 12), int('slow', 'Slow length', 26), src(), int('sig', 'Signal smoothing', 9),
      { ...sel('oscType', 'Oscillator MA type', 'EMA', ['EMA', 'SMA']), noTitle: true }, { ...sel('sigType', 'Signal MA type', 'EMA', ['EMA', 'SMA']), noTitle: true }],
    plots: [{ id: 'hist', title: 'Histogram', kind: 'hist', color: '#26a69a', colors: ['#26a69a', '#b2dfdb', '#ffcdd2', '#ff5252'] },
      line('macd', 'MACD', '#2962ff'), line('signal', 'Signal', '#ff6d00')],
    levels: [hl('zero', 'Zero line', 0, '#787b86', 0)],
    calc: (B, p) => C.macd(C.source(B, p.src), p.fast, p.slow, p.sig, p.oscType, p.sigType),
    pointColor: (pid, i, out, st) => {
      if (pid !== 'hist') return null;
      const h = out.hist[i], prev = out.hist[i - 1];
      const c = st.plots.hist.colors;
      return h >= 0 ? (prev < h || !(prev === prev) ? c[0] : c[1]) : (prev > h || !(prev === prev) ? c[3] : c[2]);
    } },
  { id: 'stoch', name: 'Stochastic', short: 'Stoch', group: 'momentum', aliases: ['stochastic oscillator', '%k'],
    desc: '%K: close within the recent high–low range; %D its average.',
    inputs: [int('k', '%K length', 14), int('ks', '%K smoothing', 1), int('d', '%D smoothing', 3)],
    plots: [line('k', '%K', '#2962ff'), line('d', '%D', '#ff6d00')],
    levels: [hl('up', 'Upper band', 80), hl('mid', 'Middle band', 50, '#787b86', 3), hl('dn', 'Lower band', 20)],
    fills: [band('bg', 'Background', 'up', 'dn', '#2962ff', 0.08)], range: [0, 100], precision: 2,
    calc: (B, p) => C.stoch(B, p.k, p.ks, p.d) },
  { id: 'cci', name: 'Commodity Channel Index', short: 'CCI', group: 'momentum', aliases: ['cci'],
    desc: 'Distance of price from its average in mean deviations.',
    inputs: [int('len', 'Length', 20), src('hlc3')],
    plots: [line('cci', 'CCI', '#2962ff')],
    levels: [hl('up', 'Upper band', 100), hl('mid', 'Middle band', 0, '#787b86', 3), hl('dn', 'Lower band', -100)],
    fills: [band('bg', 'Background', 'up', 'dn', '#2962ff', 0.08)], precision: 2,
    calc: (B, p) => ({ cci: C.cci(C.source(B, p.src), p.len) }) },
  { id: 'roc', name: 'Rate Of Change', short: 'ROC', group: 'momentum', aliases: ['roc', 'momentum'],
    desc: 'Percent change over N bars.',
    inputs: [int('len', 'Length', 9), src()], plots: [line('roc', 'ROC', '#2962ff')],
    levels: [hl('zero', 'Zero line', 0, '#787b86', 0)], precision: 2,
    calc: (B, p) => ({ roc: C.roc(C.source(B, p.src), p.len) }) },
  { id: 'willr', name: 'Williams %R', short: '%R', group: 'momentum', aliases: ['williams', 'wpr'],
    desc: 'Close relative to the recent high, −100 to 0.',
    inputs: [int('len', 'Length', 14)], plots: [line('r', '%R', '#7e57c2')],
    levels: [hl('up', 'Upper band', -20), hl('mid', 'Middle band', -50, '#787b86', 3), hl('dn', 'Lower band', -80)],
    fills: [band('bg', 'Background', 'up', 'dn', '#7e57c2', 0.08)], range: [-100, 0], precision: 2,
    calc: (B, p) => ({ r: C.willr(B, p.len) }) },

  // ── volatility ──
  { id: 'bb', name: 'Bollinger Bands', short: 'BB', group: 'volatility', overlay: true, aliases: ['bollinger'],
    desc: 'SMA with bands N standard deviations away.',
    inputs: [int('len', 'Length', 20), src(), flt('mult', 'StdDev', 2, 0.1, 50, 0.1)],
    plots: [line('basis', 'Basis', '#ff6d00'), line('upper', 'Upper', '#2962ff'), line('lower', 'Lower', '#2962ff')],
    fills: [band('bg', 'Background', 'upper', 'lower', '#2962ff', 0.05)],
    calc: (B, p) => C.bollinger(C.source(B, p.src), p.len, p.mult) },
  { id: 'atr', name: 'Average True Range', short: 'ATR', group: 'volatility', aliases: ['atr', 'true range'],
    desc: 'Average size of the bar range including gaps.',
    inputs: [int('len', 'Length', 14), sel('smooth', 'Smoothing', 'RMA', MA_TYPES)],
    plots: [line('atr', 'ATR', '#b71c1c')],
    calc: (B, p) => ({ atr: C.ma(p.smooth, C.trueRange(B.h, B.l, B.c), p.len) }) },
  { id: 'kc', name: 'Keltner Channels', short: 'KC', group: 'volatility', overlay: true, aliases: ['keltner'],
    desc: 'EMA with bands a multiple of ATR away.',
    inputs: [int('len', 'Length', 20), flt('mult', 'Multiplier', 2, 0.1, 50, 0.1), bool('ema', 'Use exponential MA', true),
      { ...sel('style', 'Bands style', 'atr', ['atr', 'tr', 'range']), noTitle: true }, { ...int('atrLen', 'ATR length', 10), noTitle: true }],
    plots: [line('basis', 'Basis', '#2962ff'), line('upper', 'Upper', '#2962ff'), line('lower', 'Lower', '#2962ff')],
    fills: [band('bg', 'Background', 'upper', 'lower', '#2962ff', 0.05)],
    calc: (B, p) => C.keltner(B, p.len, p.mult, p.ema, p.style, p.atrLen) },
  { id: 'dc', name: 'Donchian Channels', short: 'DC', group: 'volatility', overlay: true, aliases: ['donchian'],
    desc: 'Highest high and lowest low over N bars.',
    inputs: [int('len', 'Length', 20)],
    plots: [line('basis', 'Basis', '#ff6d00'), line('upper', 'Upper', '#2962ff'), line('lower', 'Lower', '#2962ff')],
    fills: [band('bg', 'Background', 'upper', 'lower', '#2962ff', 0.05)],
    calc: (B, p) => C.donchian(B, p.len) },

  // ── volume ──
  { id: 'vol', name: 'Volume', short: 'Vol', group: 'volume', overlay: true, needsVolume: true, aliases: ['volume'],
    desc: 'Volume histogram (green when close ≥ open) with an optional moving average.',
    scale: { id: 'vol', top: 0.8, bottom: 0 }, volFormat: true,
    inputs: [bool('showMa', 'Show moving average', false), { ...int('maLen', 'MA length', 20), noTitle: true }],
    plots: [{ id: 'vol', title: 'Volume', kind: 'hist', color: '#089981', colors: ['rgba(8,153,129,0.5)', 'rgba(242,54,69,0.5)'] }, line('ma', 'Volume MA', '#2962ff')],
    calc: (B, p) => ({ vol: B.v, ma: p.showMa ? C.sma(B.v, p.maLen) : null, up: B.c.map((x, i) => x >= B.o[i]) }),
    pointColor: (pid, i, out, st) => (pid === 'vol' ? st.plots.vol.colors[out.up[i] ? 0 : 1] : null) },
  { id: 'vrvp', name: 'Visible Range Volume Profile', short: 'VRVP', group: 'volume', overlay: true, needsVolume: true, primitive: 'vp',
    aliases: ['volume profile', 'vp', 'vpvr', 'poc', 'value area'],
    desc: 'Volume at each price for the bars on screen, with POC and value area. Estimated from candles.',
    inputs: VP_INPUTS({ widthPct: 30, placement: 'right' }), plots: VP_PLOTS(),
    calc: () => ({}) },
  { id: 'svp', name: 'Session Volume Profile', short: 'SVP', group: 'volume', overlay: true, needsVolume: true, primitive: 'vp',
    aliases: ['volume profile', 'periodic volume profile', 'pvp', 'developing', 'poc', 'value area'],
    desc: 'One profile per session, week or month, with developing POC / value area lines.',
    inputs: [sel('period', 'Period', 'session', ['session', 'week', 'month']), ...VP_INPUTS({ widthPct: 70, placement: 'left', opacity: 30 }),
      bool('developing', 'Developing POC / VA lines', false),
      { ...sel('source', 'Data (today)', 'candles', ['candles', 'ticks']), noTitle: true }],
    plots: [...VP_PLOTS(), line('devpoc', 'Developing POC', '#ff9800'), line('dev', 'Developing VA', '#2962ff')],
    calc: () => ({}) },

  { id: 'obv', name: 'On Balance Volume', short: 'OBV', group: 'volume', needsVolume: true, aliases: ['obv'],
    desc: 'Running total of volume, signed by the close-to-close move.',
    inputs: [], plots: [line('obv', 'OBV', '#2962ff')], volFormat: true,
    calc: (B) => ({ obv: C.obv(B) }) },
  { id: 'volosc', name: 'Volume Oscillator', short: 'Vol Osc', group: 'volume', needsVolume: true, aliases: ['pvo'],
    desc: 'Percent gap between a short and a long EMA of volume.',
    inputs: [int('short', 'Short length', 5), int('long', 'Long length', 10)],
    plots: [line('osc', 'Volume Osc', '#2962ff')], levels: [hl('zero', 'Zero line', 0, '#787b86', 0)], precision: 2,
    calc: (B, p) => ({ osc: C.volOsc(B, p.short, p.long) }) },
  { id: 'mfi', name: 'Money Flow Index', short: 'MFI', group: 'volume', needsVolume: true, aliases: ['money flow'],
    desc: 'Volume-weighted RSI of the typical price.',
    inputs: [int('len', 'Length', 14)], plots: [line('mfi', 'MF', '#7e57c2')],
    levels: [hl('up', 'Overbought', 80), hl('dn', 'Oversold', 20)],
    fills: [band('bg', 'Background', 'up', 'dn', '#7e57c2', 0.08)], range: [0, 100], precision: 2,
    calc: (B, p) => ({ mfi: C.mfi(B, p.len) }) },
  { id: 'ad', name: 'Accumulation/Distribution', short: 'Accum/Dist', group: 'volume', needsVolume: true, aliases: ['a/d', 'accumulation', 'distribution'],
    desc: 'Running total of volume weighted by where the close sits in the bar.',
    inputs: [], plots: [line('ad', 'Accum/Dist', '#999915')], volFormat: true,
    calc: (B) => ({ ad: C.accDist(B) }) },
  { id: 'cmf', name: 'Chaikin Money Flow', short: 'CMF', group: 'volume', needsVolume: true, aliases: ['chaikin'],
    desc: 'Money-flow volume over N bars divided by volume.',
    inputs: [int('len', 'Length', 20)], plots: [line('cmf', 'CMF', '#43a047')],
    levels: [hl('zero', 'Zero line', 0, '#787b86', 0)], precision: 3,
    calc: (B, p) => ({ cmf: C.cmf(B, p.len) }) },
];

export const IND = Object.fromEntries(INDICATORS.map((d) => [d.id, d]));

/** Fresh settings for a new instance: input defaults plus plot / level / fill styles. */
export function defaultsFor(def) {
  const inputs = Object.fromEntries(def.inputs.map((i) => [i.id, i.def]));
  const plots = Object.fromEntries(def.plots.map((p) => [p.id, { color: p.color, width: p.width || 1, dash: 0, visible: true, ...(p.colors ? { colors: [...p.colors] } : {}) }]));
  const levels = Object.fromEntries((def.levels || []).map((l) => [l.id, { value: l.value, color: l.color, dash: l.dash, visible: true }]));
  const fills = Object.fromEntries((def.fills || []).map((f) => [f.id, { color: f.color, ...(f.color2 ? { color2: f.color2 } : {}), opacity: f.opacity, visible: true }]));
  return { inputs, styles: { plots, levels, fills } };
}

/** "RSI 14 close" style title. */
export function titleOf(def, inputs) {
  const args = def.inputs.filter((i) => i.type !== 'bool' && !i.noTitle && !(i.id === 'maType' && inputs[i.id] === 'None') && !(i.id === 'maLen' && inputs.maType === 'None'))
    .map((i) => inputs[i.id]).filter((v) => v !== '' && v !== undefined);
  return `${def.short}${args.length ? ' ' + args.join(' ') : ''}`;
}

export function searchIndicators(q) {
  const s = q.trim().toLowerCase();
  if (!s) return INDICATORS;
  return INDICATORS.filter((d) => d.short.toLowerCase().includes(s) || d.name.toLowerCase().includes(s) || d.aliases?.some((a) => a.includes(s)))
    .sort((a, b) => (b.short.toLowerCase().startsWith(s) ? 1 : 0) - (a.short.toLowerCase().startsWith(s) ? 1 : 0));
}
