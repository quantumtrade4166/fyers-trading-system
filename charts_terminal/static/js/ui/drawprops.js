// Floating style bar for the selected drawing + full settings dialog + inline text editor.
import { TOOL, fibLevels } from '../draw/tools.js';
import { DRAW_ICONS } from './drawicons.js';
import { el, esc, dismissable, fmtNum, decimalsOf } from '../core/util.js';
import { fmtTime } from '../core/tf.js';

export const PALETTE = ['#ffffff', '#d1d4dc', '#9598a1', '#787b86', '#5d606b', '#434651', '#2a2e39', '#000000',
  '#f23645', '#ff9800', '#ffeb3b', '#4caf50', '#089981', '#00bcd4', '#2962ff', '#673ab7', '#9c27b0', '#e91e63',
  '#f7525f', '#ffb74d', '#fff176', '#81c784', '#42bda8', '#4dd0e1', '#5b9cf6', '#9575cd', '#ba68c8', '#f06292'];
const FILL_TOOLS = new Set(['rect', 'circle', 'channel', 'regression', 'fib', 'fibext', 'pitchfork', 'schiff', 'mschiff', 'long', 'short', 'pricerange', 'daterange', 'dprange']);
// shapes whose border and background colours are separate (style.color = border, style.fill = background)
const BG_TOOLS = new Set(['rect', 'circle', 'channel', 'regression', 'pitchfork', 'schiff', 'mschiff']);
const EXT_TOOLS = new Set(['trend', 'ray', 'extended', 'arrow', 'channel', 'fib', 'fibext']);
const LEVEL_TOOLS = new Set(['fib', 'fibext', 'fibchannel']);

/** Colour + opacity picker popup. */
export function colorPicker(anchor, { color, opacity = null, onChange, title = '', opacityKey = 'fillOpacity', opacityLabel = 'Fill opacity' }) {
  document.querySelectorAll('.cp-pop').forEach((x) => x._close?.());
  const m = el('div', 'cp-pop pop-menu');
  if (title) m.append(el('div', 'pm-head', title));
  const grid = el('div', 'cp-grid');
  for (const c of PALETTE) {
    const s = el('button', `cp-sw${c.toLowerCase() === (color || '').toLowerCase() ? ' on' : ''}`);
    s.style.background = c;
    s.title = c;
    s.onclick = () => { onChange({ color: c }); m.querySelectorAll('.cp-sw').forEach((x) => x.classList.toggle('on', x === s)); };
    grid.append(s);
  }
  m.append(grid);
  const custom = el('label', 'cp-row');
  custom.innerHTML = `<span>Custom</span><input type="color" value="${/^#[0-9a-f]{6}$/i.test(color) ? color : '#2962ff'}">`;
  custom.querySelector('input').oninput = (e) => onChange({ color: e.target.value });
  m.append(custom);
  if (opacity !== null) {
    const row = el('label', 'cp-row');
    row.innerHTML = `<span>${opacityLabel}</span><input type="range" min="0" max="100" value="${Math.round(opacity * 100)}"><span class="cp-val">${Math.round(opacity * 100)}%</span>`;
    const inp = row.querySelector('input');
    inp.oninput = () => { row.querySelector('.cp-val').textContent = `${inp.value}%`; onChange({ [opacityKey]: inp.value / 100 }); };
    m.append(row);
  }
  document.body.append(m);
  const r = anchor.getBoundingClientRect();
  m.style.left = `${Math.min(r.left, innerWidth - m.offsetWidth - 8)}px`;
  m.style.top = `${r.bottom + 6}px`;
  m._close = dismissable(m, () => m.remove());
}

export class StyleBar {
  constructor(host, getLayer) {
    this.getLayer = getLayer;
    this.root = el('div', 'stylebar');
    this.root.style.display = 'none';
    host.append(this.root);
    this.d = null;
    // draggable by its grip
    this.pos = null;
  }

  show(d) {
    this.d = d;
    if (!d) { this.root.style.display = 'none'; return; }
    const tool = TOOL[d.type];
    const L = this.getLayer();
    const st = d.style;
    this.root.innerHTML = '';
    const grip = el('div', 'sb-grip');
    grip.title = 'Drag to move';
    grip.onpointerdown = (e) => this.startMove(e);
    this.root.append(grip);
    const sep = BG_TOOLS.has(d.type);
    const sw = el('button', 'sb-btn sb-color');
    sw.innerHTML = sep ? `${DRAW_ICONS.pen || ''}<span class="sb-bar" style="background:${esc(st.color)}"></span>`
      : `<span class="sb-swatch" style="background:${esc(st.color)}"></span>`;
    sw.title = sep ? 'Border colour' : 'Colour';
    const paint = () => { sw.querySelector('span').style.background = st.color; };
    const lineFader = !sep && !FILL_TOOLS.has(d.type) && !['text', 'pricelabel', 'fixedvp'].includes(d.type);
    sw.onclick = () => colorPicker(sw, { color: st.color, title: sep ? 'Border' : '',
      opacity: sep || lineFader ? (st.lineOpacity ?? 1) : FILL_TOOLS.has(d.type) ? (st.fillOpacity ?? 0.15) : null,
      opacityKey: sep || lineFader ? 'lineOpacity' : 'fillOpacity', opacityLabel: sep || lineFader ? 'Line opacity' : 'Fill opacity',
      onChange: (p) => {
        L.mutate(d.id, (x) => {
          if (sep && p.color && !x.style.fill) x.style.fill = x.style.color;   // the background keeps its colour
          Object.assign(x.style, p);
        });
        paint();
        sw.querySelector('span').style.opacity = st.lineOpacity ?? 1;
      } });
    if (d.type !== 'fixedvp') this.root.append(sw);
    if (sep) {
      const bg = el('button', 'sb-btn sb-color sb-bg');
      bg.innerHTML = `${DRAW_ICONS.bucket || ''}<span class="sb-bar" style="background:${esc(st.fill || st.color)};opacity:${Math.max(0.25, st.fillOpacity ?? 0.15)}"></span>`;
      bg.title = 'Background colour and opacity';
      bg.onclick = () => colorPicker(bg, { color: st.fill || st.color, opacity: st.fillOpacity ?? 0.15, title: 'Background',
        onChange: (p) => {
          L.mutate(d.id, (x) => { if (p.color) x.style.fill = p.color; if (p.fillOpacity !== undefined) x.style.fillOpacity = p.fillOpacity; });
          const bar = bg.querySelector('span');
          bar.style.background = st.fill || st.color; bar.style.opacity = Math.max(0.25, st.fillOpacity ?? 0.15);
        } });
      this.root.append(bg);
    }
    if (!['text', 'pricelabel', 'fixedvp'].includes(d.type)) {
      const wb = el('button', 'sb-btn sb-width', `${st.width}px`);
      wb.title = 'Line thickness';
      wb.onclick = () => { const w = (st.width % 4) + 1; L.mutate(d.id, (x) => { x.style.width = w; }); wb.textContent = `${w}px`; };
      const db = el('button', 'sb-btn sb-dash');
      const dashSvg = (k) => `<svg viewBox="0 0 24 10" width="24" height="10"><path d="M1 5h22" stroke="currentColor" stroke-width="2" stroke-dasharray="${k === 1 ? '5 3' : k === 2 ? '1.5 3' : ''}"/></svg>`;
      db.innerHTML = dashSvg(st.dash || 0);
      db.title = 'Line style (solid / dashed / dotted)';
      db.onclick = () => { const k = ((st.dash || 0) + 1) % 3; L.mutate(d.id, (x) => { x.style.dash = k; }); db.innerHTML = dashSvg(k); };
      this.root.append(wb, db);
    }
    if (tool.editText || d.type === 'hline' || d.type === 'rect') {
      const tb = el('button', 'sb-btn', 'T');
      tb.title = 'Edit text';
      tb.onclick = () => editText(L, d);
      this.root.append(tb);
    }
    const mk = (icon, title, fn, on = false) => { const b = el('button', `sb-btn${on ? ' on' : ''}`); b.innerHTML = DRAW_ICONS[icon]; b.title = title; b.onclick = fn; this.root.append(b); return b; };
    mk('gear', 'Settings', () => openSettings(L, d));
    mk(d.locked ? 'lock' : 'unlock', d.locked ? 'Unlock' : 'Lock', () => { L.mutate(d.id, (x) => { x.locked = !x.locked; }); this.show(L.current()); }, d.locked);
    mk('eyeoff', 'Hide (show it again from the object tree)', () => { L.mutate(d.id, (x) => { x.hidden = true; }); L.select(null); });
    mk('clone', 'Clone', () => L.clone(d.id));
    mk('trash', 'Remove (Delete)', () => L.remove(d.id));
    this.root.style.display = '';
    if (this.pos) { this.root.style.left = `${this.pos.x}px`; this.root.style.top = `${this.pos.y}px`; }
  }

  startMove(e) {
    const r0 = this.root.getBoundingClientRect(), host = this.root.parentElement.getBoundingClientRect();
    const dx = e.clientX - r0.left, dy = e.clientY - r0.top;
    const mv = (ev) => {
      this.pos = { x: Math.max(0, ev.clientX - host.left - dx), y: Math.max(0, ev.clientY - host.top - dy) };
      this.root.style.left = `${this.pos.x}px`; this.root.style.top = `${this.pos.y}px`; this.root.style.transform = 'none';
    };
    window.addEventListener('pointermove', mv);
    window.addEventListener('pointerup', () => window.removeEventListener('pointermove', mv), { once: true });
    e.preventDefault();
  }
}

/** Inline text editor for text-bearing drawings. */
export function editText(L, d) {
  document.querySelector('.txt-edit')?.remove();
  const back = el('div', 'modal-back txt-edit');
  back.innerHTML = `<div class="modal small"><div class="modal-head"><span>Text</span><button class="x">✕</button></div>
    <div class="modal-body"><textarea rows="4">${esc(d.style.text || '')}</textarea></div>
    <div class="modal-foot"><button class="btn cancel">Cancel</button><button class="btn primary">OK</button></div></div>`;
  document.body.append(back);
  const ta = back.querySelector('textarea');
  const close = () => back.remove();
  const ok = () => { const v = ta.value; close(); L.mutate(d.id, (x) => { x.style.text = v; }); };
  back.querySelector('.x').onclick = close;
  back.querySelector('.cancel').onclick = close;
  back.querySelector('.primary').onclick = ok;
  ta.addEventListener('keydown', (e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) ok(); if (e.key === 'Escape') close(); e.stopPropagation(); });
  setTimeout(() => { ta.focus(); ta.select(); });
}

/** Full settings dialog: style, text, levels (fib), coordinates. Changes apply on OK (one undo step). */
export function openSettings(L, d0) {
  document.querySelector('.dset')?.remove();
  const tool = TOOL[d0.type];
  const d = JSON.parse(JSON.stringify(d0, (k, v) => (k.startsWith('_') ? undefined : v)));
  const st = d.style;
  const dec = decimalsOf(L.pane.inst?.tick ?? 0.05);
  const back = el('div', 'modal-back dset');
  const tabs = ['Style'];
  if (tool.editText || ['hline', 'rect'].includes(d.type)) tabs.push('Text');
  if (LEVEL_TOOLS.has(d.type)) tabs.push('Levels');
  if (d.type !== 'fixedvp') tabs.push('Coordinates');
  back.innerHTML = `<div class="modal"><div class="modal-head"><span>${esc(tool.label)}</span><button class="x">✕</button></div>
    <div class="dset-tabs">${tabs.map((t, i) => `<button class="dt${i ? '' : ' on'}" data-t="${t}">${t}</button>`).join('')}</div>
    <div class="modal-body dset-body"></div>
    <div class="modal-foot"><button class="btn cancel">Cancel</button><button class="btn primary">OK</button></div></div>`;
  document.body.append(back);
  const body = back.querySelector('.dset-body');
  const row = (label, input) => { const r = el('label', 'ds-row'); r.innerHTML = `<span>${label}</span>`; r.append(input); body.append(r); return input; };
  const inp = (type, val, on, attrs = {}) => { const i = el('input'); i.type = type; if (type === 'checkbox') i.checked = !!val; else i.value = val ?? ''; Object.assign(i, attrs); i.oninput = () => on(type === 'checkbox' ? i.checked : type === 'number' ? parseFloat(i.value) : i.value); return i; };

  const swatch = (key, opacity = false) => {
    const c = el('button', 'sb-btn sb-color'); c.innerHTML = `<span class="sb-swatch" style="background:${esc(st[key])}"></span>`;
    c.onclick = () => colorPicker(c, { color: st[key], opacity: opacity ? st.opacity : null, onChange: (p) => {
      if (p.color) { st[key] = p.color; c.firstChild.style.background = p.color; }
      if (p.fillOpacity !== undefined) st.opacity = p.fillOpacity;
    } });
    return c;
  };
  const choose = (opts, val, on) => { const s = el('select'); opts.forEach(([t, v]) => s.append(new Option(t, v, false, String(val) === String(v)))); s.onchange = () => on(s.value); return s; };
  const pages = {
    Style() {
      if (d.type === 'fixedvp') {
        row('Row size', choose([['Number of rows', 'rows'], ['Ticks per row', 'ticks']], st.rowMode, (v) => { st.rowMode = v; }));
        row('Rows / ticks per row', inp('number', st.rows, (v) => { st.rows = Math.max(1, Math.min(1000, Math.round(v) || 24)); }, { min: 1, max: 1000, step: 1 }));
        row('Value area volume %', inp('number', st.vaPct, (v) => { st.vaPct = Math.max(1, Math.min(100, v || 70)); }, { min: 1, max: 100 }));
        row('Volume', choose([['Up / down', 'up/down'], ['Total', 'total']], st.volume, (v) => { st.volume = v; }));
        row('Width (% of the range)', inp('number', st.widthPct, (v) => { st.widthPct = Math.max(2, Math.min(100, v || 30)); }, { min: 2, max: 100 }));
        row('Placement', choose([['Left', 'left'], ['Right', 'right']], st.placement, (v) => { st.placement = v; }));
        row('Up / down volume colours', (() => { const w = el('span', 'ds-ctl'); w.append(swatch('up', true), swatch('dn', true)); return w; })());
        row('POC line', (() => { const w = el('span', 'ds-ctl'); w.append(inp('checkbox', st.showPoc, (v) => { st.showPoc = v; }), swatch('poc')); return w; })());
        row('Value area lines', (() => { const w = el('span', 'ds-ctl'); w.append(inp('checkbox', st.showVA, (v) => { st.showVA = v; }), swatch('va')); return w; })());
        row('Extend POC to the right', inp('checkbox', st.extendPoc, (v) => { st.extendPoc = v; }));
        row('Locked', inp('checkbox', d.locked, (v) => { d.locked = v; }));
        row('Visible', inp('checkbox', !d.hidden, (v) => { d.hidden = !v; }));
        body.append(el('div', 'ds-hint', 'Estimated from candles: each candle’s volume is spread evenly over its high–low range (no broker API gives trade-by-trade data). Not exchange volume-at-price.'));
        return;
      }
      const sep = BG_TOOLS.has(d.type);
      const c = el('button', 'sb-btn sb-color'); c.innerHTML = `<span class="sb-swatch" style="background:${esc(st.color)}"></span>`;
      const lf = sep || (!FILL_TOOLS.has(d.type) && !['text', 'pricelabel'].includes(d.type));
      c.onclick = () => colorPicker(c, { color: st.color, opacity: lf ? (st.lineOpacity ?? 1) : FILL_TOOLS.has(d.type) ? (st.fillOpacity ?? 0.15) : null,
        opacityKey: lf ? 'lineOpacity' : 'fillOpacity', opacityLabel: lf ? 'Line opacity' : 'Fill opacity', onChange: (p) => {
        if (sep && p.color && !st.fill) st.fill = st.color;
        Object.assign(st, p); c.firstChild.style.background = st.color;
      } });
      row(sep ? 'Border colour' : 'Colour', c);
      if (sep) {
        const b = el('button', 'sb-btn sb-color'); b.innerHTML = `<span class="sb-swatch" style="background:${esc(st.fill || st.color)}"></span>`;
        b.onclick = () => colorPicker(b, { color: st.fill || st.color, opacity: st.fillOpacity ?? 0.15, onChange: (p) => {
          if (p.color) { st.fill = p.color; b.firstChild.style.background = p.color; }
          if (p.fillOpacity !== undefined) st.fillOpacity = p.fillOpacity;
        } });
        row('Background colour', b);
      }
      if (d.type !== 'text' && d.type !== 'pricelabel') {
        const w = el('select'); [1, 2, 3, 4].forEach((v) => w.append(new Option(`${v}px`, v, false, st.width === v))); w.onchange = () => { st.width = +w.value; }; row('Thickness', w);
        const ds = el('select'); ['Solid', 'Dashed', 'Dotted'].forEach((v, i) => ds.append(new Option(v, i, false, (st.dash || 0) === i))); ds.onchange = () => { st.dash = +ds.value; }; row('Line style', ds);
      }
      if (FILL_TOOLS.has(d.type)) row('Fill opacity %', inp('number', Math.round((st.fillOpacity ?? 0.15) * 100), (v) => { st.fillOpacity = Math.max(0, Math.min(100, v || 0)) / 100; }, { min: 0, max: 100 }));
      if (EXT_TOOLS.has(d.type)) { row('Extend left', inp('checkbox', st.extL, (v) => { st.extL = v; })); row('Extend right', inp('checkbox', st.extR, (v) => { st.extR = v; })); }
      if (['trend', 'ray', 'extended', 'arrow'].includes(d.type)) row('Show price/bars info', inp('checkbox', st.showInfo, (v) => { st.showInfo = v; }));
      if (['fib', 'fibext'].includes(d.type)) row('Show prices', inp('checkbox', st.showPrices !== false, (v) => { st.showPrices = v; }));
      if (d.type === 'fib') row('Reverse', inp('checkbox', st.reverse, (v) => { st.reverse = v; }));
      if (d.type === 'regression') { row('Std. deviations', inp('number', st.dev ?? 2, (v) => { st.dev = v; }, { step: 0.5, min: 0 })); row('Extend right', inp('checkbox', st.extR, (v) => { st.extR = v; })); }
      if (['long', 'short'].includes(d.type)) row('Quantity (for ₹ amounts)', inp('number', st.qty ?? 1, (v) => { st.qty = v > 0 ? v : 1; }, { min: 1, step: 1 }));
      row('Locked', inp('checkbox', d.locked, (v) => { d.locked = v; }));
      row('Visible', inp('checkbox', !d.hidden, (v) => { d.hidden = !v; }));
    },
    Text() {
      const ta = el('textarea'); ta.rows = 4; ta.value = st.text || ''; ta.oninput = () => { st.text = ta.value; };
      ta.addEventListener('keydown', (e) => e.stopPropagation());
      body.append(ta);
      if (tool.editText) row('Font size', inp('number', st.fontSize ?? 14, (v) => { st.fontSize = Math.max(8, Math.min(48, v || 14)); }, { min: 8, max: 48 }));
      if (d.type === 'text') { const b = el('input'); b.type = 'checkbox'; b.checked = !!st.bg; b.onchange = () => { st.bg = b.checked ? '#2a2e39' : null; }; row('Background', b); }
    },
    Levels() {
      if (!st.levels) st.levels = fibLevels(d).map((x) => ({ ...x }));
      const tbl = el('div', 'lv-grid');
      st.levels.forEach((lv) => {
        const r = el('div', 'lv-row');
        const on = el('input'); on.type = 'checkbox'; on.checked = lv.on; on.onchange = () => { lv.on = on.checked; };
        const v = el('input'); v.type = 'number'; v.step = 0.001; v.value = lv.v; v.oninput = () => { const x = parseFloat(v.value); if (!Number.isNaN(x)) lv.v = x; };
        const c = el('button', 'sb-btn sb-color'); c.innerHTML = `<span class="sb-swatch" style="background:${esc(lv.color)}"></span>`;
        c.onclick = () => colorPicker(c, { color: lv.color, onChange: (p) => { if (p.color) { lv.color = p.color; c.firstChild.style.background = p.color; } } });
        const del = el('button', 'lv-del', '✕'); del.title = 'Remove level'; del.onclick = () => { st.levels = st.levels.filter((x) => x !== lv); render('Levels'); };
        r.append(on, v, c, del);
        tbl.append(r);
      });
      body.append(tbl);
      const add = el('button', 'btn', '+ Add level');
      add.onclick = () => { st.levels.push({ v: 1.272, on: true, color: '#2962ff' }); render('Levels'); };
      const reset = el('button', 'btn', 'Reset to default');
      reset.onclick = () => { delete st.levels; st.levels = fibLevels(d).map((x) => ({ ...x })); render('Levels'); };
      const f = el('div', 'lv-actions'); f.append(add, reset); body.append(f);
    },
    Coordinates() {
      const intraday = L.pane.tf.kind === 's' || L.pane.tf.kind === 'm';
      d.pts.forEach((a, i) => {
        const p = inp('number', +a.p.toFixed(dec), (v) => { if (!Number.isNaN(v)) a.p = v; }, { step: L.pane.inst?.tick || 0.05 });
        row(`Point ${i + 1} price`, p);
        const t = el('span', 'ds-time', fmtTime(Math.round(a.t), intraday));
        row(`Point ${i + 1} time`, t);
      });
      body.append(el('div', 'ds-hint', 'Times move by dragging the point on the chart. Prices: ' + fmtNum(d.pts[0].p, dec) + '…'));
    },
  };
  const render = (t) => {
    body.innerHTML = '';
    pages[t]();
    back.querySelectorAll('.dt').forEach((b) => b.classList.toggle('on', b.dataset.t === t));
  };
  back.querySelectorAll('.dt').forEach((b) => { b.onclick = () => render(b.dataset.t); });
  render('Style');
  const close = () => back.remove();
  back.querySelector('.x').onclick = close;
  back.querySelector('.cancel').onclick = close;
  back.querySelector('.primary').onclick = () => {
    close();
    L.mutate(d0.id, (x) => { x.style = d.style; x.pts = d.pts; x.locked = d.locked; x.hidden = d.hidden; });
  };
  back.addEventListener('keydown', (e) => e.stopPropagation());
}
