// Chart settings dialog (TradingView-style tabs): Symbol, Status line, Scales, Canvas, Trading.
// Every change previews live on all charts; Cancel restores; OK keeps (saved per user on the
// server). Appearance templates: save the current look under a name, apply or delete later.
import { api } from '../core/api.js';
import { el, esc, toast } from '../core/util.js';
import { settings, DEFAULTS } from '../core/settings.js';
import { colorPicker } from './drawprops.js';
import { withAlpha } from '../draw/geom.js';

const TABS = ['Symbol', 'Status line', 'Scales', 'Canvas', 'Trading', 'Templates'];
const LINE_STYLES = [['Solid', 0], ['Dotted', 1], ['Dashed', 2], ['Large dashes', 3], ['Sparse dots', 4]];

function alphaOf(c) {
  const m = /rgba\([^)]*,\s*([\d.]+)\)/.exec(c || '');
  return m ? +m[1] : 1;
}
function hexOf(c) {
  if (/^#[0-9a-f]{6}$/i.test(c || '')) return c;
  const m = /rgba?\((\d+),\s*(\d+),\s*(\d+)/.exec(c || '');
  return m ? `#${[m[1], m[2], m[3]].map((x) => (+x).toString(16).padStart(2, '0')).join('')}` : '#2962ff';
}

export function openChartSettings({ initialTab = 'Symbol' } = {}) {
  document.querySelector('.cset')?.remove();
  const before = JSON.parse(JSON.stringify(settings.get()));
  const back = el('div', 'modal-back cset');
  back.innerHTML = `<div class="modal cset-modal"><div class="modal-head"><span>Chart settings</span><button class="x">✕</button></div>
    <div class="cset-wrap"><div class="cset-tabs">${TABS.map((t) => `<button class="ct" data-t="${t}">${t}</button>`).join('')}</div>
    <div class="modal-body cset-body"></div></div>
    <div class="modal-foot"><button class="btn reset" title="Back to the default dark appearance">Reset</button><span class="wl-fill"></span>
      <button class="btn cancel">Cancel</button><button class="btn primary">OK</button></div></div>`;
  document.body.append(back);
  const body = back.querySelector('.cset-body');
  const S = () => settings.get();
  const set = (patch) => settings.set(patch);

  const row = (label, ...ctl) => { const r = el('div', 'ds-row'); r.innerHTML = `<span>${label}</span>`; const w = el('span', 'ds-ctl'); w.append(...ctl); r.append(w); body.append(r); };
  const head = (t) => body.append(el('div', 'cset-head', t));
  const note = (t) => body.append(el('div', 'ds-hint', t));
  const check = (key) => { const i = el('input'); i.type = 'checkbox'; i.checked = !!S()[key]; i.onchange = () => set({ [key]: i.checked }); return i; };
  const num = (key, min, max, step = 1) => {
    const i = el('input'); i.type = 'number'; Object.assign(i, { min, max, step, value: S()[key] });
    i.onchange = () => { const v = Math.max(min, Math.min(max, parseFloat(i.value))); if (Number.isFinite(v)) { i.value = v; set({ [key]: v }); } };
    return i;
  };
  const choose = (key, opts) => {
    const s = el('select');
    opts.forEach(([t, v]) => s.append(new Option(t, v, false, String(S()[key]) === String(v))));
    s.onchange = () => { set({ [key]: typeof opts[0][1] === 'number' ? +s.value : s.value }); if (key === 'bgType') show('Canvas'); };
    return s;
  };
  const color = (key, opacity = false) => {
    const b = el('button', 'sb-btn sb-color');
    const paint = () => { b.innerHTML = `<span class="sb-swatch" style="background:${esc(S()[key])}"></span>`; };
    paint();
    b.onclick = () => colorPicker(b, { color: hexOf(S()[key]), opacity: opacity ? alphaOf(S()[key]) : null, onChange: (p) => {
      const cur = S()[key];
      if (p.color) set({ [key]: opacity ? withAlpha(p.color, alphaOf(cur)) : p.color });
      if (p.fillOpacity !== undefined) set({ [key]: withAlpha(hexOf(cur), p.fillOpacity) });
      paint();
    } });
    return b;
  };

  const pages = {
    Symbol() {
      head('Candles');
      row('Body', color('up'), color('down'));
      row('Borders', check('borderVisible'), color('borderUp'), color('borderDown'));
      row('Wick', check('wickVisible'), color('wickUp'), color('wickDown'));
      head('Line, area, step');
      row('Line colour', color('line'));
      head('Price');
      row('Last price label on the scale', check('lastValue'));
      row('Last price line', check('priceLine'));
    },
    'Status line'() {
      row('OHLC values', check('legendOHLC'));
      row('Bar change values', check('legendChange'));
      row('Volume', check('legendVol'));
      row('Indicator titles and values', check('legendInds'));
    },
    Scales() {
      head('Price scale');
      row('Top margin %', num('scaleTop', 0, 40));
      row('Bottom margin %', num('scaleBottom', 0, 40));
      note('Log, percent and auto-scale are per chart: use the buttons at the bottom right of each chart.');
      head('Time scale');
      row('Bar spacing (px)', num('barSpacing', 1, 50, 0.5));
      row('Right margin (bars)', num('rightOffset', 0, 200));
      note('Times are always IST (exchange time).');
    },
    Canvas() {
      head('Background');
      row('Type', choose('bgType', [['Solid', 'solid'], ['Gradient', 'gradient']]), color('bg'), ...(S().bgType === 'gradient' ? [color('bg2')] : []));
      head('Grid');
      row('Vertical lines', check('gridV'));
      row('Horizontal lines', check('gridH'));
      row('Grid colour and style', color('grid', true), choose('gridStyle', LINE_STYLES));
      head('Crosshair');
      row('Colour and style', color('crosshair'), choose('crosshairStyle', LINE_STYLES));
      row('Magnet to OHLC', check('crosshairMagnet'));
      head('Text and borders');
      row('Text colour', color('text'));
      row('Font size', choose('fontSize', [10, 11, 12, 13, 14, 16].map((n) => [`${n}px`, n])));
      row('Scale borders', color('border'));
      head('Watermark');
      row('Symbol and interval', check('watermark'), color('watermarkColor', true));
      head('Theme');
      const t = el('span', 'cset-themes');
      for (const [label, id] of [['Dark', 'dark'], ['Light', 'light']]) {
        const b = el('button', `btn${S().theme === id ? ' primary' : ''}`, label);
        b.onclick = () => { settings.setTheme(id); show('Canvas'); };
        t.append(b);
      }
      row('Colours', t);
      note('A theme switch replaces the colours above (spacing, margins and options are kept).');
    },
    Trading() {
      head('Sessions');
      row('Session breaks (intraday)', check('sessionBreaks'), color('sessionBreakColor', true));
      head('Trading hours');
      note('NSE and BSE have one regular session (09:15–15:30 IST) and no extended-hours trading, so there is no extended-hours option. MCX evening trading is part of its regular session and is always shown.');
      note('The 09:00–09:08 pre-open call auction produces no candles in broker data.');
    },
    async Templates() {
      note('Save the current look (colours, grid, scales, status line) under a name and apply it later.');
      const box = el('div', 'cset-tpls');
      body.append(box);
      const save = el('div', 'lm-save');
      save.innerHTML = '<input placeholder="Template name…" spellcheck="false"><button class="btn primary">Save</button>';
      body.append(save);
      const input = save.querySelector('input');
      input.addEventListener('keydown', (e) => e.stopPropagation());
      const fill = async () => {
        let items = [];
        try { items = (await api.list('settings', 1)).items.filter((x) => x.key.startsWith('tpl:')); } catch { /* none */ }
        box.innerHTML = items.length ? '' : '<div class="lm-empty">No templates yet.</div>';
        for (const it of items) {
          const r = el('div', 'pm-item lm-row');
          r.innerHTML = `<span class="sb-swatch" style="background:${esc(it.body.bg)}"></span><span>${esc(it.key.slice(4))}</span><span class="pm-hint">${esc(it.body.theme || '')}</span>`;
          r.title = 'Apply this template';
          r.onclick = () => { settings.replace(it.body); toast(`Applied "${it.key.slice(4)}"`); };
          const x = el('button', 'lm-del', '✕'); x.title = 'Delete template';
          x.onclick = async (e) => { e.stopPropagation(); if (confirm(`Delete template "${it.key.slice(4)}"?`)) { await api.remove('settings', it.key).catch(() => {}); fill(); } };
          r.append(x);
          box.append(r);
        }
      };
      save.querySelector('button').onclick = async () => {
        const n = input.value.trim();
        if (!n) { input.focus(); return; }
        try { await api.save('settings', `tpl:${n}`, S()); input.value = ''; toast(`Template "${n}" saved`); fill(); }
        catch (e) { toast(`Could not save: ${e.message}`, 'err'); }
      };
      await fill();
    },
  };
  const show = (t) => {
    back.querySelectorAll('.ct').forEach((b) => b.classList.toggle('on', b.dataset.t === t));
    body.innerHTML = '';
    pages[t]();
  };
  back.querySelectorAll('.ct').forEach((b) => { b.onclick = () => show(b.dataset.t); });
  const close = () => { back.remove(); document.removeEventListener('keydown', key, true); };
  const cancel = () => { settings.replace(before); close(); };
  const key = (e) => { if (e.key === 'Escape' && !document.querySelector('.cp-pop')) { e.stopPropagation(); cancel(); } };
  document.addEventListener('keydown', key, true);
  back.querySelector('.x').onclick = cancel;
  back.querySelector('.cancel').onclick = cancel;
  back.querySelector('.primary').onclick = close;
  back.querySelector('.reset').onclick = () => { settings.replace({ ...DEFAULTS }); show(back.querySelector('.ct.on').dataset.t); };
  show(TABS.includes(initialTab) ? initialTab : 'Symbol');
}
