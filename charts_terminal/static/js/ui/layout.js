// Multi-chart layouts: a tree of rows / columns whose leaves hold charts, with draggable dividers.
// A tree is either a leaf (chart slot number) or { d: 'row' | 'col', c: [children] }.
import { el } from '../core/util.js';

const R = (...c) => ({ d: 'row', c }), C = (...c) => ({ d: 'col', c });
export const LAYOUTS = [
  { id: '1', n: 1, tree: 0, label: '1 chart' },
  { id: '2h', n: 2, tree: R(0, 1), label: '2 side by side' },
  { id: '2v', n: 2, tree: C(0, 1), label: '2 stacked' },
  { id: '3h', n: 3, tree: R(0, 1, 2), label: '3 side by side' },
  { id: '3v', n: 3, tree: C(0, 1, 2), label: '3 stacked' },
  { id: '3l', n: 3, tree: R(0, C(1, 2)), label: '1 big left, 2 right' },
  { id: '3t', n: 3, tree: C(0, R(1, 2)), label: '1 big top, 2 below' },
  { id: '4', n: 4, tree: C(R(0, 1), R(2, 3)), label: '2 × 2 grid' },
  { id: '4h', n: 4, tree: R(0, 1, 2, 3), label: '4 side by side' },
  { id: '4l', n: 4, tree: R(0, C(1, 2, 3)), label: '1 big left, 3 right' },
  { id: '6', n: 6, tree: C(R(0, 1, 2), R(3, 4, 5)), label: '3 × 2 grid' },
  { id: '6v', n: 6, tree: R(C(0, 1, 2), C(3, 4, 5)), label: '2 × 3 grid' },
  { id: '8', n: 8, tree: C(R(0, 1, 2, 3), R(4, 5, 6, 7)), label: '4 × 2 grid' },
];
export const LAYOUT = Object.fromEntries(LAYOUTS.map((l) => [l.id, l]));

/** Small SVG picture of a layout. */
export function layoutIcon(id, size = 22) {
  const rects = [];
  const walk = (t, x, y, w, h) => {
    if (typeof t === 'number') { rects.push([x, y, w, h]); return; }
    const k = t.c.length;
    t.c.forEach((ch, i) => (t.d === 'row' ? walk(ch, x + (w / k) * i, y, w / k, h) : walk(ch, x, y + (h / k) * i, w, h / k)));
  };
  walk(LAYOUT[id].tree, 2, 3, 20, 16);
  return `<svg viewBox="0 0 24 22" width="${size}" height="${size}" fill="none" stroke="currentColor" stroke-width="1.1">${
    rects.map(([x, y, w, h]) => `<rect x="${(x + 0.8).toFixed(2)}" y="${(y + 0.8).toFixed(2)}" width="${(w - 1.6).toFixed(2)}" height="${(h - 1.6).toFixed(2)}" rx="1"/>`).join('')}</svg>`;
}

/** Builds the nested flex boxes for one layout. Returns the leaf cells (index = chart slot). */
export function buildLayout(host, id, ratios = {}, onResize = () => {}) {
  host.innerHTML = '';
  const cells = [];
  const make = (t, path) => {
    if (typeof t === 'number') { const c = el('div', 'lay-cell'); c.dataset.slot = t; cells[t] = c; return c; }
    const box = el('div', `lay-${t.d}`);
    const r = ratios[path] && ratios[path].length === t.c.length ? ratios[path] : t.c.map(() => 1);
    const kids = t.c.map((ch, i) => {
      const k = make(ch, `${path}.${i}`);
      k.style.flex = `${r[i]} 1 0`;
      return k;
    });
    kids.forEach((k, i) => {
      if (i) box.append(gutter(t.d, kids[i - 1], k, () => {
        ratios[path] = kids.map((x) => parseFloat(x.style.flexGrow) || 1);
        onResize(ratios);
      }));
      box.append(k);
    });
    return box;
  };
  const root = make(LAYOUT[id].tree, 'r');
  root.classList.add('lay-root');
  host.append(root);
  return cells;
}

function gutter(dir, a, b, done) {
  const g = el('div', `lay-gutter ${dir}`);
  g.onpointerdown = (e) => {
    e.preventDefault();
    const ra = a.getBoundingClientRect(), rb = b.getBoundingClientRect();
    const total = dir === 'row' ? ra.width + rb.width : ra.height + rb.height;
    const ga = parseFloat(a.style.flexGrow) || 1, gb = parseFloat(b.style.flexGrow) || 1;
    const start = dir === 'row' ? e.clientX : e.clientY;
    const sizeA = dir === 'row' ? ra.width : ra.height;
    g.classList.add('drag');
    const mv = (ev) => {
      const d = (dir === 'row' ? ev.clientX : ev.clientY) - start;
      const na = Math.max(80, Math.min(total - 80, sizeA + d));
      const sum = ga + gb;
      a.style.flexGrow = String((na / total) * sum);
      b.style.flexGrow = String(((total - na) / total) * sum);
    };
    const up = () => { g.classList.remove('drag'); window.removeEventListener('pointermove', mv); window.removeEventListener('pointerup', up); done(); };
    window.addEventListener('pointermove', mv);
    window.addEventListener('pointerup', up);
  };
  g.ondblclick = () => { a.style.flexGrow = b.style.flexGrow = String(((parseFloat(a.style.flexGrow) || 1) + (parseFloat(b.style.flexGrow) || 1)) / 2); done(); };
  return g;
}
