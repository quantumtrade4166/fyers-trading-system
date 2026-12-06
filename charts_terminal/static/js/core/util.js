// Small shared helpers.

export class Emitter {
  constructor() { this.m = new Map(); }
  on(ev, fn) {
    if (!this.m.has(ev)) this.m.set(ev, new Set());
    this.m.get(ev).add(fn);
    return () => this.m.get(ev)?.delete(fn);
  }
  emit(ev, ...a) { (this.m.get(ev) || []).forEach((f) => { try { f(...a); } catch (e) { console.error(e); } }); }
}

export function el(tag, cls = '', text = '') {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text) e.textContent = text;
  return e;
}

export function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

export function decimalsOf(tick) {
  if (!tick || tick >= 1) return tick && Number.isInteger(tick) ? 0 : 2;
  const s = String(+tick.toFixed(8));
  const i = s.indexOf('.');
  return i < 0 ? 0 : s.length - i - 1;
}

const nf = new Map();
export function fmtNum(x, dec = 2) {
  if (x === null || x === undefined || Number.isNaN(x)) return '—';
  if (!nf.has(dec)) nf.set(dec, new Intl.NumberFormat('en-IN', { minimumFractionDigits: dec, maximumFractionDigits: dec }));
  return nf.get(dec).format(x);
}

export function fmtVol(v) {
  if (v === null || v === undefined) return '—';
  const a = Math.abs(v);
  if (a >= 1e7) return `${(v / 1e7).toFixed(2)} Cr`;
  if (a >= 1e5) return `${(v / 1e5).toFixed(2)} L`;
  if (a >= 1e3) return `${(v / 1e3).toFixed(1)} K`;
  return String(Math.round(v));
}

export function debounce(fn, ms) {
  let t;
  return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); };
}

export function downloadCanvas(canvas, name) {
  const a = document.createElement('a');
  a.download = name;
  a.href = canvas.toDataURL('image/png');
  a.click();
}

/** Close a popup when clicking outside of it or pressing Escape. Returns a remover. */
export function dismissable(node, onClose) {
  const click = (e) => { if (!node.contains(e.target)) close(); };
  const key = (e) => { if (e.key === 'Escape') close(); };
  const close = () => { document.removeEventListener('mousedown', click, true); document.removeEventListener('keydown', key, true); onClose(); };
  setTimeout(() => { document.addEventListener('mousedown', click, true); document.addEventListener('keydown', key, true); });
  return close;
}

/** A small floating menu under an anchor element. items: [{label, value, active, sep, header, hint}] */
export function popMenu(anchor, items, onPick, cls = '') {
  document.querySelectorAll('.pop-menu').forEach((m) => m._close?.());
  const m = el('div', `pop-menu ${cls}`);
  for (const it of items) {
    if (it.sep) { m.append(el('div', 'pm-sep')); continue; }
    if (it.header) { m.append(el('div', 'pm-head', it.header)); continue; }
    const r = el('div', `pm-item${it.active ? ' on' : ''}`);
    r.innerHTML = `<span>${esc(it.label)}</span>${it.hint ? `<span class="pm-hint">${esc(it.hint)}</span>` : ''}`;
    r.onclick = () => { close(); onPick(it.value, it); };
    if (it.extra) r.append(it.extra);
    m.append(r);
  }
  document.body.append(m);
  const r = anchor.getBoundingClientRect();
  m.style.left = `${Math.min(r.left, innerWidth - m.offsetWidth - 8)}px`;
  m.style.top = `${r.bottom + 4}px`;
  if (r.bottom + 4 + m.offsetHeight > innerHeight) m.style.top = `${Math.max(8, r.top - m.offsetHeight - 4)}px`;
  const close = dismissable(m, () => m.remove());
  m._close = close;
  return m;
}

export function toast(text, kind = 'info', ms = 3500) {
  let host = document.querySelector('.toasts');
  if (!host) { host = el('div', 'toasts'); document.body.append(host); }
  const t = el('div', `toast ${kind}`, text);
  host.append(t);
  setTimeout(() => t.remove(), ms);
}
