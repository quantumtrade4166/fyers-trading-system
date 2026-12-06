// Geometry helpers for drawings (all in CSS pixels).

export const dist = (a, b) => Math.hypot(a.x - b.x, a.y - b.y);

/** Distance from p to segment ab. */
export function distSeg(p, a, b) {
  const dx = b.x - a.x, dy = b.y - a.y;
  const L = dx * dx + dy * dy;
  if (!L) return dist(p, a);
  let u = ((p.x - a.x) * dx + (p.y - a.y) * dy) / L;
  u = Math.max(0, Math.min(1, u));
  return Math.hypot(p.x - (a.x + u * dx), p.y - (a.y + u * dy));
}

/** The segment ab extended to the box [0,w]x[0,h] (left and/or right). Returns [a', b']. */
export function extend(a, b, extL, extR, w, h) {
  const dx = b.x - a.x, dy = b.y - a.y;
  if (!dx && !dy) return [a, b];
  const big = (w + h) * 4;
  const len = Math.hypot(dx, dy);
  const ux = dx / len, uy = dy / len;
  const a2 = extL ? { x: a.x - ux * big, y: a.y - uy * big } : a;
  const b2 = extR ? { x: b.x + ux * big, y: b.y + uy * big } : b;
  return [a2, b2];
}

export function inRect(p, a, b, pad = 0) {
  return p.x >= Math.min(a.x, b.x) - pad && p.x <= Math.max(a.x, b.x) + pad &&
    p.y >= Math.min(a.y, b.y) - pad && p.y <= Math.max(a.y, b.y) + pad;
}

export function nearRectEdge(p, a, b, tol) {
  const x0 = Math.min(a.x, b.x), x1 = Math.max(a.x, b.x), y0 = Math.min(a.y, b.y), y1 = Math.max(a.y, b.y);
  return distSeg(p, { x: x0, y: y0 }, { x: x1, y: y0 }) < tol || distSeg(p, { x: x0, y: y1 }, { x: x1, y: y1 }) < tol ||
    distSeg(p, { x: x0, y: y0 }, { x: x0, y: y1 }) < tol || distSeg(p, { x: x1, y: y0 }, { x: x1, y: y1 }) < tol;
}

export function setDash(ctx, dash, w) {
  ctx.setLineDash(dash === 1 ? [6 * Math.max(1, w / 1.5), 4 * Math.max(1, w / 1.5)] : dash === 2 ? [w, w * 2.5] : []);
}

export function withAlpha(color, a) {
  if (!color) return `rgba(41,98,255,${a})`;
  if (color.startsWith('#')) {
    let h = color.slice(1);
    if (h.length === 3) h = h.split('').map((c) => c + c).join('');
    const n = parseInt(h.slice(0, 6), 16);
    return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${a})`;
  }
  const m = /rgba?\(([^)]+)\)/.exec(color);
  if (m) { const p = m[1].split(',').map((x) => x.trim()); return `rgba(${p[0]},${p[1]},${p[2]},${a})`; }
  return color;
}

/** A label box: text at (x,y), anchored by align ('left'|'center'|'right') and baseline ('top'|'middle'|'bottom'). */
export function label(ctx, text, x, y, { color = '#fff', bg = null, align = 'left', base = 'middle', font = '12px Inter, Segoe UI, sans-serif', pad = 4, border = null } = {}) {
  ctx.save();
  ctx.font = font;
  const lines = String(text).split('\n');
  const lh = parseInt(font, 10) * 1.3 || 15;
  const w = Math.max(...lines.map((l) => ctx.measureText(l).width)) + pad * 2;
  const h = lines.length * lh + pad * 2 - (lh - parseInt(font, 10)) ;
  let bx = align === 'center' ? x - w / 2 : align === 'right' ? x - w : x;
  let by = base === 'middle' ? y - h / 2 : base === 'bottom' ? y - h : y;
  if (bg) {
    ctx.fillStyle = bg;
    roundRect(ctx, bx, by, w, h, 3);
    ctx.fill();
    if (border) { ctx.strokeStyle = border; ctx.lineWidth = 1; ctx.stroke(); }
  }
  ctx.fillStyle = color;
  ctx.textBaseline = 'top';
  lines.forEach((l, i) => ctx.fillText(l, bx + pad, by + pad + i * lh));
  ctx.restore();
  return { x: bx, y: by, w, h };
}

export function roundRect(ctx, x, y, w, h, r) {
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.arcTo(x + w, y, x + w, y + h, r);
  ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r);
  ctx.arcTo(x, y, x + w, y, r);
  ctx.closePath();
}

export function arrowHead(ctx, a, b, size) {
  const ang = Math.atan2(b.y - a.y, b.x - a.x);
  ctx.beginPath();
  ctx.moveTo(b.x, b.y);
  ctx.lineTo(b.x - size * Math.cos(ang - 0.45), b.y - size * Math.sin(ang - 0.45));
  ctx.lineTo(b.x - size * Math.cos(ang + 0.45), b.y - size * Math.sin(ang + 0.45));
  ctx.closePath();
  ctx.fill();
}

/** Least-squares line y = a + b*x over points; returns {a, b, sd, r}. */
export function linreg(xs, ys) {
  const n = xs.length;
  if (n < 2) return null;
  let sx = 0, sy = 0, sxx = 0, sxy = 0, syy = 0;
  for (let i = 0; i < n; i++) { sx += xs[i]; sy += ys[i]; sxx += xs[i] * xs[i]; sxy += xs[i] * ys[i]; syy += ys[i] * ys[i]; }
  const den = n * sxx - sx * sx;
  if (!den) return null;
  const b = (n * sxy - sx * sy) / den;
  const a = (sy - b * sx) / n;
  let ss = 0;
  for (let i = 0; i < n; i++) { const e = ys[i] - (a + b * xs[i]); ss += e * e; }
  const sd = Math.sqrt(ss / n);
  const rden = Math.sqrt(den * (n * syy - sy * sy));
  return { a, b, sd, r: rden ? (n * sxy - sx * sy) / rden : 0 };
}
