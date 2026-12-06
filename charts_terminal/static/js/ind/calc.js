// Indicator maths. Pure functions over plain arrays; NaN marks "not enough data yet".
// Conventions follow the common charting-platform definitions:
//   EMA: alpha 2/(n+1), seeded with the SMA of the first n values.
//   RMA (Wilder): alpha 1/n, seeded with the SMA of the first n values (RSI, ATR, ADX use it).
//   Standard deviation: population (divide by n), as Bollinger Bands use.
// No file here touches the DOM: tests run it under node against an independent pandas reference.

const NaNs = (n) => new Array(n).fill(NaN);
const ok = (x) => x === x && x !== null && x !== undefined;   // not NaN

export function sma(src, n) {
  const out = NaNs(src.length);
  let sum = 0, cnt = 0;
  for (let i = 0; i < src.length; i++) {
    const x = src[i];
    if (!ok(x)) { sum = 0; cnt = 0; continue; }     // restart after a gap (leading NaNs from a prior stage)
    sum += x; cnt++;
    if (cnt > n) { sum -= src[i - n]; cnt = n; }
    if (cnt === n) out[i] = sum / n;
  }
  return out;
}

function expSmooth(src, n, alpha) {
  const out = NaNs(src.length);
  let prev = NaN, seed = 0, cnt = 0;
  for (let i = 0; i < src.length; i++) {
    const x = src[i];
    if (!ok(x)) { if (!ok(prev)) { seed = 0; cnt = 0; } else out[i] = prev; continue; }
    if (!ok(prev)) {
      seed += x; cnt++;
      if (cnt === n) { prev = seed / n; out[i] = prev; }
      continue;
    }
    prev = alpha * x + (1 - alpha) * prev;
    out[i] = prev;
  }
  return out;
}
export const ema = (src, n) => expSmooth(src, n, 2 / (n + 1));
export const rma = (src, n) => expSmooth(src, n, 1 / n);

export function wma(src, n) {
  const out = NaNs(src.length);
  const den = (n * (n + 1)) / 2;
  for (let i = n - 1; i < src.length; i++) {
    let s = 0, bad = false;
    for (let k = 0; k < n; k++) { const x = src[i - k]; if (!ok(x)) { bad = true; break; } s += x * (n - k); }
    if (!bad) out[i] = s / den;
  }
  return out;
}

export function stdev(src, n) {
  const out = NaNs(src.length);
  const m = sma(src, n);
  for (let i = n - 1; i < src.length; i++) {
    if (!ok(m[i])) continue;
    let s = 0;
    for (let k = 0; k < n; k++) { const d = src[i - k] - m[i]; s += d * d; }
    out[i] = Math.sqrt(s / n);
  }
  return out;
}

export function highest(src, n) {
  const out = NaNs(src.length);
  for (let i = n - 1; i < src.length; i++) { let m = -Infinity; for (let k = 0; k < n; k++) m = Math.max(m, src[i - k]); out[i] = m; }
  return out;
}
export function lowest(src, n) {
  const out = NaNs(src.length);
  for (let i = n - 1; i < src.length; i++) { let m = Infinity; for (let k = 0; k < n; k++) m = Math.min(m, src[i - k]); out[i] = m; }
  return out;
}
const sumN = (src, n) => { const s = sma(src, n); return s.map((x) => x * n); };

export function trueRange(h, l, c) {
  return h.map((hi, i) => (i === 0 ? hi - l[i] : Math.max(hi - l[i], Math.abs(hi - c[i - 1]), Math.abs(l[i] - c[i - 1]))));
}
export const atr = (h, l, c, n) => rma(trueRange(h, l, c), n);

export function source(bars, kind) {
  const { o, h, l, c } = bars;
  switch (kind) {
    case 'open': return o;
    case 'high': return h;
    case 'low': return l;
    case 'hl2': return h.map((x, i) => (x + l[i]) / 2);
    case 'hlc3': return h.map((x, i) => (x + l[i] + c[i]) / 3);
    case 'ohlc4': return h.map((x, i) => (o[i] + x + l[i] + c[i]) / 4);
    default: return c;
  }
}

export function ma(kind, src, n) {
  return kind === 'EMA' ? ema(src, n) : kind === 'WMA' ? wma(src, n) : kind === 'RMA' ? rma(src, n) : sma(src, n);
}

// ── trend ────────────────────────────────────────────────────────────────────
/** VWAP anchored to session / week / month. t = chart time (IST epoch seconds). */
export function vwap(bars, anchor = 'session', src = 'hlc3', bandMult = 0) {
  const { t, v } = bars;
  const s = source(bars, src);
  const n = t.length;
  const out = { vwap: NaNs(n), up: NaNs(n), dn: NaNs(n) };
  let pv = 0, vv = 0, p2v = 0, key = null;
  for (let i = 0; i < n; i++) {
    const d = new Date(t[i] * 1000);
    const k = anchor === 'month' ? d.getUTCFullYear() * 12 + d.getUTCMonth()
      : anchor === 'week' ? Math.floor((Math.floor(t[i] / 86400) + 3) / 7)          // Monday-based weeks
        : Math.floor(t[i] / 86400);
    if (k !== key) { key = k; pv = 0; vv = 0; p2v = 0; }
    pv += s[i] * v[i]; vv += v[i]; p2v += s[i] * s[i] * v[i];
    if (vv > 0) {
      const m = pv / vv;
      out.vwap[i] = m;
      if (bandMult) {
        const sd = Math.sqrt(Math.max(0, p2v / vv - m * m));
        out.up[i] = m + bandMult * sd; out.dn[i] = m - bandMult * sd;
      }
    }
  }
  return out;
}

export function supertrend(bars, n = 10, mult = 3) {
  const { h, l, c } = bars;
  const a = atr(h, l, c, n);
  const len = c.length;
  const line = NaNs(len), dir = NaNs(len);      // dir: 1 = uptrend (line below price), -1 = downtrend
  let up = NaN, dn = NaN, prevLine = NaN, d = -1;
  for (let i = 0; i < len; i++) {
    if (!ok(a[i])) continue;
    const mid = (h[i] + l[i]) / 2;
    let lo = mid - mult * a[i], hi = mid + mult * a[i];
    const pLo = ok(up) ? up : 0, pHi = ok(dn) ? dn : 0;
    if (i > 0) {
      lo = lo > pLo || c[i - 1] < pLo ? lo : pLo;
      hi = hi < pHi || c[i - 1] > pHi ? hi : pHi;
    }
    if (!ok(prevLine)) d = -1;                       // first value starts on the upper band
    else if (prevLine === pHi) d = c[i] > hi ? 1 : -1;
    else d = c[i] < lo ? -1 : 1;
    up = lo; dn = hi;
    prevLine = d === 1 ? lo : hi;
    line[i] = prevLine;
    dir[i] = d;
  }
  return { line, dir };
}

/** Parabolic SAR, step for step as the platform reference script computes it. */
export function psar(bars, start = 0.02, inc = 0.02, max = 0.2) {
  const { h, l, c } = bars;
  const n = h.length;
  const out = NaNs(n);
  let res = NaN, mm = NaN, acc = NaN, below = false;
  for (let i = 1; i < n; i++) {
    let first = false;
    if (i === 1) {
      if (c[1] > c[0]) { below = true; mm = h[1]; res = l[0]; } else { below = false; mm = l[1]; res = h[0]; }
      first = true; acc = start;
    }
    res += acc * (mm - res);
    if (below) {
      if (res > l[i]) { first = true; below = false; res = Math.max(h[i], mm); mm = l[i]; acc = start; }
    } else if (res < h[i]) { first = true; below = true; res = Math.min(l[i], mm); mm = h[i]; acc = start; }
    if (!first) {
      if (below) { if (h[i] > mm) { mm = h[i]; acc = Math.min(acc + inc, max); } }
      else if (l[i] < mm) { mm = l[i]; acc = Math.min(acc + inc, max); }
    }
    if (below) { res = Math.min(res, l[i - 1]); if (i > 1) res = Math.min(res, l[i - 2]); }
    else { res = Math.max(res, h[i - 1]); if (i > 1) res = Math.max(res, h[i - 2]); }
    out[i] = res;
  }
  return out;
}

export function dmi(bars, diLen = 14, adxLen = 14) {
  const { h, l, c } = bars;
  const n = h.length;
  const plusDM = NaNs(n), minusDM = NaNs(n);
  for (let i = 1; i < n; i++) {
    const upMove = h[i] - h[i - 1], downMove = l[i - 1] - l[i];
    plusDM[i] = upMove > downMove && upMove > 0 ? upMove : 0;
    minusDM[i] = downMove > upMove && downMove > 0 ? downMove : 0;
  }
  const tr = trueRange(h, l, c);                            // bar 0: high - low (as the platform does)
  const trR = rma(tr, diLen), pR = rma(plusDM, diLen), mR = rma(minusDM, diLen);
  const plus = pR.map((x, i) => 100 * x / trR[i]);
  const minus = mR.map((x, i) => 100 * x / trR[i]);
  const dx = plus.map((p, i) => { const s = p + minus[i]; return ok(s) ? 100 * Math.abs(p - minus[i]) / (s === 0 ? 1 : s) : NaN; });
  return { plus, minus, adx: rma(dx, adxLen) };
}

export function ichimoku(bars, conv = 9, base = 26, spanB = 52, disp = 26) {
  const { h, l } = bars;
  const mid = (len) => { const H = highest(h, len), L = lowest(l, len); return H.map((x, i) => (x + L[i]) / 2); };
  const tenkan = mid(conv), kijun = mid(base);
  const a = tenkan.map((x, i) => (x + kijun[i]) / 2);
  const b = mid(spanB);
  // spans plot `disp - 1` bars ahead, the lagging span `disp - 1` bars behind (platform convention)
  return { tenkan, kijun, spanA: a, spanB: b, lag: bars.c, shiftSpans: disp - 1, shiftLag: -(disp - 1) };
}

// ── momentum ─────────────────────────────────────────────────────────────────
export function rsi(src, n = 14) {
  const len = src.length;
  const g = NaNs(len), ls = NaNs(len);
  for (let i = 1; i < len; i++) { const d = src[i] - src[i - 1]; g[i] = Math.max(d, 0); ls[i] = Math.max(-d, 0); }
  const ag = rma(g, n), al = rma(ls, n);
  return ag.map((x, i) => (!ok(x) ? NaN : al[i] === 0 ? 100 : x === 0 ? 0 : 100 - 100 / (1 + x / al[i])));
}

export function macd(src, fast = 12, slow = 26, sig = 9, oscType = 'EMA', sigType = 'EMA') {
  const f = ma(oscType, src, fast), s = ma(oscType, src, slow);
  const m = f.map((x, i) => x - s[i]);
  const signal = ma(sigType, m, sig);
  return { macd: m, signal, hist: m.map((x, i) => x - signal[i]) };
}

export function stoch(bars, kLen = 14, kSmooth = 1, dLen = 3) {
  const { h, l, c } = bars;
  const H = highest(h, kLen), L = lowest(l, kLen);
  const raw = c.map((x, i) => (H[i] - L[i] === 0 ? 0 : 100 * (x - L[i]) / (H[i] - L[i])));
  const k = sma(raw.map((x, i) => (ok(H[i]) ? x : NaN)), kSmooth);
  return { k, d: sma(k, dLen) };
}

export function cci(src, n = 20) {
  const m = sma(src, n);
  return src.map((x, i) => {
    if (!ok(m[i])) return NaN;
    let dev = 0;
    for (let k = 0; k < n; k++) dev += Math.abs(src[i - k] - m[i]);
    dev /= n;
    return dev === 0 ? 0 : (x - m[i]) / (0.015 * dev);
  });
}

export const roc = (src, n = 9) => src.map((x, i) => (i < n || src[i - n] === 0 ? NaN : 100 * (x - src[i - n]) / src[i - n]));

export function willr(bars, n = 14) {
  const H = highest(bars.h, n), L = lowest(bars.l, n);
  return bars.c.map((x, i) => (!ok(H[i]) ? NaN : H[i] === L[i] ? 0 : -100 * (H[i] - x) / (H[i] - L[i])));
}

// ── volatility ───────────────────────────────────────────────────────────────
export function bollinger(src, n = 20, mult = 2) {
  const m = sma(src, n), sd = stdev(src, n);
  return { basis: m, upper: m.map((x, i) => x + mult * sd[i]), lower: m.map((x, i) => x - mult * sd[i]) };
}

export function keltner(bars, n = 20, mult = 2, useEma = true, bandStyle = 'atr', atrLen = 10) {
  const { h, l, c } = bars;
  const basis = useEma ? ema(c, n) : sma(c, n);
  let rng;
  if (bandStyle === 'tr') rng = trueRange(h, l, c);
  else if (bandStyle === 'range') rng = useEma ? ema(h.map((x, i) => x - l[i]), n) : sma(h.map((x, i) => x - l[i]), n);
  else rng = atr(h, l, c, atrLen);
  return { basis, upper: basis.map((x, i) => x + mult * rng[i]), lower: basis.map((x, i) => x - mult * rng[i]) };
}

export function donchian(bars, n = 20) {
  const upper = highest(bars.h, n), lower = lowest(bars.l, n);
  return { upper, lower, basis: upper.map((x, i) => (x + lower[i]) / 2) };
}

// ── volume ───────────────────────────────────────────────────────────────────
export function obv(bars) {
  const { c, v } = bars;
  let s = 0;
  return c.map((x, i) => { if (i > 0) s += x > c[i - 1] ? v[i] : x < c[i - 1] ? -v[i] : 0; return s; });
}

export function volOsc(bars, short = 5, long = 10) {
  const s = ema(bars.v, short), l = ema(bars.v, long);
  return s.map((x, i) => (l[i] === 0 ? NaN : 100 * (x - l[i]) / l[i]));
}

export function mfi(bars, n = 14) {
  const tp = source(bars, 'hlc3');
  const v = bars.v;
  const len = tp.length;
  const pos = NaNs(len), neg = NaNs(len);
  for (let i = 1; i < len; i++) {
    const d = tp[i] - tp[i - 1];
    pos[i] = d > 0 ? tp[i] * v[i] : 0;
    neg[i] = d < 0 ? tp[i] * v[i] : 0;
  }
  const P = sumN(pos, n), N = sumN(neg, n);
  return P.map((p, i) => (!ok(p) ? NaN : N[i] === 0 ? 100 : 100 - 100 / (1 + p / N[i])));
}

const mfMult = (bars, i) => { const { h, l, c } = bars; const r = h[i] - l[i]; return r === 0 ? 0 : ((c[i] - l[i]) - (h[i] - c[i])) / r; };

export function accDist(bars) {
  let s = 0;
  return bars.c.map((_, i) => { s += mfMult(bars, i) * bars.v[i]; return s; });
}

export function cmf(bars, n = 20) {
  const mfv = bars.c.map((_, i) => mfMult(bars, i) * bars.v[i]);
  const a = sumN(mfv, n), b = sumN(bars.v, n);
  return a.map((x, i) => (b[i] === 0 ? 0 : x / b[i]));
}
