// Drawing tools. Each drawing stores anchors in chart time + price ({t, p}), so it stays on the same
// candles when you zoom, scroll, or change timeframe. P = anchors converted to pixels for this frame.
// M = helpers from the engine (x/y mapping, logical index, bars, price format, canvas size).
import { profileOf } from '../vp/calc.js';
import { paintProfile } from '../vp/render.js';
import { dist, distSeg, extend, inRect, nearRectEdge, setDash, withAlpha, label, arrowHead, linreg } from './geom.js';

const TOL = 6;
export const FIB_RETR = [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1, 1.618, 2.618, 3.618, 4.236];
export const FIB_ON = [true, true, true, true, true, true, true, true, false, false, false];
const FIB_COLORS = ['#787b86', '#f23645', '#ff9800', '#4caf50', '#089981', '#00bcd4', '#787b86', '#2962ff', '#f23645', '#9c27b0', '#e91e63'];
const FAN_LEVELS = [0.236, 0.382, 0.5, 0.618, 0.786];
const ARC_LEVELS = [0.236, 0.382, 0.5, 0.618, 0.786, 1];
const TIME_ZONES = [0, 1, 2, 3, 5, 8, 13, 21, 34, 55, 89, 144, 233];
const GANN = [[1, 8], [1, 4], [1, 3], [1, 2], [1, 1], [2, 1], [3, 1], [4, 1], [8, 1]];

function stroke(ctx, d, sel, w = d.style.width) {
  const o = d.style.lineOpacity;
  ctx.strokeStyle = o === undefined || o >= 1 ? d.style.color : withAlpha(d.style.color, o);
  ctx.lineWidth = w;
  setDash(ctx, d.style.dash, w);
}
function seg(ctx, a, b) { ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke(); }
function nearAny(p, segs) { return segs.some(([a, b]) => distSeg(p, a, b) < TOL); }
const fillOf = (d) => withAlpha(d.style.fill || d.style.color, d.style.fillOpacity ?? 0.15);

/** Levels as [{v, on, color}] — user-editable in the settings dialog. */
export function fibLevels(d) {
  return d.style.levels || FIB_RETR.map((v, i) => ({ v, on: FIB_ON[i], color: FIB_COLORS[i] }));
}

// ── line family ────────────────────────────────────────────────────────────
function lineTool(id, label_, opts) {
  return {
    id, label: label_, group: 'lines', n: 2, defaults: { extL: !!opts.extL, extR: !!opts.extR, arrow: !!opts.arrow, showInfo: false },
    draw(ctx, P, d, M) {
      const [a, b] = extend(P[0], P[1], d.style.extL, d.style.extR, M.w, M.h);
      stroke(ctx, d); seg(ctx, a, b);
      if (d.style.arrow) { ctx.fillStyle = d.style.color; arrowHead(ctx, P[0], P[1], 8 + d.style.width * 2); }
      if (d.style.showInfo || M.selected) {
        const dp = d.pts[1].p - d.pts[0].p;
        const bars = Math.round(M.l(d.pts[1].t) - M.l(d.pts[0].t));
        if (d.style.showInfo) label(ctx, `${M.fmt(dp)} (${(dp / d.pts[0].p * 100).toFixed(2)}%) · ${bars} bars`,
          P[1].x + 8, P[1].y, { color: '#fff', bg: withAlpha(d.style.color, 0.85) });
      }
    },
    hit(p, P, d, M) { const [a, b] = extend(P[0], P[1], d.style.extL, d.style.extR, M.w, M.h); return distSeg(p, a, b) < TOL; },
  };
}

const horizontal = {
  id: 'hline', label: 'Horizontal line', group: 'lines', n: 1, defaults: { showPrice: true },
  draw(ctx, P, d, M) { stroke(ctx, d); seg(ctx, { x: 0, y: P[0].y }, { x: M.w, y: P[0].y });
    if (d.style.text) label(ctx, d.style.text, M.w - 70, P[0].y - 2, { color: d.style.color, base: 'bottom', align: 'right' }); },
  hit: (p, P) => Math.abs(p.y - P[0].y) < TOL,
  axis: (d) => [{ p: d.pts[0].p }],
};
const hray = {
  id: 'hray', label: 'Horizontal ray', group: 'lines', n: 1,
  draw(ctx, P, d, M) { stroke(ctx, d); seg(ctx, P[0], { x: M.w, y: P[0].y }); },
  hit: (p, P) => Math.abs(p.y - P[0].y) < TOL && p.x >= P[0].x - TOL,
  axis: (d) => [{ p: d.pts[0].p }],
};
const vline = {
  id: 'vline', label: 'Vertical line', group: 'lines', n: 1,
  draw(ctx, P, d, M) { stroke(ctx, d); seg(ctx, { x: P[0].x, y: 0 }, { x: P[0].x, y: M.h }); },
  hit: (p, P) => Math.abs(p.x - P[0].x) < TOL,
  axisT: (d) => [{ t: d.pts[0].t }],
};
const crossline = {
  id: 'crossline', label: 'Cross line', group: 'lines', n: 1,
  draw(ctx, P, d, M) { stroke(ctx, d); seg(ctx, { x: P[0].x, y: 0 }, { x: P[0].x, y: M.h }); seg(ctx, { x: 0, y: P[0].y }, { x: M.w, y: P[0].y }); },
  hit: (p, P) => Math.abs(p.x - P[0].x) < TOL || Math.abs(p.y - P[0].y) < TOL,
  axis: (d) => [{ p: d.pts[0].p }], axisT: (d) => [{ t: d.pts[0].t }],
};

function channelLines(P) {
  const [a, b, c] = P;
  const dx = b.x - a.x;
  const yAt = dx ? a.y + ((c.x - a.x) * (b.y - a.y)) / dx : a.y;
  const off = c.y - yAt;
  return { a, b, a2: { x: a.x, y: a.y + off }, b2: { x: b.x, y: b.y + off }, off };
}
const channel = {
  id: 'channel', label: 'Parallel channel', group: 'lines', n: 3, defaults: { fillOpacity: 0.12, extL: false, extR: false },
  draw(ctx, P, d, M) {
    if (P.length < 3) { stroke(ctx, d); seg(ctx, P[0], P[1] || P[0]); return; }
    const { a, b, a2, b2 } = channelLines(P);
    const [e1, e2] = extend(a, b, d.style.extL, d.style.extR, M.w, M.h);
    const [f1, f2] = extend(a2, b2, d.style.extL, d.style.extR, M.w, M.h);
    ctx.fillStyle = fillOf(d);
    ctx.beginPath(); ctx.moveTo(e1.x, e1.y); ctx.lineTo(e2.x, e2.y); ctx.lineTo(f2.x, f2.y); ctx.lineTo(f1.x, f1.y); ctx.closePath(); ctx.fill();
    stroke(ctx, d); seg(ctx, e1, e2); seg(ctx, f1, f2);
    ctx.globalAlpha = 0.6; ctx.lineWidth = 1; setDash(ctx, 1, 1);
    seg(ctx, { x: (e1.x + f1.x) / 2, y: (e1.y + f1.y) / 2 }, { x: (e2.x + f2.x) / 2, y: (e2.y + f2.y) / 2 });
    ctx.globalAlpha = 1;
  },
  hit(p, P, d, M) {
    if (P.length < 3) return distSeg(p, P[0], P[1]) < TOL;
    const { a, b, a2, b2 } = channelLines(P);
    return nearAny(p, [extend(a, b, d.style.extL, d.style.extR, M.w, M.h), extend(a2, b2, d.style.extL, d.style.extR, M.w, M.h)]);
  },
  handles(P) { if (P.length < 3) return P; const { a2, b2 } = channelLines(P); return [P[0], P[1], { x: (a2.x + b2.x) / 2, y: (a2.y + b2.y) / 2 }]; },
};

const regression = {
  id: 'regression', label: 'Regression trend', group: 'lines', n: 2, defaults: { dev: 2, extR: false, fillOpacity: 0.08 },
  calc(d, M) {
    const [t0, t1] = [Math.min(d.pts[0].t, d.pts[1].t), Math.max(d.pts[0].t, d.pts[1].t)];
    const bars = M.bars.filter((b) => b[0] >= t0 && b[0] <= t1);
    if (bars.length < 2) return null;
    const xs = bars.map((b) => M.l(b[0]));
    const r = linreg(xs, bars.map((b) => b[4]));
    return r && { ...r, l0: xs[0], l1: xs[xs.length - 1], n: bars.length };
  },
  draw(ctx, P, d, M) {
    const r = this.calc(d, M);
    if (!r) { stroke(ctx, d); seg(ctx, P[0], P[1]); return; }
    const k = d.style.dev ?? 2;
    const l1 = d.style.extR ? M.lFromX(M.w) : r.l1;
    const pt = (l, off) => ({ x: M.xl(l), y: M.y(r.a + r.b * l + off) });
    const lines = [[pt(r.l0, 0), pt(l1, 0)], [pt(r.l0, k * r.sd), pt(l1, k * r.sd)], [pt(r.l0, -k * r.sd), pt(l1, -k * r.sd)]];
    ctx.fillStyle = fillOf(d);
    ctx.beginPath(); ctx.moveTo(lines[1][0].x, lines[1][0].y); ctx.lineTo(lines[1][1].x, lines[1][1].y);
    ctx.lineTo(lines[2][1].x, lines[2][1].y); ctx.lineTo(lines[2][0].x, lines[2][0].y); ctx.closePath(); ctx.fill();
    stroke(ctx, d); seg(ctx, ...lines[0]);
    ctx.lineWidth = 1; seg(ctx, ...lines[1]); seg(ctx, ...lines[2]);
    if (M.selected) label(ctx, `r ${r.r.toFixed(3)} · σ ${M.fmt(r.sd)} · ${r.n} bars`, lines[2][1].x, lines[2][1].y + 10, { color: d.style.color, align: 'right', base: 'top' });
    d._reg = lines;
  },
  hit(p, P, d) { return d._reg ? nearAny(p, d._reg) : distSeg(p, P[0], P[1]) < TOL; },
};

// ── fibonacci ──────────────────────────────────────────────────────────────
const fibRetr = {
  id: 'fib', label: 'Fib retracement', group: 'fib', n: 2, defaults: { extL: false, extR: false, showPrices: true, fillOpacity: 0.07, reverse: false },
  draw(ctx, P, d, M) {
    const [p0, p1] = d.style.reverse ? [d.pts[1].p, d.pts[0].p] : [d.pts[0].p, d.pts[1].p];
    const x0 = d.style.extL ? 0 : Math.min(P[0].x, P[1].x);
    const x1 = d.style.extR ? M.w : Math.max(P[0].x, P[1].x);
    const lv = fibLevels(d).filter((x) => x.on).sort((a, b) => a.v - b.v);
    let prevY = null;
    d._lines = [];
    for (const L of lv) {
      const price = p1 - (p1 - p0) * L.v;
      const y = M.y(price);
      if (prevY !== null) { ctx.fillStyle = withAlpha(L.color, d.style.fillOpacity ?? 0.07); ctx.fillRect(x0, prevY, x1 - x0, y - prevY); }
      prevY = y;
      ctx.strokeStyle = L.color; ctx.lineWidth = d.style.width; setDash(ctx, d.style.dash, d.style.width);
      seg(ctx, { x: x0, y }, { x: x1, y });
      d._lines.push([{ x: x0, y }, { x: x1, y }]);
      label(ctx, `${L.v}${d.style.showPrices ? ` (${M.fmt(price)})` : ''}`, x0 - 4, y, { color: L.color, align: 'right', font: '11px Inter, Segoe UI, sans-serif' });
    }
    ctx.globalAlpha = 0.5; stroke(ctx, d, false, 1); setDash(ctx, 1, 1); seg(ctx, P[0], P[1]); ctx.globalAlpha = 1;
  },
  hit(p, P, d) { return (d._lines && nearAny(p, d._lines)) || distSeg(p, P[0], P[1]) < TOL; },
};

const fibExt = {
  id: 'fibext', label: 'Trend-based fib extension', group: 'fib', n: 3, defaults: { extR: false, showPrices: true, fillOpacity: 0.07 },
  draw(ctx, P, d, M) {
    stroke(ctx, d, false, 1); setDash(ctx, 1, 1); seg(ctx, P[0], P[1]); if (P[2]) seg(ctx, P[1], P[2]);
    if (P.length < 3) return;
    const move = d.pts[1].p - d.pts[0].p;
    const x0 = P[2].x, x1 = d.style.extR ? M.w : P[2].x + Math.max(40, Math.abs(P[1].x - P[0].x));
    d._lines = [];
    let prevY = null;
    for (const L of fibLevels(d).filter((x) => x.on).sort((a, b) => a.v - b.v)) {
      const price = d.pts[2].p + move * L.v;
      const y = M.y(price);
      if (prevY !== null) { ctx.fillStyle = withAlpha(L.color, d.style.fillOpacity ?? 0.07); ctx.fillRect(x0, prevY, x1 - x0, y - prevY); }
      prevY = y;
      ctx.strokeStyle = L.color; ctx.lineWidth = d.style.width; setDash(ctx, d.style.dash, d.style.width);
      seg(ctx, { x: x0, y }, { x: x1, y });
      d._lines.push([{ x: x0, y }, { x: x1, y }]);
      label(ctx, `${L.v}${d.style.showPrices ? ` (${M.fmt(price)})` : ''}`, x0 - 4, y, { color: L.color, align: 'right', font: '11px Inter, Segoe UI, sans-serif' });
    }
  },
  hit(p, P, d) { return (d._lines && nearAny(p, d._lines)) || distSeg(p, P[0], P[1]) < TOL || (P[2] && distSeg(p, P[1], P[2]) < TOL); },
};

const fibFan = {
  id: 'fibfan', label: 'Fib speed resistance fan', group: 'fib', n: 2,
  draw(ctx, P, d, M) {
    d._lines = [];
    const dy = P[1].y - P[0].y;
    for (const [i, v] of [0, ...FAN_LEVELS, 1].entries()) {
      const tgt = { x: P[1].x, y: P[1].y - dy * v };
      const [a, b] = extend(P[0], tgt, false, true, M.w, M.h);
      ctx.strokeStyle = FIB_COLORS[i % FIB_COLORS.length]; ctx.lineWidth = d.style.width; setDash(ctx, d.style.dash, d.style.width);
      seg(ctx, a, b); d._lines.push([a, b]);
      label(ctx, String(v), P[1].x + 4, tgt.y, { color: ctx.strokeStyle, font: '11px Inter, Segoe UI, sans-serif' });
    }
    stroke(ctx, d, false, 1); setDash(ctx, 1, 1); seg(ctx, P[0], P[1]);
  },
  hit(p, P, d) { return d._lines ? nearAny(p, d._lines) : distSeg(p, P[0], P[1]) < TOL; },
};

const fibChannel = {
  id: 'fibchannel', label: 'Fib channel', group: 'fib', n: 3,
  draw(ctx, P, d, M) {
    if (P.length < 3) { stroke(ctx, d); seg(ctx, P[0], P[1]); return; }
    const { a, b, off } = channelLines(P);
    d._lines = [];
    for (const L of fibLevels(d).filter((x) => x.on)) {
      const a2 = { x: a.x, y: a.y + off * L.v }, b2 = { x: b.x, y: b.y + off * L.v };
      const [e1, e2] = extend(a2, b2, false, true, M.w, M.h);
      ctx.strokeStyle = L.color; ctx.lineWidth = d.style.width; setDash(ctx, d.style.dash, d.style.width);
      seg(ctx, e1, e2); d._lines.push([e1, e2]);
      label(ctx, String(L.v), a2.x - 4, a2.y, { color: L.color, align: 'right', font: '11px Inter, Segoe UI, sans-serif' });
    }
  },
  hit(p, P, d) { return d._lines ? nearAny(p, d._lines) : distSeg(p, P[0], P[1]) < TOL; },
  handles: channel.handles,
};

const fibArcs = {
  id: 'fibarcs', label: 'Fib speed resistance arcs', group: 'fib', n: 2,
  draw(ctx, P, d) {
    const r = dist(P[0], P[1]);
    const up = P[0].y < P[1].y;
    d._arcs = [];
    ARC_LEVELS.forEach((v, i) => {
      ctx.strokeStyle = FIB_COLORS[(i + 1) % FIB_COLORS.length]; ctx.lineWidth = d.style.width; setDash(ctx, d.style.dash, d.style.width);
      ctx.beginPath(); ctx.arc(P[1].x, P[1].y, r * v, up ? Math.PI : 0, up ? 2 * Math.PI : Math.PI); ctx.stroke();
      d._arcs.push(r * v);
      label(ctx, String(v), P[1].x, P[1].y + (up ? -r * v : r * v), { color: ctx.strokeStyle, align: 'center', base: up ? 'bottom' : 'top', font: '10px Inter, Segoe UI, sans-serif' });
    });
    stroke(ctx, d, false, 1); setDash(ctx, 1, 1); seg(ctx, P[0], P[1]);
  },
  hit(p, P, d) {
    const up = P[0].y < P[1].y;
    const onSide = up ? p.y <= P[1].y + TOL : p.y >= P[1].y - TOL;
    const r = dist(p, P[1]);
    return (onSide && (d._arcs || []).some((a) => Math.abs(a - r) < TOL)) || distSeg(p, P[0], P[1]) < TOL;
  },
};

const fibTime = {
  id: 'fibtime', label: 'Fib time zone', group: 'fib', n: 2,
  draw(ctx, P, d, M) {
    const l0 = M.l(d.pts[0].t), l1 = M.l(d.pts[1].t);
    d._xs = [];
    TIME_ZONES.forEach((k, i) => {
      const x = M.xl(l0 + (l1 - l0) * k);
      if (x === null || x < -5 || x > M.w + 5) return;
      ctx.strokeStyle = FIB_COLORS[i % FIB_COLORS.length]; ctx.lineWidth = d.style.width; setDash(ctx, d.style.dash, d.style.width);
      seg(ctx, { x, y: 0 }, { x, y: M.h });
      d._xs.push(x);
      label(ctx, String(k), x + 3, M.h - 14, { color: ctx.strokeStyle, font: '10px Inter, Segoe UI, sans-serif' });
    });
  },
  hit(p, P, d) { return (d._xs || []).some((x) => Math.abs(p.x - x) < TOL); },
};

// ── pitchforks & gann ──────────────────────────────────────────────────────
function pitchfork(id, label_, kind) {
  return {
    id, label: label_, group: 'gann', n: 3, defaults: { fillOpacity: 0.08 },
    draw(ctx, P, d, M) {
      stroke(ctx, d);
      if (P.length < 3) { seg(ctx, P[0], P[1]); return; }
      const [a, b, c] = P;
      const m = { x: (b.x + c.x) / 2, y: (b.y + c.y) / 2 };
      const s = kind === 'schiff' ? { x: a.x, y: (a.y + b.y) / 2 } : kind === 'mschiff' ? { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 } : a;
      const v = { x: m.x - s.x, y: m.y - s.y };
      const [m1, m2] = extend(s, m, false, true, M.w, M.h);
      const [u1, u2] = extend(b, { x: b.x + v.x, y: b.y + v.y }, false, true, M.w, M.h);
      const [l1, l2] = extend(c, { x: c.x + v.x, y: c.y + v.y }, false, true, M.w, M.h);
      ctx.fillStyle = fillOf(d);
      ctx.beginPath(); ctx.moveTo(u1.x, u1.y); ctx.lineTo(u2.x, u2.y); ctx.lineTo(l2.x, l2.y); ctx.lineTo(l1.x, l1.y); ctx.closePath(); ctx.fill();
      seg(ctx, m1, m2); seg(ctx, u1, u2); seg(ctx, l1, l2);
      ctx.lineWidth = 1; seg(ctx, b, c); if (s !== a) { setDash(ctx, 1, 1); seg(ctx, a, s); }
      d._lines = [[m1, m2], [u1, u2], [l1, l2], [b, c]];
    },
    hit(p, P, d) { return d._lines ? nearAny(p, d._lines) : distSeg(p, P[0], P[1]) < TOL; },
  };
}

const gannFan = {
  id: 'gannfan', label: 'Gann fan', group: 'gann', n: 2,
  draw(ctx, P, d, M) {
    const dx = P[1].x - P[0].x, dy = P[1].y - P[0].y;
    d._lines = [];
    GANN.forEach(([pr, tm], i) => {
      const tgt = { x: P[0].x + dx, y: P[0].y + (dy * pr) / tm };
      const [a, b] = extend(P[0], tgt, false, true, M.w, M.h);
      ctx.strokeStyle = FIB_COLORS[(i + 1) % FIB_COLORS.length]; ctx.lineWidth = pr === tm ? d.style.width + 0.5 : d.style.width;
      setDash(ctx, d.style.dash, d.style.width);
      seg(ctx, a, b); d._lines.push([a, b]);
      label(ctx, `${pr}x${tm}`, tgt.x + 4, tgt.y, { color: ctx.strokeStyle, font: '10px Inter, Segoe UI, sans-serif' });
    });
  },
  hit(p, P, d) { return d._lines ? nearAny(p, d._lines) : distSeg(p, P[0], P[1]) < TOL; },
};

// ── shapes ─────────────────────────────────────────────────────────────────
const rect = {
  id: 'rect', label: 'Rectangle', group: 'shapes', n: 2, defaults: { fillOpacity: 0.15 },
  draw(ctx, P, d) {
    const x = Math.min(P[0].x, P[1].x), y = Math.min(P[0].y, P[1].y), w = Math.abs(P[1].x - P[0].x), h = Math.abs(P[1].y - P[0].y);
    ctx.fillStyle = fillOf(d); ctx.fillRect(x, y, w, h);
    stroke(ctx, d); ctx.strokeRect(x, y, w, h);
    if (d.style.text) label(ctx, d.style.text, x + w / 2, y + h / 2, { color: d.style.color, align: 'center' });
  },
  hit(p, P, d) { return (d.style.fillOpacity > 0 && inRect(p, P[0], P[1])) || nearRectEdge(p, P[0], P[1], TOL); },
  handles(P) { return [P[0], P[1], { x: P[0].x, y: P[1].y }, { x: P[1].x, y: P[0].y }]; },
  moveHandle(d, i, a) {
    if (i < 2) d.pts[i] = a;
    else if (i === 2) { d.pts[0] = { t: a.t, p: d.pts[0].p }; d.pts[1] = { t: d.pts[1].t, p: a.p }; }
    else { d.pts[1] = { t: a.t, p: d.pts[1].p }; d.pts[0] = { t: d.pts[0].t, p: a.p }; }
  },
};
const circle = {
  id: 'circle', label: 'Circle', group: 'shapes', n: 2, defaults: { fillOpacity: 0.15 },
  draw(ctx, P, d) {
    const r = dist(P[0], P[1]);
    ctx.beginPath(); ctx.arc(P[0].x, P[0].y, r, 0, Math.PI * 2);
    ctx.fillStyle = fillOf(d); ctx.fill(); stroke(ctx, d); ctx.stroke();
  },
  hit(p, P, d) { const r = dist(P[0], P[1]), q = dist(p, P[0]); return Math.abs(q - r) < TOL || (d.style.fillOpacity > 0 && q < r); },
};
const brush = {
  id: 'brush', label: 'Brush', group: 'shapes', n: 0, defaults: { width: 2 },
  draw(ctx, P, d) {
    if (P.length < 2) return;
    stroke(ctx, d); ctx.lineJoin = 'round'; ctx.lineCap = 'round';
    ctx.beginPath(); ctx.moveTo(P[0].x, P[0].y); for (const q of P.slice(1)) ctx.lineTo(q.x, q.y); ctx.stroke();
  },
  hit(p, P) { for (let i = 1; i < P.length; i++) if (distSeg(p, P[i - 1], P[i]) < TOL) return true; return false; },
  handles: () => [],
};
const arrowTool = lineTool('arrow', 'Arrow', { arrow: true });

// ── measure & positions ────────────────────────────────────────────────────
function rangeTool(id, label_, mode) {
  return {
    id, label: label_, group: 'measure', n: 2, defaults: { fillOpacity: 0.18 },
    draw(ctx, P, d, M) {
      const [a, b] = d.pts;
      const up = b.p >= a.p;
      const col = mode === 'date' ? d.style.color : up ? '#2962ff' : '#f23645';
      const x = Math.min(P[0].x, P[1].x), y = Math.min(P[0].y, P[1].y), w = Math.abs(P[1].x - P[0].x), h = Math.abs(P[1].y - P[0].y);
      ctx.fillStyle = withAlpha(col, d.style.fillOpacity ?? 0.18); ctx.fillRect(x, y, w, h);
      ctx.strokeStyle = col; ctx.lineWidth = 1; ctx.setLineDash([]); ctx.fillStyle = col;
      const lines = [];
      if (mode !== 'date') { const mx = (P[0].x + P[1].x) / 2; seg(ctx, { x: mx, y: P[0].y }, { x: mx, y: P[1].y }); arrowHead(ctx, { x: mx, y: P[0].y }, { x: mx, y: P[1].y }, 7); }
      if (mode !== 'price') { const my = (P[0].y + P[1].y) / 2; seg(ctx, { x: P[0].x, y: my }, { x: P[1].x, y: my }); arrowHead(ctx, { x: P[0].x, y: my }, { x: P[1].x, y: my }, 7); }
      if (mode !== 'date') {
        const dp = b.p - a.p;
        lines.push(`${dp >= 0 ? '+' : ''}${M.fmt(dp)} (${((dp / a.p) * 100).toFixed(2)}%) · ${Math.round(Math.abs(dp) / (M.tick || 0.05))} ticks`);
      }
      if (mode !== 'price') {
        const nb = Math.round(M.l(b.t) - M.l(a.t));
        lines.push(`${nb} bars · ${M.span(Math.abs(b.t - a.t))}`);
        if (mode === 'both') {
          const t0 = Math.min(a.t, b.t), t1 = Math.max(a.t, b.t);
          const v = M.bars.reduce((s, r) => (r[0] >= t0 && r[0] <= t1 ? s + r[5] : s), 0);
          if (v) lines.push(`Vol ${M.vol(v)}`);
        }
      }
      label(ctx, lines.join('\n'), (P[0].x + P[1].x) / 2, up || mode === 'date' ? y - 6 : y + h + 6,
        { color: '#fff', bg: withAlpha(col, 0.9), align: 'center', base: up || mode === 'date' ? 'bottom' : 'top' });
    },
    hit(p, P) { return inRect(p, P[0], P[1]); },
  };
}

function positionTool(id, label_, long) {
  return {
    id, label: label_, group: 'measure', n: 1, defaults: { fillOpacity: 0.2, qty: 1 },
    init(d, M, at) {
      // entry = click; stop 40 px away, target 2R; 20 bars wide
      const yE = M.y(at.p);
      const stop = M.p(yE + (long ? 40 : -40)), target = M.p(yE + (long ? -80 : 80));
      const t1 = M.t(M.l(at.t) + 20);
      d.pts = [at, { t: t1, p: target }, { t: t1, p: stop }];
    },
    draw(ctx, P, d, M) {
      if (d.pts.length < 3) return;
      const e = d.pts[0].p, tg = d.pts[1].p, st = d.pts[2].p;
      const x0 = P[0].x, x1 = P[1].x, yE = P[0].y, yT = P[1].y, yS = P[2].y;
      const op = d.style.fillOpacity ?? 0.2;
      ctx.fillStyle = withAlpha('#089981', op); ctx.fillRect(Math.min(x0, x1), Math.min(yE, yT), Math.abs(x1 - x0), Math.abs(yT - yE));
      ctx.fillStyle = withAlpha('#f23645', op); ctx.fillRect(Math.min(x0, x1), Math.min(yE, yS), Math.abs(x1 - x0), Math.abs(yS - yE));
      // outcome on real bars after entry: which level was touched first
      const out = this.outcome(d, M);
      if (out) {
        const xe = M.x(out.t);
        ctx.fillStyle = withAlpha(out.win ? '#089981' : '#f23645', op + 0.15);
        ctx.fillRect(Math.min(x0, xe), Math.min(yE, out.win ? yT : yS), Math.abs(xe - x0), Math.abs((out.win ? yT : yS) - yE));
      }
      ctx.strokeStyle = '#787b86'; ctx.lineWidth = 1; ctx.setLineDash([]);
      seg(ctx, { x: x0, y: yE }, { x: x1, y: yE });
      const risk = Math.abs(e - st), reward = Math.abs(tg - e);
      const q = d.style.qty || 1;
      const pct = (v) => ((v / e) * 100).toFixed(2);
      const mid = (x0 + x1) / 2;
      label(ctx, `Target: ${M.fmt(tg - e)} (${pct(tg - e)}%) · ₹${M.fmt(reward * q)}`, mid, yT + (long ? -4 : 4),
        { color: '#fff', bg: '#089981', align: 'center', base: long ? 'bottom' : 'top' });
      label(ctx, `Stop: ${M.fmt(st - e)} (${pct(st - e)}%) · ₹${M.fmt(risk * q)}`, mid, yS + (long ? 4 : -4),
        { color: '#fff', bg: '#f23645', align: 'center', base: long ? 'top' : 'bottom' });
      label(ctx, `${long ? 'Long' : 'Short'} · Qty ${q} · R:R ${risk ? (reward / risk).toFixed(2) : '—'}${out ? (out.win ? ' · target hit' : ' · stop hit') : ''}`,
        mid, yE, { color: '#fff', bg: withAlpha('#2a2e39', 0.95), align: 'center' });
    },
    outcome(d, M) {
      const [en, tg, st] = d.pts;
      const t1 = Math.max(en.t, tg.t);
      for (const b of M.bars) {
        if (b[0] <= en.t || b[0] > t1) continue;
        const hitT = long ? b[2] >= tg.p : b[3] <= tg.p;
        const hitS = long ? b[3] <= st.p : b[2] >= st.p;
        if (hitS) return { win: false, t: b[0] };     // same bar: assume the stop first (conservative)
        if (hitT) return { win: true, t: b[0] };
      }
      return null;
    },
    hit(p, P) { return P.length >= 3 && inRect(p, { x: P[0].x, y: P[1].y }, { x: P[1].x, y: P[2].y }); },
    handles(P) { return P.length < 3 ? P : [P[0], { x: P[0].x, y: P[1].y }, { x: P[0].x, y: P[2].y }, { x: P[1].x, y: P[0].y }]; },
    moveHandle(d, i, a) {
      if (i === 0) { const dp = a.p - d.pts[0].p; d.pts[0] = a; d.pts[1].p += dp; d.pts[2].p += dp; }
      else if (i === 1) d.pts[1].p = a.p;
      else if (i === 2) d.pts[2].p = a.p;
      else { d.pts[1].t = a.t; d.pts[2].t = a.t; }
    },
  };
}

// ── annotation ─────────────────────────────────────────────────────────────
const text = {
  id: 'text', label: 'Text', group: 'text', n: 1, defaults: { text: 'Text', fontSize: 14, width: 1 },
  draw(ctx, P, d) {
    d._box = label(ctx, d.style.text || ' ', P[0].x, P[0].y, { color: d.style.color, base: 'bottom', font: `${d.style.fontSize || 14}px Inter, Segoe UI, sans-serif`,
      bg: d.style.bg ? withAlpha(d.style.bg, 0.9) : null });
  },
  hit(p, P, d) { const b = d._box; return b && p.x >= b.x && p.x <= b.x + b.w && p.y >= b.y && p.y <= b.y + b.h; },
  editText: true,
};
const callout = {
  id: 'callout', label: 'Callout', group: 'text', n: 2, defaults: { text: 'Callout', fontSize: 13, width: 1 },
  draw(ctx, P, d) {
    stroke(ctx, d, false, 1);
    if (P[1]) seg(ctx, P[0], P[1]);
    ctx.fillStyle = d.style.color; ctx.beginPath(); ctx.arc(P[0].x, P[0].y, 3, 0, Math.PI * 2); ctx.fill();
    const at = P[1] || P[0];
    d._box = label(ctx, d.style.text || ' ', at.x, at.y, { color: '#fff', bg: d.style.color, align: 'center', font: `${d.style.fontSize || 13}px Inter, Segoe UI, sans-serif`, pad: 6 });
  },
  hit(p, P, d) { const b = d._box; return (b && p.x >= b.x && p.x <= b.x + b.w && p.y >= b.y && p.y <= b.y + b.h) || (P[1] && distSeg(p, P[0], P[1]) < TOL); },
  editText: true,
};
const priceLabel = {
  id: 'pricelabel', label: 'Price label', group: 'text', n: 1, defaults: { width: 1 },
  draw(ctx, P, d, M) {
    const t = M.fmt(d.pts[0].p);
    ctx.fillStyle = d.style.color;
    ctx.beginPath(); ctx.moveTo(P[0].x, P[0].y); ctx.lineTo(P[0].x + 8, P[0].y - 10); ctx.lineTo(P[0].x + 8, P[0].y - 4); ctx.fill();
    d._box = label(ctx, t, P[0].x + 6, P[0].y - 8, { color: '#fff', bg: d.style.color, base: 'bottom' });
  },
  hit(p, P, d) { const b = d._box; return (b && p.x >= b.x && p.x <= b.x + b.w && p.y >= b.y && p.y <= b.y + b.h) || dist(p, P[0]) < TOL; },
};

// Fixed range volume profile: the profile of the real candles between two times.
function barIndex(bars, t, upper) {          // first bar with time >= t (upper: last bar with time <= t)
  let lo = 0, hi = bars.length;
  while (lo < hi) { const m = (lo + hi) >> 1; if (upper ? bars[m][0] <= t : bars[m][0] < t) lo = m + 1; else hi = m; }
  return upper ? lo - 1 : lo;
}
const fixedVP = {
  id: 'fixedvp', label: 'Fixed range volume profile', group: 'measure', n: 2,
  defaults: { rowMode: 'rows', rows: 24, vaPct: 70, volume: 'up/down', widthPct: 30, placement: 'left', opacity: 0.45,
    up: '#089981', dn: '#f23645', poc: '#f23645', va: '#2962ff', showPoc: true, showVA: true, extendPoc: false },
  draw(ctx, P, d, M) {
    const st = d.style, bars = M.bars;
    const t0 = Math.min(d.pts[0].t, d.pts[1].t), t1 = Math.max(d.pts[0].t, d.pts[1].t);
    const x0 = Math.min(P[0].x, P[1].x), x1 = Math.max(P[0].x, P[1].x);
    const i0 = barIndex(bars, t0, false), i1 = barIndex(bars, t1, true);
    const last = bars[bars.length - 1];
    const key = `${i0}|${i1}|${bars.length}|${i1 === bars.length - 1 ? `${last?.[4]}|${last?.[5]}` : ''}|${st.rowMode}|${st.rows}|${st.vaPct}|${M.tick}`;
    if (d._key !== key) {
      d._key = key;
      d._S = null;
      if (i1 >= i0) {
        const B = { o: [], h: [], l: [], c: [], v: [] };
        for (let i = i0; i <= i1; i++) { const b = bars[i]; B.o.push(b[1]); B.h.push(b[2]); B.l.push(b[3]); B.c.push(b[4]); B.v.push(b[5]); }
        d._S = B.v.some((v) => v > 0) ? profileOf(B, 0, B.v.length - 1, { mode: st.rowMode, size: st.rows, tick: M.tick, pct: st.vaPct / 100 }) : null;
        d._nb = i1 - i0 + 1;
      }
    }
    const S = d._S;
    if (!S) {
      const y = Math.min(P[0].y, P[1].y), h = Math.max(20, Math.abs(P[1].y - P[0].y));
      ctx.strokeStyle = '#787b86'; ctx.setLineDash([4, 3]); ctx.lineWidth = 1; ctx.strokeRect(x0, y, x1 - x0, h); ctx.setLineDash([]);
      label(ctx, i1 < i0 ? 'No bars in this range' : 'No volume data for this symbol', x0, y - 4, { color: '#d1d4dc', bg: 'rgba(42,46,57,0.9)', base: 'bottom' });
      d._box = { x0, x1, yTop: y, yBot: y + h };
      return;
    }
    const yTop = M.y(S.grid.lo + S.grid.n * S.grid.step), yBot = M.y(S.grid.lo);
    d._box = { x0, x1, yTop, yBot };
    ctx.fillStyle = withAlpha(st.va, M.selected ? 0.08 : 0.03);
    ctx.fillRect(x0, yTop, x1 - x0, yBot - yTop);
    paintProfile(ctx, S, { y: M.y, x0, x1, width: (x1 - x0) * st.widthPct / 100, placement: st.placement,
      colors: { up: st.up, dn: st.dn, poc: st.poc, va: st.va }, opacity: st.opacity, volMode: st.volume,
      showPoc: st.showPoc, showVA: st.showVA, linesX1: st.extendPoc ? M.w : x1 });
    if (M.selected) {
      ctx.strokeStyle = withAlpha(st.va, 0.6); ctx.setLineDash([4, 3]); ctx.lineWidth = 1;
      ctx.strokeRect(x0 + 0.5, yTop + 0.5, x1 - x0, yBot - yTop); ctx.setLineDash([]);
      label(ctx, `${d._nb} bars · Vol ${M.vol(S.total)} · POC ${M.fmt(S.poc)} · VAH ${M.fmt(S.vah)} · VAL ${M.fmt(S.val)}
estimated from candles (not exchange volume-at-price)`,
        x0, yTop - 4, { color: '#d1d4dc', bg: 'rgba(42,46,57,0.92)', base: 'bottom' });
    }
  },
  handles(P, d) { const yb = d._box ? d._box.yBot : P[0].y; return [{ x: P[0].x, y: yb }, { x: P[1].x, y: yb }]; },
  hit(p, P, d) {
    const b = d._box;
    return !!b && p.x >= b.x0 - 3 && p.x <= b.x1 + 3 && p.y >= Math.min(b.yTop, b.yBot) - 3 && p.y <= Math.max(b.yTop, b.yBot) + 3;
  },
};

export const TOOLS = [
  lineTool('trend', 'Trend line', {}), lineTool('ray', 'Ray', { extR: true }), lineTool('extended', 'Extended line', { extL: true, extR: true }),
  arrowTool, horizontal, hray, vline, crossline, channel, regression,
  fibRetr, fibExt, fibChannel, fibFan, fibArcs, fibTime,
  pitchfork('pitchfork', 'Pitchfork', 'andrews'), pitchfork('schiff', 'Schiff pitchfork', 'schiff'),
  pitchfork('mschiff', 'Modified Schiff pitchfork', 'mschiff'), gannFan,
  rect, circle, brush,
  positionTool('long', 'Long position', true), positionTool('short', 'Short position', false),
  rangeTool('pricerange', 'Price range', 'price'), rangeTool('daterange', 'Date range', 'date'), rangeTool('dprange', 'Date and price range', 'both'), fixedVP,
  text, callout, priceLabel,
];
export const TOOL = Object.fromEntries(TOOLS.map((t) => [t.id, t]));

export const GROUPS = [
  { id: 'lines', label: 'Lines', tools: ['trend', 'ray', 'extended', 'arrow', 'hline', 'hray', 'vline', 'crossline', 'channel', 'regression'] },
  { id: 'fib', label: 'Fibonacci', tools: ['fib', 'fibext', 'fibchannel', 'fibfan', 'fibarcs', 'fibtime'] },
  { id: 'gann', label: 'Pitchforks & Gann', tools: ['pitchfork', 'schiff', 'mschiff', 'gannfan'] },
  { id: 'shapes', label: 'Shapes', tools: ['rect', 'circle', 'brush'] },
  { id: 'text', label: 'Annotation', tools: ['text', 'callout', 'pricelabel'] },
  { id: 'measure', label: 'Forecasting & measurement', tools: ['long', 'short', 'pricerange', 'daterange', 'dprange', 'fixedvp'] },
];

export const SHORTCUTS = { 'Alt+T': 'trend', 'Alt+H': 'hline', 'Alt+J': 'hray', 'Alt+V': 'vline', 'Alt+C': 'crossline', 'Alt+F': 'fib' };
