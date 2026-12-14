// Left drawing toolbar: tool groups with flyout menus (the button keeps the last tool used in its
// group), magnet, stay-in-drawing-mode, lock all, hide all, remove all.
import { GROUPS, TOOL, SHORTCUTS } from '../draw/tools.js';
import { drawState } from '../draw/engine.js';
import { DRAW_ICONS } from './drawicons.js';
import { el, esc, dismissable } from '../core/util.js';

const CURSORS = [{ id: 'cross', label: 'Cross' }, { id: 'dot', label: 'Dot' }, { id: 'arrowcur', label: 'Arrow' }];
const KEY_OF = Object.fromEntries(Object.entries(SHORTCUTS).map(([k, v]) => [v, k]));

export class DrawBar {
  constructor(host, { onClearAll, getLayer, onCursor, getInds }) {
    this.getInds = getInds;
    this.onCursor = onCursor;
    this.host = host;
    this.onClearAll = onClearAll;
    this.getLayer = getLayer;
    this.lastInGroup = Object.fromEntries(GROUPS.map((g) => [g.id, g.tools[0]]));
    this.cursor = 'cross';
    this.render();
    drawState.events.on('change', () => this.refresh());
  }

  btn(icon, title, onClick, cls = '') {
    const b = el('button', `db-btn ${cls}`);
    b.innerHTML = DRAW_ICONS[icon] || '';
    b.title = title;
    b.onclick = onClick;
    return b;
  }

  render() {
    const h = this.host;
    h.innerHTML = '';
    // cursor
    const cur = this.wrapGroup('cursor', DRAW_ICONS[this.cursor], 'Cursor', () => {
      drawState.set({ tool: null });
      this.onCursor?.(this.cursor);
    }, (anchor) => this.flyout(anchor, CURSORS.map((c) => ({ id: c.id, label: c.label, icon: c.id })), (id) => {
      this.cursor = id; this.onCursor?.(id); drawState.set({ tool: null }); this.render();
    }));
    cur.dataset.group = 'cursor';
    h.append(cur);
    h.append(el('div', 'db-sep'));
    for (const g of GROUPS) {
      const id = this.lastInGroup[g.id];
      const w = this.wrapGroup(g.id, DRAW_ICONS[id], `${TOOL[id].label}${KEY_OF[id] ? ` (${KEY_OF[id]})` : ''}`,
        () => this.pick(this.lastInGroup[g.id]),
        (anchor) => this.flyout(anchor, g.tools.map((t) => ({ id: t, label: TOOL[t].label, icon: t, hint: KEY_OF[t] })), (t) => this.pick(t), g.label));
      w.dataset.group = g.id;
      h.append(w);
    }
    // volume profile: the main button shows / hides the visible-range profile on the active chart
    const vp = this.wrapGroup('vp', DRAW_ICONS.vprofile, 'Volume profile (visible range) — show / hide', () => this.toggleInd('vrvp'),
      (anchor) => this.flyout(anchor, [
        { id: 'ind:vrvp', label: `Visible range volume profile${this.hasInd('vrvp') ? '  ✓' : ''}`, icon: 'vprofile' },
        { id: 'ind:svp', label: `Session volume profile${this.hasInd('svp') ? '  ✓' : ''}`, icon: 'sessvp' },
        { id: 'fixedvp', label: TOOL.fixedvp.label + ' (draw)', icon: 'fixedvp' },
      ], (id) => (id.startsWith('ind:') ? this.toggleInd(id.slice(4)) : this.pick(id)), 'Volume profile'));
    vp.dataset.group = 'vp';
    h.append(vp);
    h.append(el('div', 'db-sep'));
    this.bMagnet = this.btn('magnet', 'Magnet mode: snap to open/high/low/close', () => drawState.set({ magnet: !drawState.magnet }));
    this.bStay = this.btn('stay', 'Stay in drawing mode (keep the tool after drawing)', () => drawState.set({ stay: !drawState.stay }));
    this.bLock = this.btn('lock', 'Lock all drawings', () => drawState.set({ lockAll: !drawState.lockAll }));
    this.bHide = this.btn('eye', 'Hide all drawings', () => drawState.set({ hideAll: !drawState.hideAll }));
    this.bTrash = this.btn('trash', 'Remove all drawings on this symbol', () => this.onClearAll());
    h.append(this.bMagnet, this.bStay, this.bLock, this.bHide, this.bTrash);
    this.refresh();
  }

  wrapGroup(gid, icon, title, onMain, onMore) {
    const w = el('div', 'db-group');
    const b = el('button', 'db-btn');
    b.innerHTML = icon;
    b.title = title;
    b.onclick = onMain;
    const more = el('button', 'db-more');
    more.innerHTML = '<svg viewBox="0 0 6 10" width="6" height="10"><path d="M1 1l4 4-4 4" stroke="currentColor" fill="none"/></svg>';
    more.title = 'More tools';
    more.onclick = (e) => { e.stopPropagation(); onMore(w); };
    w.append(b, more);
    return w;
  }

  flyout(anchor, items, onPick, title = '') {
    document.querySelectorAll('.db-fly').forEach((x) => x._close?.());
    const m = el('div', 'db-fly pop-menu');
    if (title) m.append(el('div', 'pm-head', title));
    for (const it of items) {
      const r = el('div', `pm-item${drawState.tool === it.id ? ' on' : ''}`);
      r.innerHTML = `${DRAW_ICONS[it.icon] || ''}<span>${esc(it.label)}</span>${it.hint ? `<span class="pm-hint">${it.hint}</span>` : ''}`;
      r.onclick = () => { close(); onPick(it.id); };
      m.append(r);
    }
    document.body.append(m);
    const r = anchor.getBoundingClientRect();
    m.style.left = `${r.right + 4}px`;
    m.style.top = `${Math.min(r.top, innerHeight - m.offsetHeight - 8)}px`;
    const close = dismissable(m, () => m.remove());
    m._close = close;
  }

  pick(toolId) {
    const g = GROUPS.find((x) => x.tools.includes(toolId));
    if (g) this.lastInGroup[g.id] = toolId;
    drawState.set({ tool: drawState.tool === toolId ? null : toolId });
    this.render();
  }

  hasInd(id) { return !!this.getInds?.()?.list.some((I) => I.id === id); }
  toggleInd(id) {
    const IM = this.getInds?.();
    if (!IM) return;
    const I = IM.list.find((x) => x.id === id);
    if (I) IM.remove(I.uid); else IM.add(id);
    this.refresh();
  }

  refresh() {
    this.host.querySelectorAll('.db-group').forEach((w) => {
      const gid = w.dataset.group;
      const on = gid === 'cursor' ? !drawState.tool : gid === 'vp' ? (this.hasInd('vrvp') || drawState.tool === 'fixedvp')
        : (drawState.tool && GROUPS.find((g) => g.id === gid)?.tools.includes(drawState.tool));
      w.classList.toggle('on', !!on);
    });
    this.bMagnet?.classList.toggle('on', drawState.magnet);
    this.bStay?.classList.toggle('on', drawState.stay);
    if (this.bLock) { this.bLock.classList.toggle('on', drawState.lockAll); this.bLock.innerHTML = DRAW_ICONS[drawState.lockAll ? 'lock' : 'unlock']; }
    if (this.bHide) { this.bHide.classList.toggle('on', drawState.hideAll); this.bHide.innerHTML = DRAW_ICONS[drawState.hideAll ? 'eyeoff' : 'eye']; }
  }
}
