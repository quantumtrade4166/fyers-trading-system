// Trading-time clock for drawings (pure; tested by static/tests/run_timemap.mjs).
// Beyond the loaded candles a drawing's anchor has no bar to sit on, so its position is extrapolated.
// Counting calendar seconds there put a daily-chart line in the wrong place on intraday charts (nights and
// weekends counted as bars: ~4x too far). This counts only session time on weekdays instead, so a drawing
// keeps its candles and its slope on every timeframe. Exchange holidays are not known here (one bar off
// per holiday at most, and only outside the loaded data).
// Chart time = IST wall clock as epoch seconds (UTC numbers read as IST).

const SESS = {                       // exchange -> [open, close] in seconds after midnight IST
  MCX: [9 * 3600, 23 * 3600 + 55 * 60], CDS: [9 * 3600, 17 * 3600], BCD: [9 * 3600, 17 * 3600],
};
const DEF = [9 * 3600 + 15 * 60, 15 * 3600 + 30 * 60];
const PREFIX = [0, 1, 2, 2, 2, 3, 4, 5];   // weekdays among the first k days of a week starting Thursday (1-Jan-1970)
const POS = [0, 1, 4, 5, 6];               // day offsets of those weekdays (Thu, Fri, Mon, Tue, Wed)

export function sessionOf(exchange) { return SESS[exchange] || DEF; }

const weekdaysBefore = (day) => Math.floor(day / 7) * 5 + PREFIX[((day % 7) + 7) % 7];

/** Trading seconds from 1-Jan-1970 to chart time t (session time on weekdays only). */
export function tradingSecs(t, [open, close]) {
  const len = close - open;
  const day = Math.floor(t / 86400);
  const wd = ((day % 7) + 7) % 7;
  const inDay = PREFIX[wd + 1] > PREFIX[wd] ? Math.min(len, Math.max(0, t - day * 86400 - open)) : 0;
  return weekdaysBefore(day) * len + inDay;
}

/** Inverse of tradingSecs: the chart time of trading second s. */
export function fromTradingSecs(s, [open, close]) {
  const len = close - open;
  const k = Math.floor(s / len), off = s - k * len;
  const day = Math.floor(k / 5) * 7 + POS[((k % 5) + 5) % 5];
  return day * 86400 + open + off;
}

/** Trading seconds in one bar of this timeframe ({kind, n} as core/tf.js parses it). */
export function barTradingSecs(tf, [open, close]) {
  const len = close - open;
  return { s: tf.n, m: tf.n * 60, D: tf.n * len, W: tf.n * 5 * len, M: tf.n * 21 * len }[tf.kind] || 60;
}
