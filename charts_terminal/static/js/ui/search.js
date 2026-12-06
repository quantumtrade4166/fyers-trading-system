// Symbol search dialog. Type a symbol, company, or contract: "reliance", "hdfc bank",
// "nifty 26000 ce", "banknifty fut", "nifty 8dec 25500 pe", "crudeoil fut".
import { api } from '../core/api.js';
import { el, esc, debounce, fmtNum } from '../core/util.js';

const TABS = [
  { id: '', label: 'All' }, { id: 'EQ', label: 'Stocks' }, { id: 'INDEX', label: 'Indices' },
  { id: 'FUT', label: 'Futures' }, { id: 'CE,PE', label: 'Options' },
];
const KIND_LABEL = { EQ: 'stock', INDEX: 'index', FUT: 'futures', CE: 'call', PE: 'put' };

function fmtExpiry(e) {
  if (!e) return '';
  const d = new Date(`${e}T00:00:00Z`);
  return d.toLocaleDateString('en-GB', { day: '2-digit', month: 'short', year: '2-digit', timeZone: 'UTC' });
}

export function openSearch({ initial = '', title = 'Symbol search', onPick }) {
  document.querySelector('.search-dlg')?.remove();
  const back = el('div', 'modal-back search-dlg');
  const dlg = el('div', 'modal search');
  dlg.innerHTML = `<div class="modal-head"><span>${esc(title)}</span><button class="x" title="Close">✕</button></div>
    <div class="search-input"><svg viewBox="0 0 18 18" width="18" height="18"><path fill="currentColor" d="M7.5 2a5.5 5.5 0 0 1 4.38 8.83l3.65 3.64-1.06 1.06-3.64-3.65A5.5 5.5 0 1 1 7.5 2Zm0 1.5a4 4 0 1 0 0 8 4 4 0 0 0 0-8Z"/></svg>
      <input spellcheck="false" autocomplete="off" placeholder="Symbol, company, or contract — e.g. nifty 26000 ce"></div>
    <div class="search-tabs"></div><div class="search-list"></div>
    <div class="search-foot">↑↓ to move · Enter to open · Esc to close · contracts: <b>nifty dec 26000 pe</b>, <b>reliance fut</b></div>`;
  back.append(dlg);
  document.body.append(back);
  const input = dlg.querySelector('input');
  const list = dlg.querySelector('.search-list');
  const tabs = dlg.querySelector('.search-tabs');
  let kind = '';
  let rows = [];
  let sel = 0;
  let seq = 0;

  const close = () => back.remove();
  dlg.querySelector('.x').onclick = close;
  back.addEventListener('mousedown', (e) => { if (e.target === back) close(); });

  for (const t of TABS) {
    const b = el('button', `st${t.id === kind ? ' on' : ''}`, t.label);
    b.onclick = () => { kind = t.id; tabs.querySelectorAll('.st').forEach((x) => x.classList.toggle('on', x === b)); run(); input.focus(); };
    tabs.append(b);
  }

  const render = () => {
    list.innerHTML = '';
    if (!rows.length) {
      list.append(el('div', 'search-empty', input.value.trim() ? 'No matching instruments.' : 'Start typing to search NSE, BSE, NFO, BFO and MCX.'));
      return;
    }
    rows.forEach((r, i) => {
      const row = el('div', `sr${i === sel ? ' sel' : ''}`);
      const desc = r.kind === 'EQ' || r.kind === 'INDEX' ? r.name
        : r.kind === 'FUT' ? `${r.root} futures · ${fmtExpiry(r.expiry)} · lot ${r.lot}`
          : `${r.root} ${fmtNum(r.strike, r.strike % 1 ? 2 : 0)} ${r.kind} · ${fmtExpiry(r.expiry)} · lot ${r.lot}`;
      row.innerHTML = `<span class="sr-sym">${esc(r.symbol)}</span><span class="sr-desc">${esc(desc)}</span>
        <span class="sr-kind k-${r.kind}">${KIND_LABEL[r.kind] || r.kind}</span><span class="sr-ex">${r.exchange}</span>`;
      row.onmouseenter = () => { sel = i; list.querySelectorAll('.sr').forEach((x, j) => x.classList.toggle('sel', j === i)); };
      row.onclick = () => pick(r);
      list.append(row);
    });
  };

  const run = debounce(async () => {
    const q = input.value.trim();
    const my = ++seq;
    if (!q) { rows = []; render(); return; }
    try {
      const r = await api.search(q, kind, 80);
      if (my !== seq) return;
      rows = r.results; sel = 0; render();
    } catch (e) {
      list.innerHTML = '';
      list.append(el('div', 'search-empty err', e.message));
    }
  }, 110);

  const pick = (r) => { close(); onPick(r); };

  input.addEventListener('input', run);
  input.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowDown') { sel = Math.min(rows.length - 1, sel + 1); render(); list.querySelector('.sel')?.scrollIntoView({ block: 'nearest' }); e.preventDefault(); }
    else if (e.key === 'ArrowUp') { sel = Math.max(0, sel - 1); render(); list.querySelector('.sel')?.scrollIntoView({ block: 'nearest' }); e.preventDefault(); }
    else if (e.key === 'Enter') { if (rows[sel]) pick(rows[sel]); e.preventDefault(); }
    else if (e.key === 'Escape') close();
  });
  input.value = initial;
  render();
  if (initial) run();
  setTimeout(() => input.focus(), 0);
}
