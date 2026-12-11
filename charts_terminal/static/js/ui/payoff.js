// Basket payoff maths (pure; tested by static/tests/run_payoff.mjs).
// At expiry: options at the NEAREST expiry are worth their intrinsic value; legs expiring later are valued
// with Black-Scholes at their own implied volatility (from the price they are entered at).
// Today: every leg valued with Black-Scholes at its own implied volatility. Rate RATE, no dividends.
export const RATE = 0.065;
const YEAR_MS = 365 * 864e5;

function ncdf(x) {                     // standard normal CDF (Abramowitz–Stegun 26.2.17, |err| < 7.5e-8)
  const t = 1 / (1 + 0.2316419 * Math.abs(x));
  const d = 0.3989422804014327 * Math.exp(-x * x / 2);
  const p = d * t * (0.31938153 + t * (-0.356563782 + t * (1.781477937 + t * (-1.821255978 + t * 1.330274429))));
  return x >= 0 ? 1 - p : p;
}

export function intrinsic(kind, S, K) {
  return kind === 'CE' ? Math.max(0, S - K) : kind === 'PE' ? Math.max(0, K - S) : S;
}

export function bsPrice(kind, S, K, T, vol, r = RATE) {
  if (kind === 'FUT') return S;
  if (!(T > 0) || !(vol > 0)) return intrinsic(kind, S, K);
  const sq = vol * Math.sqrt(T);
  const d1 = (Math.log(S / K) + (r + vol * vol / 2) * T) / sq, d2 = d1 - sq;
  const df = Math.exp(-r * T);
  return kind === 'CE' ? S * ncdf(d1) - K * df * ncdf(d2) : K * df * ncdf(-d2) - S * ncdf(-d1);
}

/** Implied volatility by bisection, or null when the price is below the model's floor / above its cap. */
export function impliedVol(kind, price, S, K, T, r = RATE) {
  if (kind === 'FUT' || !(T > 0) || !(price > 0) || !(S > 0)) return null;
  let lo = 0.005, hi = 5;
  if (price < bsPrice(kind, S, K, T, lo, r) - 1e-9 || price > bsPrice(kind, S, K, T, hi, r)) return null;
  for (let i = 0; i < 80; i++) {
    const mid = (lo + hi) / 2;
    if (bsPrice(kind, S, K, T, mid, r) > price) hi = mid; else lo = mid;
  }
  return (lo + hi) / 2;
}

/** Years from now to the expiry's close (15:30 IST = 10:00 UTC). */
export function yearsTo(expiry, nowMs = Date.now()) {
  const [y, m, d] = expiry.split('-').map(Number);
  return Math.max(0, (Date.UTC(y, m - 1, d, 10, 0) - nowMs) / YEAR_MS);
}

/**
 * legs: [{kind CE/PE/FUT, strike, expiry, side B/S, qty, entry}] (one underlying), spot: its price now.
 * Returns {xs, atExp, today|null, expiry, be, maxProfit, maxLoss, unlimitedProfit, unlimitedLoss, note} or {error}.
 */
export function payoff(legs, spot, nowMs = Date.now(), n = 201) {
  if (!legs.length) return { error: 'empty basket' };
  if (!(spot > 0)) return { error: 'no price for the underlying' };
  const miss = legs.filter((l) => !(l.entry > 0));
  if (miss.length) return { error: `no price yet for ${miss.map((l) => l.symbol || l.strike).join(', ')}` };
  const exp1 = legs.map((l) => l.expiry).sort()[0];
  const T1 = yearsTo(exp1, nowMs);
  const L = legs.map((l) => {
    const T = yearsTo(l.expiry, nowMs);
    // entry = what the leg cost (P&L is measured from it); mark = its price now, when it differs from entry
    // (an open position): implied volatility and a future's basis come from the price now.
    const now = l.mark > 0 ? l.mark : l.entry;
    return { ...l, sgn: l.side === 'B' ? 1 : -1, T, iv: impliedVol(l.kind, now, spot, l.strike, T),
      basis: l.kind === 'FUT' && l.mark > 0 ? l.mark - spot : 0 };
  });
  const noIv = L.filter((l) => l.kind !== 'FUT' && l.iv === null && l.T > 0);
  const later = L.filter((l) => l.expiry !== exp1 && l.kind !== 'FUT');
  if (later.some((l) => l.iv === null)) return { error: 'a later-expiry leg has no implied volatility (price below its value) — cannot value it at the first expiry' };
  const ivs = L.filter((l) => l.iv).map((l) => l.iv);
  const ivAvg = ivs.length ? ivs.reduce((a, b) => a + b, 0) / ivs.length : 0.15;
  const w = Math.min(0.3, Math.max(0.03, 3 * ivAvg * Math.sqrt(Math.max(T1, 2 / 365))));
  const ks = L.filter((l) => l.kind !== 'FUT').map((l) => l.strike);
  const lo = Math.max(0.01, Math.min(spot * (1 - w), ...(ks.length ? [Math.min(...ks) * 0.98] : [])));
  const hi = Math.max(spot * (1 + w), ...(ks.length ? [Math.max(...ks) * 1.02] : []));
  const xs = [], atExp = [], today = noIv.length ? null : [];
  const grid = [];
  for (let i = 0; i < n; i++) grid.push(lo + (hi - lo) * i / (n - 1));
  for (const k of ks) if (k > lo && k < hi) grid.push(k);           // kinks exactly on the strikes
  grid.sort((a, b) => a - b);
  for (const S of grid) {
    xs.push(S);
    let e = 0, t = 0;
    for (const l of L) {
      const vE = l.expiry === exp1 || l.kind === 'FUT' ? intrinsic(l.kind, S, l.strike) : bsPrice(l.kind, S, l.strike, l.T - T1, l.iv);
      e += l.sgn * (vE - l.entry) * l.qty;
      if (today) t += l.sgn * (bsPrice(l.kind, S, l.strike, l.T, l.iv ?? 0) + l.basis - l.entry) * l.qty;
    }
    atExp.push(e);
    if (today) today.push(t);
  }
  const be = [];
  const N = xs.length;
  for (let i = 1; i < N; i++) {
    const a = atExp[i - 1], b = atExp[i];
    if (a === 0 && i === 1) be.push(xs[0]);
    if ((a < 0 && b >= 0) || (a > 0 && b <= 0)) be.push(xs[i - 1] + (xs[i] - xs[i - 1]) * (a / (a - b)));
  }
  const slopeHi = (atExp[N - 1] - atExp[N - 2]) / (xs[N - 1] - xs[N - 2]), slopeLo = (atExp[1] - atExp[0]) / (xs[1] - xs[0]);
  const unlimitedProfit = slopeHi > 0.5 || slopeLo < -0.5;
  const unlimitedLoss = slopeHi < -0.5 || slopeLo > 0.5;
  return { xs, atExp, today, expiry: exp1, be, spot, maxProfit: Math.max(...atExp), maxLoss: Math.min(...atExp),
    unlimitedProfit, unlimitedLoss,
    note: noIv.length ? `No "today" line: ${noIv.map((l) => l.symbol || l.strike).join(', ')} trade below their model value (no implied volatility).` : '' };
}

/** P&L of curve `ys` at spot S by linear interpolation on xs. */
export function valueAt(xs, ys, S) {
  if (S <= xs[0]) return ys[0];
  for (let i = 1; i < xs.length; i++) if (S <= xs[i]) return ys[i - 1] + (ys[i] - ys[i - 1]) * (S - xs[i - 1]) / (xs[i] - xs[i - 1]);
  return ys[ys.length - 1];
}
