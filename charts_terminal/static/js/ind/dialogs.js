// Indicator dialogs: the "Indicators" picker (search, categories, templates) and the settings
// dialog for one indicator (Inputs / Style, live preview, Cancel restores).
import { INDICATORS, IND, GROUP_LABELS, searchIndicators, defaultsFor, titleOf } from './defs.js';
import { api } from '../core/api.js';
import { el, esc, toast, popMenu } from '../core/util.js';
import { colorPicker } from '../ui/drawprops.js';

const DASHES = [['Solid', 0], ['Dotted', 1], ['Dashed', 2], ['Large dashed', 3]];

// ── picker ──────────────────────────────────────────────────────────────────
export function openIndicators(mgr, { onApplyTemplate } = {}) {
  document.querySelector('.ind-dlg')?.remove();
  const back = el('div', 'modal-back ind-dlg');
  back.innerHTML = `<div class="modal ind-modal"><div class="modal-head"><span>Indicators</span><button class="x">✕</button></div>
    <div class="ind-search"><svg viewBox="0 0 18 18" width="16" height="16"><path fill="currentColor" d="M7.5 2a5.5 5.5 0 0 1 4.38 8.83l3.65 3.64-1.06 1.06-3.64-3.65A5.5 5.5 0 1 1 7.5 2Zm0 1.5a4 4 0 1 0 0 8 4 4 0 0 0 0-8Z"/></svg><input placeholder="Search" spellcheck="false"></div>
    <div class="ind-main"><nav class="ind-nav"></nav><div class="ind-list"></div></div></div>`;
  document.body.append(back);
  const input = back.querySelector('input'), list = back.querySelector('.ind-list'), nav = back.querySelector('.ind-nav');
  let cat = 'all';
  const close = () => { back.remove(); document.removeEventListener('keydown', onEsc, true); };
  const onEsc = (e) => { if (e.key === 'Escape') { e.stopPropagation(); close(); } };
  document.addEventListener('keydown', onEsc, true);
  back.querySelector('.x').onclick = close;
  back.addEventListener('mousedown', (e) => { if (e.target === back) close(); });
  input.addEventListener('keydown', (e) => e.stopPropagation());

  const cats = [['all', 'All indicators'], ...Object.entries(GROUP_LABELS), ['sep'], ['templates', 'Indicator templates']];
  const renderNav = () => {
    nav.innerHTML = '';
    for (const [id, label] of cats) {
      if (id === 'sep') { nav.append(el('div', 'ind-nav-sep')); continue; }
      const b = el('button', `ind-cat${cat === id ? ' on' : ''}`, label);
      b.onclick = () => { cat = id; renderNav(); render(); };
      nav.append(b);
    }
  };

  const render = async () => {
    list.innerHTML = '';
    if (cat === 'templates') { await renderTemplates(); return; }
    const q = input.value;
    const items = searchIndicators(q).filter((d) => cat === 'all' || q || d.group === cat);
    if (!items.length) { list.append(el('div', 'ind-empty', 'No indicator matches.')); return; }
    let lastGroup = null;
    for (const d of items) {
      if (!q && cat === 'all' && d.group !== lastGroup) { list.append(el('div', 'ind-group', GROUP_LABELS[d.group])); lastGroup = d.group; }
      const r = el('div', 'ind-row');
      const count = mgr.list.filter((x) => x.id === d.id).length;
      r.innerHTML = `<span class="ind-name">${esc(d.name)}${d.short !== d.name ? ` <i>${esc(d.short)}</i>` : ''}</span>
        <span class="ind-desc">${esc(d.desc)}${d.needsVolume ? ' Needs volume.' : ''}</span>${count ? `<span class="ind-count">${count}</span>` : ''}`;
      r.onclick = () => {
        mgr.add(d.id);
        toast(`Added ${d.short}`);
        render();
      };
      list.append(r);
    }
  };

  const renderTemplates = async () => {
    const save = el('button', 'btn ind-save', 'Save current indicators as template…');
    save.disabled = !mgr.list.length;
    save.title = mgr.list.length ? '' : 'Add some indicators first';
    save.onclick = () => {
      const box = el('div', 'ind-tpl-new');
      box.innerHTML = '<input placeholder="Template name" spellcheck="false" maxlength="60"><button class="btn primary">Save</button>';
      save.replaceWith(box);
      const inp = box.querySelector('input');
      inp.focus();
      const go = async () => {
        const name = inp.value.trim();
        if (!name) return;
        await api.save('indtemplate', name, { name, items: mgr.state() });
        toast(`Template "${name}" saved`);
        render();
      };
      inp.addEventListener('keydown', (e) => { e.stopPropagation(); if (e.key === 'Enter') go(); });
      box.querySelector('button').onclick = go;
    };
    list.append(save);
    let tpls = [];
    try { tpls = (await api.list('indtemplate', 1)).items || []; } catch (e) { list.append(el('div', 'ind-empty', `Could not load templates: ${e.message}`)); return; }
    if (!tpls.length) { list.append(el('div', 'ind-empty', 'No templates yet. A template saves the current set of indicators with their settings, so you can apply it to any chart.')); return; }
    for (const t of tpls) {
      const items = t.body?.items || [];
      const r = el('div', 'ind-row');
      r.innerHTML = `<span class="ind-name">${esc(t.key)}</span><span class="ind-desc">${esc(items.map((x) => (IND[x.id] ? titleOf(IND[x.id], x.inputs) : x.id)).join(' · '))}</span>`;
      const del = el('button', 'ind-del', '✕');
      del.title = 'Delete template';
      del.onclick = async (e) => { e.stopPropagation(); await api.remove('indtemplate', t.key); render(); };
      r.append(del);
      r.onclick = () => { mgr.load(items); onApplyTemplate?.(t.key); toast(`Applied template "${t.key}"`); close(); };
      list.append(r);
    }
  };

  input.oninput = () => render();
  renderNav();
  render();
  setTimeout(() => input.focus());
}

// ── settings ────────────────────────────────────────────────────────────────
export function openIndSettings(mgr, I, { onSaveDefault } = {}) {
  document.querySelector('.ind-set')?.remove();
  const def = IND[I.id];
  const snap = JSON.stringify({ inputs: I.inputs, styles: I.styles, hidden: I.hidden });
  const back = el('div', 'modal-back ind-set dset');
  back.innerHTML = `<div class="modal"><div class="modal-head"><span>${esc(def.name)}</span><button class="x">✕</button></div>
    <div class="dset-tabs"></div><div class="dset-body"></div>
    <div class="modal-foot"><button class="btn defaults">Defaults ▾</button><span style="flex:1"></span><button class="btn cancel">Cancel</button><button class="btn primary ok">Ok</button></div></div>`;
  document.body.append(back);
  const body = back.querySelector('.dset-body'), tabs = back.querySelector('.dset-tabs');
  let timer = null;
  const apply = () => { clearTimeout(timer); timer = setTimeout(() => mgr.update(I), 120); };
  const restore = () => { const s = JSON.parse(snap); Object.assign(I, s); mgr.update(I); };
  const close = () => { back.remove(); document.removeEventListener('keydown', onKey, true); };
  const onKey = (e) => { if (e.key === 'Escape') { e.stopPropagation(); restore(); close(); } else if (e.key === 'Enter' && e.target.tagName !== 'SELECT') { e.stopPropagation(); clearTimeout(timer); mgr.update(I); close(); } };
  document.addEventListener('keydown', onKey, true);
  back.querySelector('.x').onclick = () => { restore(); close(); };
  back.querySelector('.cancel').onclick = () => { restore(); close(); };
  back.querySelector('.ok').onclick = () => { clearTimeout(timer); mgr.update(I); close(); };
  back.querySelector('.defaults').onclick = (e) => popMenu(e.currentTarget, [
    { label: 'Reset settings', value: 'reset' }, { label: 'Save as default', value: 'save' }], (v) => {
    if (v === 'reset') { const d = defaultsFor(def); I.inputs = d.inputs; I.styles = d.styles; mgr.update(I); show(current); }
    else onSaveDefault?.(I);
  });

  const row = (label, ...nodes) => { const r = el('label', 'ds-row'); r.innerHTML = `<span>${esc(label)}</span>`; const w = el('span', 'ds-ctl'); w.append(...nodes); r.append(w); body.append(r); return r; };
  const swatch = (get, set, opacity) => {
    const b = el('button', 'sb-btn sb-color');
    const paint = () => { b.innerHTML = `<span class="sb-swatch" style="background:${esc(get())}"></span>`; };
    paint();
    b.onclick = (e) => { e.preventDefault(); colorPicker(b, { color: get(), opacity: opacity ? opacity.get() : null, onChange: (c) => { if (c.color) set(c.color); if (c.fillOpacity !== undefined) opacity.set(c.fillOpacity); paint(); apply(); } }); };
    return b;
  };
  const check = (get, set) => { const c = el('input'); c.type = 'checkbox'; c.checked = get(); c.onchange = () => { set(c.checked); apply(); }; return c; };
  const select = (opts, get, set) => { const s = el('select'); opts.forEach(([t, v]) => s.append(new Option(t, v, false, String(get()) === String(v)))); s.onchange = () => { set(s.value); apply(); }; return s; };

  const TABS = { Inputs: () => {
    if (!def.inputs.length) body.append(el('div', 'ds-hint', 'This indicator has no inputs.'));
    for (const inp of def.inputs) {
      if (inp.type === 'bool') row(inp.label, check(() => I.inputs[inp.id], (v) => { I.inputs[inp.id] = v; }));
      else if (inp.type === 'select') row(inp.label, select(inp.options.map((o) => [o, o]), () => I.inputs[inp.id], (v) => { I.inputs[inp.id] = v; }));
      else {
        const n = el('input'); n.type = 'number'; n.value = I.inputs[inp.id]; n.min = inp.min; n.max = inp.max; n.step = inp.type === 'int' ? 1 : inp.step;
        n.oninput = () => {
          let v = inp.type === 'int' ? parseInt(n.value, 10) : parseFloat(n.value);
          if (!Number.isFinite(v)) return;
          v = Math.max(inp.min, Math.min(inp.max, v));
          I.inputs[inp.id] = v; apply();
        };
        n.addEventListener('keydown', (e) => { if (e.key !== 'Enter' && e.key !== 'Escape') e.stopPropagation(); });
        row(inp.label, n);
      }
    }
  }, Style: () => {
    for (const p of def.plots) {
      const ps = I.styles.plots[p.id];
      const nodes = [check(() => ps.visible, (v) => { ps.visible = v; })];
      if (ps.colors) ps.colors.forEach((_, k) => nodes.push(swatch(() => ps.colors[k], (c) => { ps.colors[k] = c; })));
      else nodes.push(swatch(() => ps.color, (c) => { ps.color = c; }));
      if (['line', 'dots', 'step'].includes(p.kind) && !def.primitive) {
        nodes.push(select([[1, 1], [2, 2], [3, 3], [4, 4]].map(([a, b]) => [`${a}px`, b]), () => ps.width, (v) => { ps.width = +v; }));
        if (p.kind !== 'dots') nodes.push(select(DASHES, () => ps.dash || 0, (v) => { ps.dash = +v; }));
      }
      row(p.title, ...nodes);
    }
    for (const l of def.levels || []) {
      const ls = I.styles.levels[l.id];
      const v = el('input'); v.type = 'number'; v.value = ls.value; v.step = 'any';
      v.oninput = () => { const x = parseFloat(v.value); if (Number.isFinite(x)) { ls.value = x; apply(); } };
      v.addEventListener('keydown', (e) => { if (e.key !== 'Enter' && e.key !== 'Escape') e.stopPropagation(); });
      row(l.title, check(() => ls.visible, (x) => { ls.visible = x; }), swatch(() => ls.color, (c) => { ls.color = c; }), v, select(DASHES, () => ls.dash ?? 2, (x) => { ls.dash = +x; }));
    }
    for (const f of def.fills || []) {
      const fs = I.styles.fills[f.id];
      const op = { get: () => fs.opacity, set: (x) => { fs.opacity = x; } };
      const nodes = [check(() => fs.visible, (v) => { fs.visible = v; }), swatch(() => fs.color, (c) => { fs.color = c; }, op)];
      if (fs.color2) nodes.push(swatch(() => fs.color2, (c) => { fs.color2 = c; }, op));
      row(f.title, ...nodes);
    }
  } };
  let current = 'Inputs';
  const show = (name) => {
    current = name;
    tabs.innerHTML = '';
    for (const t of Object.keys(TABS)) { const b = el('button', t === name ? 'on' : '', t); b.onclick = () => show(t); tabs.append(b); }
    body.innerHTML = '';
    TABS[name]();
  };
  show(def.inputs.length ? 'Inputs' : 'Style');
}
