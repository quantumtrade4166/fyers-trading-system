// Watchlist panel (TradingView-style): several lists, live Last / Chg / Chg%, sortable columns,
// sections, drag to reorder, add via search, click a row to open it in the active chart.
// Built-in read-only lists: Indices and NSE F&O stocks (from Kite's instrument list, never hard-coded).
import { api } from '../core/api.js';
import { stream } from '../core/stream.js';
import { el, esc, fmtNum, decimalsOf, popMenu, toast, debounce } from '../core/util.js';
import { openSearch } from './search.js';

const INDEX_PICK = ['NIFTY 50', 'NIFTY BANK', 'NIFTY FIN SERVICE', 'NIFTY MID SELECT', 'NIFTY NEXT 50', 'INDIA VIX', 'SENSEX', 'BANKEX',
  'NIFTY IT', 'NIFTY AUTO', 'NIFTY PHARMA', 'NIFTY FMCG', 'NIFTY METAL', 'NIFTY REALTY', 'NIFTY ENERGY', 'NIFTY PSU BANK', 'NIFTY MIDCAP 100', 'NIFTY SMLCAP 100'];
const DEFAULT_LIST = { name: 'My watchlist', items: [
  { section: 'INDICES' }, { token: 256265, symbol: 'NIFTY 50', exchange: 'NSE', kind: 'INDEX', tick: 0.05 },
  { token: 260105, symbol: 'NIFTY BANK', exchange: 'NSE', kind: 'INDEX', tick: 0.05 },
  { token: 265, symbol: 'SENSEX', exchange: 'BSE', kind: 'INDEX', tick: 0.05 },
  { section: 'STOCKS' }, { token: 738561, symbol: 'RELIANCE', exchange: 'NSE', kind: 'EQ', tick: 0.1 },
  { token: 341249, symbol: 'HDFCBANK', exchange: 'NSE', kind: 'EQ', tick: 0.1 },
  { token: 408065, symbol: 'INFY', exchange: 'NSE', kind: 'EQ', tick: 0.1 },
] };
// Round symbol badge in front of every row (no broker gives company logos: a coloured initial, the same
// colour for a symbol everywhere; indices get the index mark).
const BADGE_COLORS = ['#2962ff', '#089981', '#f23645', '#ff9800', '#9c27b0', '#00bcd4', '#e91e63', '#4caf50', '#673ab7', '#795548', '#607d8b', '#f57f17'];
export function badge(it) {
  if (it.kind === 'INDEX') {
    return `<span class="wl-badge idx" title="Index"><svg viewBox="0 0 16 16" width="11" height="11" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M2 12l4-4 3 2 5-6"/></svg></span>`;
  }
  const name = (it.root || it.symbol || '?').replace(/^[^A-Z0-9]+/i, '');
  let h = 0;
  for (const ch of name) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  const txt = name.slice(0, /^[0-9]/.test(name) ? 2 : 1).toUpperCase();
  return `<span class="wl-badge" style="background:${BADGE_COLORS[h % BADGE_COLORS.length]}">${esc(txt)}</span>`;
}
const slim = (i) => ({ token: i.token, symbol: i.symbol, exchange: i.exchange, kind: i.kind, tick: i.tick, name: i.name, expiry: i.expiry, strike: i.strike, lot: i.lot, root: i.root });

export class Watchlist {
  constructor(host, { onOpen, getActiveToken, onChain = null, onNewPanel = null }) {
    this.onChain = onChain; this.onNewPanel = onNewPanel;
    this.chainRoot = new Map();          // token -> option-chain root, or null (no options)
    this.onOpen = onOpen;
    this.getActiveToken = getActiveToken;
    this.root = el('div', 'wl');
    host.append(this.root);
    this.lists = [];               // [{id, name, items, builtin}]
    this.cur = null;
    this.sort = null;              // {col, dir}
    this.quotes = new Map();
    this._unsub = null;
    this._save = debounce(() => this.persist(), 400);
    this.root.innerHTML = `<div class="wl-head"><button class="wl-name" title="Switch / manage lists"></button><div class="wl-fill"></div>
      <button class="wl-add" title="Add symbol">＋</button><button class="wl-menu" title="List options">⋯</button></div>
      <div class="wl-cols"><span data-col="symbol">Symbol</span><span data-col="ltp">Last</span><span data-col="chg">Chg</span><span data-col="chgp">Chg%</span></div>
      <div class="wl-filter" style="display:none"><input placeholder="Filter…" spellcheck="false"></div>
      <div class="wl-body"></div>`;
    this.body = this.root.querySelector('.wl-body');
    stream.onStatus(() => { if (this.cur) this.updateCells(); });
    this.filterBox = this.root.querySelector('.wl-filter');
    this.filterInp = this.filterBox.querySelector('input');
    this.filterInp.oninput = () => this.renderRows();
    this.filterInp.addEventListener('keydown', (e) => e.stopPropagation());
    this.root.querySelector('.wl-name').onclick = (e) => this.listMenu(e.currentTarget);
    this.root.querySelector('.wl-add').onclick = () => this.addSymbol();
    this.root.querySelector('.wl-menu').onclick = (e) => this.optionsMenu(e.currentTarget);
    this.root.querySelectorAll('.wl-cols span').forEach((s) => {
      s.onclick = () => {
        const col = s.dataset.col;
        this.sort = !this.sort || this.sort.col !== col ? { col, dir: col === 'symbol' ? 1 : -1 } : this.sort.dir === (col === 'symbol' ? 1 : -1) ? { col, dir: -this.sort.dir } : null;
        this.renderRows();
      };
    });
  }

  async init() {
    const saved = await api.list('watchlist', 1).catch(() => ({ items: [] }));
    this.lists = saved.items.map((x) => ({ id: x.key, ...x.body }));
    if (!this.lists.length) {
      const l = { id: `wl${Date.now().toString(36)}`, ...structuredClone(DEFAULT_LIST) };
      this.lists.push(l);
      api.save('watchlist', l.id, { name: l.name, items: l.items }).catch(() => {});
    }
    this.lists.push({ id: '__indices', name: 'Indices', items: [], builtin: true });
    this.lists.push({ id: '__fno', name: 'NSE F&O stocks', items: [], builtin: true });
    const pref = await api.load('prefs', 'watchlist').catch(() => null);
    await this.open(pref?.current && this.lists.find((l) => l.id === pref.current) ? pref.current : this.lists[0].id);
  }

  async open(id) {
    this.cur = this.lists.find((l) => l.id === id) || this.lists[0];
    this.sort = null;
    if (this.cur.id === '__indices' && !this.cur.items.length) {
      const r = await api.indices();
      const by = new Map(r.indices.map((i) => [i.symbol, i]));
      this.cur.items = INDEX_PICK.map((s) => by.get(s)).filter(Boolean).map(slim);
    }
    if (this.cur.id === '__fno' && !this.cur.items.length) {
      const r = await api.fnoUniverse();
      this.cur.items = r.stocks.map(slim);
      this.cur.asOf = r.as_of;
    }
    this.filterBox.style.display = this.cur.items.length > 25 ? '' : 'none';
    this.filterInp.value = '';
    this.root.querySelector('.wl-name').innerHTML = `${esc(this.cur.name)} <span class="wl-caret">⌄</span>`;
    this.root.querySelector('.wl-add').style.visibility = this.cur.builtin ? 'hidden' : '';
    api.save('prefs', 'watchlist', { current: this.cur.id }).catch(() => {});
    this.subscribe();
    this.renderRows();
  }

  subscribe() {
    if (this._unsub) this._unsub();
    const toks = this.cur.items.filter((i) => i.token).map((i) => i.token);
    this._unsub = stream.onQuotes(toks, (q, tok) => {
      const t = tok ?? null;
      if (t !== null) this.quotes.set(+t, q);
      this.queueUpdate();
    });
    // quotes arriving later carry no token in the callback — refresh from the stream cache
    this.queueUpdate();
  }

  queueUpdate() {
    if (this._raf) return;
    this._raf = requestAnimationFrame(() => { this._raf = null; this.updateCells(); });
  }

  rowsInOrder() {
    let items = this.cur.items;
    const f = this.filterInp.value.trim().toUpperCase();
    if (f) items = items.filter((i) => i.section || i.symbol.includes(f) || (i.name || '').toUpperCase().includes(f));
    if (!this.sort) return items;
    const val = (i) => {
      const q = stream.quotes.get(i.token);
      return this.sort.col === 'symbol' ? i.symbol : q ? q[this.sort.col] ?? -Infinity : -Infinity;
    };
    return items.filter((i) => !i.section).sort((a, b) => {
      const va = val(a), vb = val(b);
      return (va < vb ? -1 : va > vb ? 1 : 0) * this.sort.dir;
    });
  }

  renderRows() {
    this.body.innerHTML = '';
    this.root.querySelectorAll('.wl-cols span').forEach((s) => {
      s.classList.toggle('sorted', this.sort?.col === s.dataset.col);
      s.dataset.dir = this.sort?.col === s.dataset.col ? (this.sort.dir > 0 ? '▲' : '▼') : '';
    });
    const rows = this.rowsInOrder();
    if (!rows.length) {
      this.body.append(el('div', 'wl-empty', this.cur.builtin ? 'Loading…' : 'Empty list — press ＋ to add symbols.'));
      return;
    }
    const active = this.getActiveToken();
    rows.forEach((it) => {
      const idx = this.cur.items.indexOf(it);
      if (it.section) {
        const s = el('div', 'wl-sec', it.section);
        s.draggable = !this.cur.builtin;
        this.dnd(s, idx);
        if (!this.cur.builtin) {
          const x = el('button', 'wl-x', '✕'); x.title = 'Remove section';
          x.onclick = (e) => { e.stopPropagation(); this.cur.items.splice(idx, 1); this._save(); this.renderRows(); };
          s.append(x);
        }
        this.body.append(s);
        return;
      }
      const r = el('div', `wl-row${it.token === active ? ' active' : ''}${this.cur.builtin ? ' wl-ro' : ''}`);
      r.dataset.token = it.token;
      r.innerHTML = `<span class="wl-sym">${badge(it)}<b>${esc(it.symbol)}</b>${it.kind !== 'EQ' && it.kind !== 'INDEX' ? `<i>${esc(it.kind)}</i>` : ''}</span>
        <span class="wl-ltp">—</span><span class="wl-chg">—</span><span class="wl-chgp">—</span>`;
      r.title = `${it.name || it.symbol} · ${it.exchange}`;
      r.onclick = () => { this.onOpen(it); this.body.querySelectorAll('.wl-row').forEach((x) => x.classList.toggle('active', x === r)); };
      const oc = el('button', 'wl-oc', 'OC');
      oc.title = 'Option chain';
      oc.hidden = !this.chainRoot.get(it.token);
      oc.onclick = (e) => { e.stopPropagation(); this.openChain(it); };
      r.append(oc);
      r.oncontextmenu = (e) => { e.preventDefault(); this.rowMenu(r, it); };
      if (!this.cur.builtin) {
        const x = el('button', 'wl-x', '✕'); x.title = 'Remove from list';
        x.onclick = (e) => { e.stopPropagation(); this.cur.items.splice(idx, 1); this._save(); this.subscribe(); this.renderRows(); };
        r.append(x);
        r.draggable = !this.sort;
        this.dnd(r, idx);
      }
      this.body.append(r);
    });
    this.updateCells();
    this.loadChainRoots();
  }

  /** Ask the server once per symbol whether it has options; show the OC button where it does. */
  async loadChainRoots() {
    const want = [...new Set(this.cur.items.filter((i) => i.token && !this.chainRoot.has(i.token)).map((i) => i.token))];
    if (!want.length) return;
    try {
      for (let k = 0; k < want.length; k += 400) {
        const { roots } = await api.chainRoots(want.slice(k, k + 400));
        for (const [t, root] of Object.entries(roots)) this.chainRoot.set(+t, root);
      }
    } catch { return; }
    this.body.querySelectorAll('.wl-row').forEach((r) => {
      const b = r.querySelector('.wl-oc');
      if (b) b.hidden = !this.chainRoot.get(+r.dataset.token);
    });
  }

  openChain(it) {
    const root = this.chainRoot.get(it.token);
    if (root && this.onChain) this.onChain(root);
    else toast(`${it.symbol} has no options`);
  }

  rowMenu(anchor, it) {
    const root = this.chainRoot.get(it.token);
    const items = [{ label: 'Open chart', value: 'open' }];
    if (this.onNewPanel) items.push({ label: 'Open in a new chart panel', value: 'panel' });
    items.push({ label: root ? `Option chain (${root})` : 'Option chain — no options', value: root ? 'chain' : 'none' });
    items.push({ sep: true }, { header: `Add ${it.symbol} to watchlist` });
    for (const l of this.lists.filter((x) => !x.builtin && x !== this.cur)) {
      const has = l.items.some((i) => i.token === it.token);
      items.push({ label: l.name, value: `add:${l.id}`, hint: has ? '✓ already in' : `${l.items.filter((i) => !i.section).length}` });
    }
    items.push({ label: 'New list…', value: 'addnew' });
    popMenu(anchor, items, (v) => {
      if (v === 'open') this.onOpen(it);
      else if (v === 'panel') this.onNewPanel(it);
      else if (v === 'chain') this.openChain(it);
      else if (v === 'addnew') this.newList(null, [slim(it)], false);
      else if (v.startsWith('add:')) this.addTo(this.lists.find((l) => l.id === v.slice(4)), it);
    });
  }

  /** Add one symbol to a list of the user's (right-click "Add to watchlist"). */
  addTo(list, it) {
    if (!list || list.builtin) return;
    if (list.items.some((i) => i.token === it.token)) { toast(`${it.symbol} is already in ${list.name}`); return; }
    list.items.push(slim(it));
    api.save('watchlist', list.id, { name: list.name, items: list.items })
      .then(() => toast(`Added ${it.symbol} to ${list.name}`))
      .catch((e) => toast(`Saving list failed: ${e.message}`, 'err'));
    if (list === this.cur) { this.subscribe(); this.renderRows(); }
  }

  dnd(node, idx) {
    if (this.cur.builtin || this.sort) return;
    node.addEventListener('dragstart', (e) => { this._drag = idx; e.dataTransfer.effectAllowed = 'move'; node.classList.add('dragging'); });
    node.addEventListener('dragend', () => node.classList.remove('dragging'));
    node.addEventListener('dragover', (e) => { e.preventDefault(); node.classList.add('dragover'); });
    node.addEventListener('dragleave', () => node.classList.remove('dragover'));
    node.addEventListener('drop', (e) => {
      e.preventDefault(); node.classList.remove('dragover');
      const from = this._drag;
      if (from === undefined || from === idx) return;
      const [it] = this.cur.items.splice(from, 1);
      this.cur.items.splice(from < idx ? idx - 1 : idx, 0, it);
      this._drag = undefined;
      this._save(); this.renderRows();
    });
  }

  updateCells() {
    if (this.sort && this.sort.col !== 'symbol') {   // live re-sort, at most twice a second
      const now = Date.now();
      if (!this._lastSort || now - this._lastSort > 500) { this._lastSort = now; this.renderRows(); return; }
    }
    for (const r of this.body.querySelectorAll('.wl-row')) {
      const q = stream.quotes.get(+r.dataset.token);
      if (!q) continue;
      const it = this.cur.items.find((i) => i.token === +r.dataset.token);
      const dec = decimalsOf(it?.tick || 0.05);
      const up = (q.chg ?? 0) >= 0;
      const ltp = r.querySelector('.wl-ltp');
      const prev = +ltp.dataset.v;
      ltp.textContent = fmtNum(q.ltp, dec);
      if (prev && q.ltp !== prev) { ltp.classList.remove('flash-up', 'flash-dn'); void ltp.offsetWidth; ltp.classList.add(q.ltp > prev ? 'flash-up' : 'flash-dn'); }
      ltp.dataset.v = q.ltp;
      const c = r.querySelector('.wl-chg'), cp = r.querySelector('.wl-chgp');
      c.textContent = q.chg !== undefined ? `${up ? '+' : ''}${fmtNum(q.chg, dec)}` : '—';
      cp.textContent = q.chgp !== undefined ? `${up ? '+' : ''}${q.chgp.toFixed(2)}%` : '—';
      c.className = `wl-chg ${up ? 'up' : 'dn'}`; cp.className = `wl-chgp ${up ? 'up' : 'dn'}`;
      const age = q.t ? Date.now() / 1000 + 19800 - q.t : Infinity;   // q.t is chart time (IST epoch)
      const stale = !stream.status.live?.bus || age > 120;
      r.classList.toggle('stale', stale);
      r.title = `${it?.name || it?.symbol || ''} · ${it?.exchange || ''}` + (stale && q.t ? ' — last price, not live now' : '');
    }
  }

  highlight(token) { this.body.querySelectorAll('.wl-row').forEach((x) => x.classList.toggle('active', +x.dataset.token === token)); }

  addSymbol() {
    if (this.cur.builtin) return;
    openSearch({ title: `Add to ${this.cur.name}`, onPick: (r) => {
      if (this.cur.items.some((i) => i.token === r.token)) { toast(`${r.symbol} is already in the list`); return; }
      this.cur.items.push(slim(r)); this._save(); this.subscribe(); this.renderRows();
    } });
  }

  addCurrent(inst) {
    const user = this.cur.builtin ? this.lists.find((l) => !l.builtin) : this.cur;
    if (!user || !inst) return;
    if (user.items.some((i) => i.token === inst.token)) { toast(`${inst.symbol} is already in ${user.name}`); return; }
    user.items.push(slim(inst));
    api.save('watchlist', user.id, { name: user.name, items: user.items }).catch(() => {});
    toast(`Added ${inst.symbol} to ${user.name}`);
    if (user === this.cur) { this.subscribe(); this.renderRows(); }
  }

  persist() {
    if (this.cur.builtin) return;
    api.save('watchlist', this.cur.id, { name: this.cur.name, items: this.cur.items }).catch((e) => toast(`Saving list failed: ${e.message}`, 'err'));
  }

  listMenu(anchor) {
    const items = [{ header: 'Your lists' }, ...this.lists.filter((l) => !l.builtin).map((l) => ({ label: l.name, value: l.id, active: l === this.cur, hint: `${l.items.filter((i) => !i.section).length}` })),
      { header: 'Built-in' }, ...this.lists.filter((l) => l.builtin).map((l) => ({ label: l.name, value: l.id, active: l === this.cur })),
      { sep: true }, { label: 'Create new list…', value: '__new' }];
    popMenu(anchor, items, (v) => {
      if (v === '__new') return this.newList();
      this.open(v);
    });
  }

  optionsMenu(anchor) {
    const user = !this.cur.builtin;
    const items = user ? [{ label: 'Add symbol…', value: 'add' }, { label: 'Add section…', value: 'section' }, { sep: true },
      { label: 'Rename list…', value: 'rename' }, { label: 'Copy list…', value: 'copy' }, { label: 'Clear list', value: 'clear' }, { label: 'Delete list', value: 'delete' }]
      : [{ label: 'Copy to a new list…', value: 'copy' }];
    if (this.cur.id === '__fno' && this.cur.asOf) items.push({ sep: true }, { label: `Universe: ${this.cur.items.length} stocks (Kite list ${this.cur.asOf.date})`, value: 'none' });
    popMenu(anchor, items, (v) => this.option(v));
  }

  async option(v) {
    const l = this.cur;
    if (v === 'add') this.addSymbol();
    else if (v === 'section') { const n = prompt('Section name'); if (n) { l.items.push({ section: n.toUpperCase() }); this._save(); this.renderRows(); } }
    else if (v === 'rename') { const n = prompt('List name', l.name); if (n) { l.name = n; this._save(); this.open(l.id); } }
    else if (v === 'copy') { const n = prompt('New list name', `${l.name} (copy)`); if (n) await this.newList(n, structuredClone(l.items)); }
    else if (v === 'clear') { if (confirm(`Remove every symbol from "${l.name}"?`)) { l.items = []; this._save(); this.subscribe(); this.renderRows(); } }
    else if (v === 'delete') {
      if (this.lists.filter((x) => !x.builtin).length < 2) { toast('Keep at least one list'); return; }
      if (!confirm(`Delete the list "${l.name}"? This cannot be undone.`)) return;
      await api.remove('watchlist', l.id).catch(() => {});
      this.lists = this.lists.filter((x) => x !== l);
      this.open(this.lists[0].id);
    }
  }

  async newList(name = null, items = [], openIt = true) {
    name = name || prompt('Name of the new list', 'New list');
    if (!name) return;
    const l = { id: `wl${Date.now().toString(36)}`, name, items };
    this.lists.splice(this.lists.filter((x) => !x.builtin).length, 0, l);
    await api.save('watchlist', l.id, { name, items }).catch(() => {});
    if (openIt) this.open(l.id);
    else toast(`Created ${name}${items[0] ? ` with ${items[0].symbol}` : ''}`);
  }
}
