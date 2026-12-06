// Chart types. Each turns raw bars [t,o,h,l,c,v,oi] into what one Lightweight Charts series draws.
// Heikin-Ashi, Renko and Line Break are computed from the real bars of the selected timeframe —
// they are transforms of actual data, never synthetic prices.

export const CHART_TYPES = [
  { id: 'candles', label: 'Candles', icon: 'candles' },
  { id: 'hollow', label: 'Hollow candles', icon: 'hollow' },
  { id: 'bars', label: 'Bars (OHLC)', icon: 'bars' },
  { id: 'heikin', label: 'Heikin Ashi', icon: 'heikin' },
  { id: 'line', label: 'Line', icon: 'line' },
  { id: 'step', label: 'Step line', icon: 'step' },
  { id: 'area', label: 'Area', icon: 'area' },
  { id: 'baseline', label: 'Baseline', icon: 'baseline' },
  { id: 'renko', label: 'Renko', icon: 'renko' },
  { id: 'linebreak', label: 'Line break (3)', icon: 'linebreak' },
];

/** Which LWC series kind a chart type uses. */
export function seriesKind(type) {
  return { candles: 'Candlestick', hollow: 'Candlestick', heikin: 'Candlestick', renko: 'Candlestick',
    linebreak: 'Candlestick', bars: 'Bar', line: 'Line', step: 'Line', area: 'Area',
    baseline: 'Baseline' }[type] || 'Candlestick';
}

/** True when the drawn points are not one-per-bar (volume/indicators can't align with them). */
export const isBrickType = (type) => type === 'renko' || type === 'linebreak';

const ohlc = (b) => ({ time: b[0], open: b[1], high: b[2], low: b[3], close: b[4] });

export function heikinAshi(bars) {
  const out = new Array(bars.length);
  let po, pc;
  for (let i = 0; i < bars.length; i++) {
    const [t, o, h, l, c] = bars[i];
    const hc = (o + h + l + c) / 4;
    const ho = i === 0 ? (o + c) / 2 : (po + pc) / 2;
    out[i] = { time: t, open: ho, high: Math.max(h, ho, hc), low: Math.min(l, ho, hc), close: hc };
    po = ho; pc = hc;
  }
  return out;
}

/** Average true range of the last `n` bars (Wilder), for the Renko auto box. */
export function atr(bars, n = 14) {
  if (bars.length < 2) return 0;
  let a = 0;
  for (let i = 1; i < bars.length; i++) {
    const tr = Math.max(bars[i][2] - bars[i][3], Math.abs(bars[i][2] - bars[i - 1][4]),
      Math.abs(bars[i][3] - bars[i - 1][4]));
    a = i <= n ? a + (tr - a) / i : a + (tr - a) / n;
  }
  return a;
}

/**
 * Renko on closes. Each brick takes the time of the bar that completed it; several bricks completed
 * by one bar get that time + 1 s, + 2 s … (always before the next bar), so drawings stay time-anchored.
 */
export function renko(bars, box, step) {
  const out = [];
  if (!bars.length || !(box > 0)) return out;
  let base = Math.round(bars[0][4] / box) * box;
  let dir = 0;
  for (let i = 1; i < bars.length; i++) {
    const [t, , , , c] = bars[i];
    const next = i + 1 < bars.length ? bars[i + 1][0] : t + step;
    let k = 0;
    const push = (o, cl) => {
      const tt = Math.min(t + k, next - 1);
      if (out.length && tt <= out[out.length - 1].time) return false;
      out.push({ time: tt, open: o, high: Math.max(o, cl), low: Math.min(o, cl), close: cl });
      k++;
      return true;
    };
    // up bricks need +1 box from the top; reversal needs 2 boxes
    for (;;) {
      if (dir >= 0 && c >= base + box) { if (!push(base, base + box)) break; base += box; dir = 1; }
      else if (dir <= 0 && c <= base - box) { if (!push(base, base - box)) break; base -= box; dir = -1; }
      else if (dir > 0 && c <= base - 2 * box) { base -= box; if (!push(base, base - box)) break; base -= box; dir = -1; }
      else if (dir < 0 && c >= base + 2 * box) { base += box; if (!push(base, base + box)) break; base += box; dir = 1; }
      else break;
    }
  }
  return out;
}

/** N-line break on closes. */
export function lineBreak(bars, n = 3) {
  const out = [];
  if (!bars.length) return out;
  let i0 = 0;
  while (i0 < bars.length && bars[i0][4] === bars[i0][1]) i0++;
  if (i0 >= bars.length) return out;
  const lines = [{ o: bars[i0][1], c: bars[i0][4], t: bars[i0][0] }];
  for (let i = i0 + 1; i < bars.length; i++) {
    const [t, , , , c] = bars[i];
    const L = lines[lines.length - 1];
    const up = L.c > L.o;
    const recent = lines.slice(-n);
    if (up) {
      if (c > L.c) lines.push({ o: L.c, c, t });
      else if (c < Math.min(...recent.map((x) => Math.min(x.o, x.c)))) lines.push({ o: L.o, c, t });
    } else {
      if (c < L.c) lines.push({ o: L.c, c, t });
      else if (c > Math.max(...recent.map((x) => Math.max(x.o, x.c)))) lines.push({ o: L.o, c, t });
    }
  }
  return lines.map((x) => ({ time: x.t, open: x.o, high: Math.max(x.o, x.c),
    low: Math.min(x.o, x.c), close: x.c }));
}

/**
 * Build series data for a chart type.
 * opts: {up, down, renkoBox (0 = ATR 14), step (bar seconds), tick}
 */
export function buildData(type, bars, opts) {
  switch (type) {
    case 'candles': case 'bars': return bars.map(ohlc);
    case 'hollow': return hollow(bars, opts);
    case 'heikin': return heikinAshi(bars);
    case 'line': case 'step': case 'area': case 'baseline':
      return bars.map((b) => ({ time: b[0], value: b[4] }));
    case 'renko': {
      let box = opts.renkoBox > 0 ? opts.renkoBox : atr(bars, 14);
      const tick = opts.tick || 0.05;
      box = Math.max(tick, Math.round(box / tick) * tick);
      opts.usedBox = box;
      return renko(bars, box, opts.step);
    }
    case 'linebreak': return lineBreak(bars, 3);
    default: return bars.map(ohlc);
  }
}

/** Hollow candles: colour from close vs previous close; body hollow when close >= open. */
export function hollow(bars, { up, down }) {
  return bars.map((b, i) => {
    const prevC = i ? bars[i - 1][4] : b[1];
    const col = b[4] >= prevC ? up : down;
    return { time: b[0], open: b[1], high: b[2], low: b[3], close: b[4],
      color: b[4] >= b[1] ? 'rgba(0,0,0,0)' : col, borderColor: col, wickColor: col };
  });
}

/** One updated point for the last bar (cheap path for live ticks). null = rebuild everything. */
export function lastPoint(type, bars, opts, prevPoint) {
  const b = bars[bars.length - 1];
  switch (type) {
    case 'candles': case 'bars': return ohlc(b);
    case 'line': case 'step': case 'area': case 'baseline': return { time: b[0], value: b[4] };
    case 'hollow': return hollow(bars.slice(-2), opts).pop();
    case 'heikin': {
      if (!prevPoint) return null;
      const [t, o, h, l, c] = b;
      const hc = (o + h + l + c) / 4;
      const ho = (prevPoint.open + prevPoint.close) / 2;
      return { time: t, open: ho, high: Math.max(h, ho, hc), low: Math.min(l, ho, hc), close: hc };
    }
    default: return null;
  }
}
