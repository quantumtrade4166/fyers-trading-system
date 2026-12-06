// Volume Profile maths. Pure functions (tested under node against a pandas reference).
//
// No Indian retail API gives trade-by-trade data, so a profile is ESTIMATED:
//   candles — each candle's volume is spread evenly over its low–high range and split by row
//             overlap; the whole candle counts as "up" volume if close >= open, else "down".
//   ticks   — each live tick's volume increase is put at that tick's price (only for time the
//             terminal itself watched live); up/down by the tick rule.
// The UI always says which one it is. Neither is exchange volume-at-price.

const MAX_ROWS = 2000;

/** Price rows covering [lo, hi]. mode 'rows': `size` equal rows; mode 'ticks': rows of `size` ticks. */
export function rowGrid(lo, hi, { mode = 'rows', size = 24, tick = 0.05 } = {}) {
  if (!(hi >= lo)) return null;
  if (mode === 'ticks') {
    const step = Math.max(tick, size * tick);
    const base = Math.floor(lo / step + 1e-9) * step;
    const n = Math.min(MAX_ROWS, Math.floor((hi - base) / step + 1e-9) + 1);   // last row holds the high
    return { lo: base, step, n };
  }
  const n = Math.max(1, Math.min(MAX_ROWS, Math.round(size)));
  if (hi === lo) return { lo: lo - tick / 2, step: tick / n, n };
  return { lo, step: (hi - lo) / n, n };
}

const rowOf = (g, p) => Math.max(0, Math.min(g.n - 1, Math.floor((p - g.lo) / g.step)));

/** Candle-estimated profile of bars [i0, i1] (inclusive). B = {o,h,l,c,v} arrays. */
export function profileFromBars(B, i0, i1, g) {
  const up = new Float64Array(g.n), dn = new Float64Array(g.n);
  for (let i = i0; i <= i1; i++) {
    const v = B.v[i];
    if (!(v > 0)) continue;
    const target = B.c[i] >= B.o[i] ? up : dn;
    const h = B.h[i], l = B.l[i];
    if (!(h > l)) { target[rowOf(g, B.c[i])] += v; continue; }
    const r0 = rowOf(g, l), r1 = rowOf(g, h);
    if (r0 === r1) { target[r0] += v; continue; }
    const per = v / (h - l);
    for (let r = r0; r <= r1; r++) {
      const a = Math.max(l, g.lo + r * g.step), b = Math.min(h, g.lo + (r + 1) * g.step);
      if (b > a) target[r] += per * (b - a);
    }
  }
  return { up, dn };
}

/** Tick-estimated profile from the live hub's rows [[price, upVol, downVol], ...]. */
export function profileFromTicks(rows, g) {
  const up = new Float64Array(g.n), dn = new Float64Array(g.n);
  for (const [p, b, s] of rows) { const r = rowOf(g, p); up[r] += b; dn[r] += s; }
  return { up, dn };
}

/** Point of control and value area (row indices).
 *  POC = the row with the most volume (a tie goes to the row nearest the middle of the range).
 *  Value area: start at the POC and keep adding whichever neighbouring row (above or below) has
 *  more volume — both when they are equal — until the area holds `pct` of the total volume. */
export function valueArea(tot, pct = 0.7) {
  const n = tot.length;
  let total = 0, poc = -1, best = -1;
  const mid = (n - 1) / 2;
  for (let i = 0; i < n; i++) {
    total += tot[i];
    if (tot[i] > best || (tot[i] === best && Math.abs(i - mid) < Math.abs(poc - mid))) { best = tot[i]; poc = i; }
  }
  if (!(total > 0)) return null;
  const target = pct * total;
  let lo = poc, hi = poc, acc = tot[poc];
  while (acc < target && (lo > 0 || hi < n - 1)) {
    const a = hi < n - 1 ? tot[hi + 1] : -1;
    const b = lo > 0 ? tot[lo - 1] : -1;
    if (a > b) { hi++; acc += a; } else if (b > a) { lo--; acc += b; } else { hi++; acc += a; if (lo > 0) { lo--; acc += b; } }
  }
  return { poc, lo, hi, total, acc };
}

/** Everything a renderer or legend needs. */
export function summarize(g, prof, pct = 0.7) {
  const tot = prof.up.map((x, i) => x + prof.dn[i]);
  const va = valueArea(tot, pct);
  if (!va) return null;
  let max = 0, upTotal = 0;
  for (let i = 0; i < g.n; i++) { if (tot[i] > max) max = tot[i]; upTotal += prof.up[i]; }
  return {
    grid: g, up: prof.up, dn: prof.dn, tot, max, total: va.total, upTotal,
    poc: g.lo + (va.poc + 0.5) * g.step, pocRow: va.poc,
    vah: g.lo + (va.hi + 1) * g.step, val: g.lo + va.lo * g.step, vaLo: va.lo, vaHi: va.hi,
  };
}

export function rangeHL(B, i0, i1) {
  let lo = Infinity, hi = -Infinity;
  for (let i = i0; i <= i1; i++) { if (B.l[i] < lo) lo = B.l[i]; if (B.h[i] > hi) hi = B.h[i]; }
  return [lo, hi];
}

/** Profile of bars [i0, i1] in one call. */
export function profileOf(B, i0, i1, { mode = 'rows', size = 24, tick = 0.05, pct = 0.7 } = {}) {
  if (i1 < i0) return null;
  const [lo, hi] = rangeHL(B, i0, i1);
  const g = rowGrid(lo, hi, { mode, size, tick });
  return g ? summarize(g, profileFromBars(B, i0, i1, g), pct) : null;
}

/** Period keys for session / week / month profiles (t = chart time, IST epoch seconds). */
export function periodKey(t, period) {
  if (period === 'month') { const d = new Date(t * 1000); return d.getUTCFullYear() * 12 + d.getUTCMonth(); }
  const day = Math.floor(t / 86400);
  return period === 'week' ? Math.floor((day + 3) / 7) : day;
}

/** Split bar indices into periods: [[i0, i1], ...]. */
export function periods(t, period) {
  const out = [];
  let start = 0;
  for (let i = 1; i <= t.length; i++) {
    if (i === t.length || periodKey(t[i], period) !== periodKey(t[start], period)) { out.push([start, i - 1]); start = i; }
  }
  return t.length ? out : [];
}

/** Developing POC / VAH / VAL for one period: values after each bar, on the period's final grid. */
export function developing(B, i0, i1, g, pct = 0.7) {
  const up = new Float64Array(g.n), dn = new Float64Array(g.n);
  const tot = new Float64Array(g.n);
  const out = { poc: [], vah: [], val: [] };
  for (let i = i0; i <= i1; i++) {
    const one = profileFromBars(B, i, i, g);
    for (let r = 0; r < g.n; r++) { up[r] += one.up[r]; dn[r] += one.dn[r]; tot[r] = up[r] + dn[r]; }
    const va = valueArea(tot, pct);
    out.poc.push(va ? g.lo + (va.poc + 0.5) * g.step : NaN);
    out.vah.push(va ? g.lo + (va.hi + 1) * g.step : NaN);
    out.val.push(va ? g.lo + va.lo * g.step : NaN);
  }
  return out;
}
