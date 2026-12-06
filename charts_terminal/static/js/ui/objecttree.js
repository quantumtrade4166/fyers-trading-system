// Object tree: every drawing on the active chart's symbol — select, show/hide, lock, delete, reorder.
import { TOOL } from '../draw/tools.js';
import { DRAW_ICONS } from './drawicons.js';
import { el, esc } from '../core/util.js';

export class ObjectTree {
  constructor(host, getLayer) {
    this.getLayer = getLayer;
    this.root = el('div', 'side-panel otree');
    host.append(this.root);
  }

  render() {
    const L = this.getLayer();
    const items = L?.items || [];
    this.root.innerHTML = `<div class="ot-head"><span>Object tree</span><span class="ot-count">${items.length}</span></div>`;
    if (!items.length) { this.root.append(el('div', 'sp-empty', 'No drawings on this symbol yet. Pick a tool on the left toolbar.')); return; }
    const list = el('div', 'ot-list');
    [...items].reverse().forEach((d) => {
      const r = el('div', `ot-row${d.id === L.selected ? ' sel' : ''}${d.hidden ? ' off' : ''}`);
      const lbl = TOOL[d.type]?.label || d.type;
      r.innerHTML = `<span class="ot-ic">${DRAW_ICONS[d.type] || ''}</span><span class="ot-name">${esc(lbl)}${d.style.text ? ` · ${esc(d.style.text.slice(0, 20))}` : ''}</span>`;
      r.querySelector('.ot-ic').style.color = d.style.color;
      const mk = (icon, title, fn) => { const b = el('button', 'ot-btn'); b.innerHTML = DRAW_ICONS[icon]; b.title = title; b.onclick = (e) => { e.stopPropagation(); fn(); }; r.append(b); };
      mk(d.hidden ? 'eyeoff' : 'eye', d.hidden ? 'Show' : 'Hide', () => L.mutate(d.id, (x) => { x.hidden = !x.hidden; }));
      mk(d.locked ? 'lock' : 'unlock', d.locked ? 'Unlock' : 'Lock', () => L.mutate(d.id, (x) => { x.locked = !x.locked; }));
      mk('trash', 'Remove', () => L.remove(d.id));
      r.onclick = () => { if (!d.hidden) L.select(d.id); };
      list.append(r);
    });
    this.root.append(list);
  }
}
