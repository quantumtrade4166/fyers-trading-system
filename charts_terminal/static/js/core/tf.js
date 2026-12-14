// Timeframes — the same rules as charts_terminal/aggregate.py, so a live bar built here
// matches the bar the server builds from history.
// Chart time t = IST wall-clock seconds (UTC epoch + 19,800).

export const DAY = 86400;

export const TF_GROUPS = [
  { label: 'Seconds', items: ['1S', '5S', '15S', '30S'] },
  { label: 'Minutes', items: ['1', '2', '3', '5', '10', '15', '30', '45'] },
  { label: 'Hours', items: ['60', '120', '180', '240'] },
  { label: 'Days', items: ['D', 'W', 'M'] },
];

const SESSION_OPEN = { NSE: 9 * 3600 + 15 * 60, NFO: 9 * 3600 + 15 * 60, BSE: 9 * 3600 + 15 * 60,
  BFO: 9 * 3600 + 15 * 60, MCX: 9 * 3600, CDS: 9 * 3600 };

/** Is chart time t inside the exchange's regular session? (same rule as integrity.py: pre-open
 *  auction prints and after-close updates make no intraday candle) */
export function inSession(t, exchange = 'NSE') {
  const tod = ((t % DAY) + DAY) % DAY;
  return tod >= (SESSION_OPEN[exchange] ?? SESSION_OPEN.NSE) && tod < (SESSION_CLOSE[exchange] ?? SESSION_CLOSE.NSE);
}

export function parseTf(text) {
  const s = String(text).trim().toUpperCase();
  const m = /^(\d+)?([SHDWM]?)$/.exec(s);
  if (!m || (m[1] === undefined && !m[2])) throw new Error(`bad timeframe ${text}`);
  const n = parseInt(m[1] || '1', 10);
  if (!(n > 0)) throw new Error(`bad timeframe ${text}`);
  const u = m[2] || '';
  if (u === 'S') return { kind: 's', n, text: `${n}S` };
  if (u === 'H') return { kind: 'm', n: n * 60, text: String(n * 60) };
  if (u === 'D') return { kind: 'D', n, text: n === 1 ? 'D' : `${n}D` };
  if (u === 'W') return { kind: 'W', n, text: n === 1 ? 'W' : `${n}W` };
  if (u === 'M') return { kind: 'M', n, text: n === 1 ? 'M' : `${n}M` };
  if (n >= 1440) throw new Error('use D for daily bars');
  return { kind: 'm', n, text: String(n) };
}

export function tfSeconds(tf) {
  return { s: tf.n, m: tf.n * 60, D: tf.n * DAY, W: tf.n * 7 * DAY, M: tf.n * 30 * DAY }[tf.kind];
}

export function tfLabel(text) {
  const tf = parseTf(text);
  if (tf.kind === 's') return `${tf.n}s`;
  if (tf.kind === 'm') return tf.n % 60 === 0 ? `${tf.n / 60}h` : `${tf.n}m`;
  return tf.n === 1 ? tf.kind : `${tf.n}${tf.kind}`;
}

export function tfLong(text) {
  const tf = parseTf(text);
  const pl = (n, w) => `${n} ${w}${n === 1 ? '' : 's'}`;
  if (tf.kind === 's') return pl(tf.n, 'second');
  if (tf.kind === 'm') return tf.n % 60 === 0 ? pl(tf.n / 60, 'hour') : pl(tf.n, 'minute');
  return pl(tf.n, { D: 'day', W: 'week', M: 'month' }[tf.kind]);
}

export function bucket(t, tf, exchange = 'NSE') {
  const day0 = t - (((t % DAY) + DAY) % DAY);
  if (tf.kind === 's') return t - (((t % tf.n) + tf.n) % tf.n);
  if (tf.kind === 'm') {
    const size = tf.n * 60;
    const op = SESSION_OPEN[exchange] ?? SESSION_OPEN.NSE;
    const k = Math.floor((t - day0 - op) / size);
    return day0 + op + k * size;
  }
  const days = Math.floor(day0 / DAY);
  if (tf.kind === 'D') return tf.n === 1 ? day0 : (days - (((days % tf.n) + tf.n) % tf.n)) * DAY;
  if (tf.kind === 'W') {
    let start = days - (((days + 3) % 7) + 7) % 7;
    if (tf.n > 1) { const wk = Math.floor((start - 4) / 7); start = 4 + (wk - (((wk % tf.n) + tf.n) % tf.n)) * 7; }
    return start * DAY;
  }
  if (tf.kind === 'M') {
    const d = new Date(day0 * 1000);
    let mi = d.getUTCFullYear() * 12 + d.getUTCMonth();
    mi -= ((mi % tf.n) + tf.n) % tf.n;
    return Date.UTC(Math.floor(mi / 12), mi % 12, 1) / 1000;
  }
  throw new Error('bad tf');
}

// chart time -> "Fri 04 Dec '26 09:15"
const WD = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const MO = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
export function fmtTime(t, withTime = true, withSec = false) {
  const d = new Date(t * 1000);
  const p = (x) => String(x).padStart(2, '0');
  let s = `${WD[d.getUTCDay()]} ${p(d.getUTCDate())} ${MO[d.getUTCMonth()]} '${String(d.getUTCFullYear()).slice(2)}`;
  if (withTime) s += ` ${p(d.getUTCHours())}:${p(d.getUTCMinutes())}${withSec ? ':' + p(d.getUTCSeconds()) : ''}`;
  return s;
}
export const MONTHS = MO;

export function nowChartTime() { return Math.floor(Date.now() / 1000) + 19800; }

const SESSION_CLOSE = { NSE: 15 * 3600 + 30 * 60, NFO: 15 * 3600 + 30 * 60, BSE: 15 * 3600 + 30 * 60,
  BFO: 15 * 3600 + 30 * 60, MCX: 23 * 3600 + 55 * 60, CDS: 17 * 3600 };
const nextWeekday = (day0) => { let d = day0 + DAY; while ([0, 6].includes(new Date(d * 1000).getUTCDay())) d += DAY; return d; };

/** The next k bar times after `t` (for plots drawn into the future, e.g. Ichimoku spans).
 *  Skips nights and weekends; exchange holidays are not known here, so a span may land on one. */
export function futureTimes(t, k, tf, exchange = 'NSE') {
  const out = [];
  let cur = t;
  for (let i = 0; i < k; i++) {
    const day0 = cur - (((cur % DAY) + DAY) % DAY);
    if (tf.kind === 's' || tf.kind === 'm') {
      const size = tf.kind === 's' ? tf.n : tf.n * 60;
      const op = SESSION_OPEN[exchange] ?? SESSION_OPEN.NSE, cl = SESSION_CLOSE[exchange] ?? SESSION_CLOSE.NSE;
      cur += size;
      if (cur - day0 >= cl || new Date(day0 * 1000).getUTCDay() % 6 === 0) cur = nextWeekday(day0) + op;
    } else if (tf.kind === 'D') {
      cur = day0; for (let j = 0; j < tf.n; j++) cur = nextWeekday(cur);
    } else if (tf.kind === 'W') cur += 7 * tf.n * DAY;
    else {
      const d = new Date(cur * 1000);
      cur = Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + tf.n, 1) / 1000;
    }
    out.push(cur);
  }
  return out;
}

/** Seconds until the bar now forming closes, or null when the market is shut (night, weekend; exchange holidays
 *  are not known here). `now` is chart time (IST read as UTC). Intraday bars count from the session open and the
 *  last one of the day ends at the close; D/W/M end at the session close of the day / Friday / last weekday. */
export function barCloseIn(tf, exchange = 'NSE', now = nowChartTime()) {
  const op = SESSION_OPEN[exchange] ?? SESSION_OPEN.NSE, cl = SESSION_CLOSE[exchange] ?? SESSION_CLOSE.NSE;
  const day0 = now - (((now % DAY) + DAY) % DAY), sec = now - day0;
  const wd = new Date(day0 * 1000).getUTCDay();
  if (wd === 0 || wd === 6 || sec < op || sec >= cl) return null;
  let end;
  if (tf.kind === 's' || tf.kind === 'm') {
    const size = tf.kind === 's' ? tf.n : tf.n * 60;
    end = day0 + Math.min(cl, op + (Math.floor((sec - op) / size) + 1) * size);
  } else if (tf.kind === 'D') {
    end = day0 + cl;
  } else if (tf.kind === 'W') {
    end = day0 + (5 - wd) * DAY + cl;
  } else {
    const d = new Date(day0 * 1000);
    let last = Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + 1, 0) / 1000;       // last calendar day
    while ([0, 6].includes(new Date(last * 1000).getUTCDay())) last -= DAY;
    end = last + cl;
  }
  return end - now;
}

/** 4:59 · 1:04:59 · 3d 04h */
export function fmtCountdown(s) {
  if (s === null || s < 0) return '';
  const p = (v) => String(v).padStart(2, '0');
  const d = Math.floor(s / DAY), h = Math.floor((s % DAY) / 3600), m = Math.floor((s % 3600) / 60), x = s % 60;
  if (d) return `${d}d ${p(h)}h`;
  return h ? `${h}:${p(m)}:${p(x)}` : `${p(m)}:${p(x)}`;
}
