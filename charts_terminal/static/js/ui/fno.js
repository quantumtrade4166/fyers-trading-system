// NSE F&O stocks panel (sidebar tab): the whole F&O universe from Kite's instrument list (never
// hard-coded), with sectors from NSE's Nifty 500 file, a price / volume / OI board from Kite quotes,
// favourites kept apart from the master list, search, sector filter, sorting, and per-stock access to
// the equity, every live future and the option chain.
import { api } from '../core/api.js';
import { el, esc, fmtNum, fmtVol, decimalsOf, popMenu, toast } from '../core/util.js';

export const FNO_SORTS = [
  { id: 'alpha', label: 'Alphabetical', key: (s) => s.symbol, dir: 1 },
  { id: 'gain', label: '% gainers', key: (s, r) => r?.chgp, dir: -1 },
  { id: 'lose', label: '% losers', key: (s, r) => r?.chgp, dir: 1 },
  { id: 'chg', label: 'Price change (₹)', key: (s, r) => r?.chg, dir: -1 },
  { id: 'vol', label: 'Volume', key: (s, r) => r?.v, dir: -1 },
  { id: 'oi', label: 'Open interest', key: (s, r) => r?.oi, dir: -1 },
  { id: 'oichg', label: 'OI change', key: (s, r) => r?.oi_chg, dir: -1 },
  { id: 'oichgp', label: 'OI change %', key: (s, r) => r?.oi_chgp, dir: -1 },
];
const SORT = Object.fromEntries(FNO_SORTS.map((s) => [s.id, s]));
const pub = (i) => ({ token: i.token, symbol: i.symbol, exchange: i.exchange, kind: i.kind, name: i.name, root: i.root,
  lot: i.lot, tick: i.tick, ...(i.expiry ? { expiry: i.expiry } : {}), ...(i.strike !== undefined ? { strike: i.strike } : {}) });
const NEW_PANEL = '<svg viewBox="0 0 16 16" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.3"><rect x="2" y="3" width="12" height="10" rx="1"/><path d="M8 3v10M10.5 8h2.5M11.75 6.75v2.5"/></svg>';
const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
export const fmtExpiry = (e) => `${+e.slice(8, 10)} ${MON[+e.slice(5, 7) - 1]} ${e.slice(2, 4)}`;

/** Sort helper (pure; tested): missing values always go last, ties by symbol. */
export function sortStocks(list, rows, sortId) {
  const s = SORT[sortId] || SORT.alpha;
  return [...list].sort((a, b) => {
    const va = s.key(a, rows[a.symbol]), vb = s.key(b, rows[b.symbol]);
    const na = va === null || va === undefined, nb = vb === null || vb === undefined;
    if (na !== nb) return na ? 1 : -1;
    if (!na && va !== vb) return (va < vb ? -1 : 1) * s.dir;
    return a.symbol < b.symbol ? -1 : a.symbol > b.symbol ? 1 : 0;
  });
}

export class FnoPanel {
  constructor(host, { onOpen, onNewPanel, onChain, getActiveToken }) {
    Object.assign(this, { onOpen, onNewPanel, onChain, getActiveToken });
    this.root = el('div', 'fno');
    host.append(this.root);
    this.stocks = []; this.bySym = new Map(); this.rows = {}; this.board = null;
    this.fav = []; this.prefs = { sort: 'alpha', sector: '', view: 'all' };
    this.sel = null; this.loaded = false; this.active = false;
    this.root.innerHTML = `<div class="fno-head"><span class="fno-title">NSE F&amp;O stocks</span><span class="fno-count"></span>
        <div class="wl-fill"></div><button class="fno-info" title="Where this list comes from, and changes since the last list">ⓘ</button></div>
      <div class="fno-tabs"><button data-v="all">All</button><button data-v="fav">★ Favourites</button></div>
      <div class="fno-tools"><input class="fno-q" placeholder="Search…" title="Search by symbol or company name" spellcheck="false">
        <button class="fno-sector" title="Filter by sector"></button><button class="fno-sort" title="Sort"></button></div>
      <div class="fno-status"></div><div class="fno-body"></div>`;
    this.body = this.root.querySelector('.fno-body');
    this.q = this.root.querySelector('.fno-q');
    this.q.oninput = () => this.renderRows();
    this.q.addEventListener('keydown', (e) => e.stopPropagation());
    this.root.querySelectorAll('.fno-tabs button').forEach((b) => { b.onclick = () => { this.prefs.view = b.dataset.v; this.savePrefs(); this.renderRows(); }; });
    this.root.querySelector('.fno-sector').onclick = (e) => this.sectorMenu(e.currentTarget);
    this.root.querySelector('.fno-sort').onclick = (e) => this.sortMenu(e.currentTarget);
    this.root.querySelector('.fno-info').onclick = (e) => this.infoMenu(e.currentTarget);
  }

  async activate() {
    this.active = true;
    if (!this.loaded) await this.load();
    clearTimeout(this._timer);
    this.poll();
  }

  deactivate() { this.active = false; clearTimeout(this._timer); }

  async load() {
    this.body.innerHTML = '<div class="wl-empty">Loading the F&amp;O list…</div>';
    try {
      const [u, fav, pref] = await Promise.all([api.fnoUniverse(), api.load('prefs', 'fnofav').catch(() => null), api.load('prefs', 'fno').catch(() => null)]);
      this.u = u;
      this.stocks = u.stocks;
      this.bySym = new Map(u.stocks.map((s) => [s.symbol, s]));
      this.fav = fav?.items || [];
      Object.assign(this.prefs, pref || {});
      this.loaded = true;
    } catch (e) { this.body.innerHTML = `<div class="wl-empty">Could not load the F&amp;O list: ${esc(e.message)}</div>`; return; }
    this.root.querySelector('.fno-count').textContent = `${this.stocks.length}`;
    this.renderRows();
  }

  async poll() {
    if (!this.active) return;
    if (document.visibilityState !== 'hidden') {
      try { this.board = await api.fnoBoard(); } catch (e) { this.board = { rows: {}, source: null, note: `Board unavailable: ${e.message}` }; }
      this.rows = this.board.rows || {};
      this.renderStatus();
      if (this.prefs.sort !== 'alpha') this.renderRows(); else this.updateCells();
    }
    this._timer = setTimeout(() => this.poll(), this.board?.source === 'kite-quote' ? 5000 : 60000);
  }

  savePrefs() { api.save('prefs', 'fno', this.prefs).catch(() => {}); }
  saveFav() { api.save('prefs', 'fnofav', { items: this.fav }).catch((e) => toast(`Saving favourites failed: ${e.message}`, 'err')); }
  isFav(sym) { return this.fav.some((f) => f.symbol === sym); }
  toggleFav(s) {
    if (this.isFav(s.symbol)) this.fav = this.fav.filter((f) => f.symbol !== s.symbol);
    else this.fav.push(pub(s));
    this.saveFav();
    this.renderRows();
  }

  renderStatus() {
    const st = this.root.querySelector('.fno-status');
    const b = this.board;
    if (!b) { st.textContent = ''; return; }
    if (!b.source) { st.className = 'fno-status warn'; st.textContent = b.note || 'No market data'; return; }
    st.className = 'fno-status';
    if (b.source === 'nse-eod') { st.className = 'fno-status warn'; st.textContent = b.note; return; }
    st.textContent = `Kite quotes · ${b.as_of?.slice(11, 19) || ''} IST${b.note ? ` · ${b.note}` : ''}`;
  }

  /** Stocks to show: favourites view keeps stocks that left the F&O list (marked), never drops them. */
  visible() {
    let list = this.prefs.view === 'fav'
      ? this.fav.map((f) => this.bySym.get(f.symbol) || { ...f, gone: true })
      : this.stocks;
    if (this.prefs.sector) list = list.filter((s) => s.sector === this.prefs.sector);
    const f = this.q.value.trim().toUpperCase();
    if (f) list = list.filter((s) => s.symbol.includes(f) || (s.name || '').toUpperCase().includes(f));
    return sortStocks(list, this.rows, this.prefs.sort);
  }

  renderRows() {
    if (!this.loaded) return;
    this.root.querySelectorAll('.fno-tabs button').forEach((b) => b.classList.toggle('on', b.dataset.v === this.prefs.view));
    this.root.querySelector('.fno-sector').textContent = this.prefs.sector ? short(this.prefs.sector) : 'All sectors';
    this.root.querySelector('.fno-sector').classList.toggle('on', !!this.prefs.sector);
    this.root.querySelector('.fno-sort').textContent = `⇅ ${SORT[this.prefs.sort]?.label || 'Alphabetical'}`;
    const list = this.visible();
    const scroll = this.body.scrollTop;
    this.body.innerHTML = '';
    if (!list.length) {
      this.body.append(el('div', 'wl-empty', this.prefs.view === 'fav' && !this.fav.length
        ? 'No favourites yet — press ★ on any stock.' : 'No stock matches.'));
      return;
    }
    const active = this.getActiveToken();
    for (const s of list) {
      const r = el('div', `fno-row${s.token === active ? ' active' : ''}${s.gone ? ' gone' : ''}${this.sel === s.symbol ? ' open' : ''}`);
      r.dataset.sym = s.symbol;
      r.innerHTML = `<div class="fr-l1"><button class="fr-star${this.isFav(s.symbol) ? ' on' : ''}" title="Favourite">★</button>
          <b class="fr-sym">${esc(s.symbol)}</b>${s.gone ? '<i class="fr-gone" title="Not in today\'s NSE F&O list — kept in your favourites; charts and drawings are untouched">not in F&amp;O now</i>' : ''}
          <span class="fr-ltp">—</span><span class="fr-chg">—</span><span class="fr-chgp">—</span></div>
        <div class="fr-l2"><span class="fr-name">${esc(s.name || '')}</span><span class="fr-vol"></span><span class="fr-oi"></span></div>`;
      r.querySelector('.fr-star').onclick = (e) => { e.stopPropagation(); this.toggleFav(s); };
      r.onclick = () => {
        this.onOpen(pub(s));
        this.sel = this.sel === s.symbol ? null : s.symbol;
        this.renderRows();
        this.body.querySelector('.fno-drawer')?.scrollIntoView({ block: 'nearest' });
      };
      this.body.append(r);
      if (this.sel === s.symbol) this.body.append(this.drawer(s));
    }
    this.body.scrollTop = scroll;
    this.updateCells();
  }

  updateCells() {
    for (const r of this.body.querySelectorAll('.fno-row')) {
      const q = this.rows[r.dataset.sym];
      const s = this.bySym.get(r.dataset.sym);
      const dec = decimalsOf(s?.tick || 0.05);
      const set = (cls, txt, c) => { const n = r.querySelector(cls); n.textContent = txt; if (c !== undefined) n.className = `${cls.slice(1)} ${c}`; };
      if (!q || q.ltp === null) { set('.fr-ltp', '—'); set('.fr-chg', ''); set('.fr-chgp', '—', ''); set('.fr-vol', ''); set('.fr-oi', ''); continue; }
      const up = (q.chg ?? 0) >= 0, c = q.chg === null ? '' : up ? 'up' : 'dn';
      set('.fr-ltp', fmtNum(q.ltp, dec));
      set('.fr-chg', q.chg === null ? '' : `${up ? '+' : ''}${fmtNum(q.chg, dec)}`, c);
      set('.fr-chgp', q.chgp === null ? '—' : `${up ? '+' : ''}${q.chgp.toFixed(2)}%`, c);
      set('.fr-vol', q.v !== null ? `Vol ${fmtVol(q.v)}` : '');
      const oc = q.oi_chgp;
      r.querySelector('.fr-oi').innerHTML = q.oi !== null ? `OI ${fmtVol(q.oi)}${oc !== null && oc !== undefined
        ? ` <span class="${oc >= 0 ? 'up' : 'dn'}">${oc >= 0 ? '+' : ''}${oc.toFixed(1)}%</span>` : ''}` : '';
      r.title = `${s?.name || ''}\nO ${fmtNum(q.o, dec)}  H ${fmtNum(q.h, dec)}  L ${fmtNum(q.l, dec)}  Prev close ${fmtNum(q.pc, dec)}` +
        `\nVolume ${fmtVol(q.v)} · OI ${fmtVol(q.oi)}${q.oi_chg !== null ? ` (${q.oi_chg >= 0 ? '+' : ''}${fmtVol(q.oi_chg)} vs previous session)` : ' (OI change not known yet)'}`;
    }
    const d = this.body.querySelector('.fno-drawer');
    if (d) this.fillDrawerQuote(d);
  }

  /** Underlying, futures (current / next / far) and options of one stock. */
  drawer(s) {
    const d = el('div', 'fno-drawer');
    d.dataset.sym = s.symbol;
    const item = (inst, label, hint) => {
      const it = el('div', 'fd-item');
      it.innerHTML = `<span class="fd-label">${label}</span><span class="fd-hint">${esc(hint)}</span>`;
      it.title = `${inst.symbol} · ${inst.exchange} · token ${inst.token}${inst.lot ? ` · lot ${inst.lot}` : ''}${inst.expiry ? ` · expiry ${inst.expiry}` : ''}`;
      it.onclick = () => this.onOpen(pub(inst));
      const b = el('button', 'fd-new'); b.innerHTML = NEW_PANEL; b.title = 'Open in a new chart panel';
      b.onclick = (e) => { e.stopPropagation(); this.onNewPanel(pub(inst)); };
      it.append(b);
      return it;
    };
    d.append(el('div', 'fd-quote'));
    d.append(el('div', 'fd-sec', `Underlying · ${s.sector || ''}`));
    d.append(item(s, esc(s.symbol), 'NSE equity (cash)'));
    if (s.gone) { d.append(el('div', 'fd-note', 'No longer in the NSE F&O list: no futures or options to show.')); return d; }
    d.append(el('div', 'fd-sec', 'Futures'));
    const tags = ['current month', 'next month', 'far month'];
    (s.futures || []).forEach((f, i) => d.append(item(f, `${fmtExpiry(f.expiry)} <i>${tags[i] || ''}</i>`, `${f.symbol} · lot ${f.lot}`)));
    if (!s.futures?.length) d.append(el('div', 'fd-note', 'No live futures in Kite\'s list.'));
    d.append(el('div', 'fd-sec', `Options · lot ${s.lot ?? '—'}`));
    const row = el('div', 'fd-opts');
    const sel = el('select');
    sel.innerHTML = (s.expiries || []).map((e) => `<option value="${e}">${fmtExpiry(e)}</option>`).join('');
    const btn = el('button', 'btn primary', 'Option chain');
    btn.disabled = !s.expiries?.length;
    btn.onclick = () => this.onChain(s.root || s.symbol, sel.value);
    row.append(sel, btn);
    d.append(row);
    this.fillDrawerQuote(d);
    return d;
  }

  fillDrawerQuote(d) {
    const q = this.rows[d.dataset.sym], s = this.bySym.get(d.dataset.sym);
    const box = d.querySelector('.fd-quote');
    if (!box) return;
    const dec = decimalsOf(s?.tick || 0.05);
    box.innerHTML = q && q.ltp !== null
      ? `<span>O <b>${fmtNum(q.o, dec)}</b></span><span>H <b>${fmtNum(q.h, dec)}</b></span><span>L <b>${fmtNum(q.l, dec)}</b></span><span>Prev <b>${fmtNum(q.pc, dec)}</b></span>` +
        `<span>Vol <b>${fmtVol(q.v)}</b></span><span>OI <b>${fmtVol(q.oi)}</b></span><span>OI chg <b class="${(q.oi_chg ?? 0) >= 0 ? 'up' : 'dn'}">${q.oi_chg === null ? '—' : `${q.oi_chg >= 0 ? '+' : ''}${fmtVol(q.oi_chg)}`}</b></span>`
      : '<span class="fd-note">No quote — see the note at the top of the list.</span>';
  }

  sectorMenu(anchor) {
    const counts = new Map();
    for (const s of this.stocks) counts.set(s.sector, (counts.get(s.sector) || 0) + 1);
    const items = [{ label: 'All sectors', value: '', active: !this.prefs.sector, hint: `${this.stocks.length}` }, { sep: true },
      ...[...counts].sort((a, b) => a[0].localeCompare(b[0])).map(([k, n]) => ({ label: k, value: k, active: this.prefs.sector === k, hint: `${n}` }))];
    popMenu(anchor, items, (v) => { this.prefs.sector = v; this.savePrefs(); this.renderRows(); }, 'fno-menu');
  }

  sortMenu(anchor) {
    popMenu(anchor, FNO_SORTS.map((s) => ({ label: s.label, value: s.id, active: s.id === this.prefs.sort,
      hint: s.id !== 'alpha' && !this.board?.source ? 'needs quotes' : '' })), (v) => { this.prefs.sort = v; this.savePrefs(); this.renderRows(); }, 'fno-menu');
  }

  infoMenu(anchor) {
    const u = this.u;
    if (!u) return;
    const c = u.changes || {};
    const items = [
      { header: 'Source' },
      { label: `${u.count} stocks with futures in Kite's NFO list`, value: '', hint: u.as_of?.date ? `list of ${u.as_of.date}${u.as_of.stale ? ' (old copy)' : ''}` : '' },
      { label: `Sectors: ${u.sectors?.source || 'unavailable'}`, value: '', hint: u.sectors?.date || '' },
      { header: c.previous ? `Changes since the list of ${c.previous}` : 'Changes' },
    ];
    if (!c.previous) items.push({ label: 'No earlier list on this machine yet — changes show from tomorrow', value: '' });
    else if (!c.added.length && !c.removed.length) items.push({ label: 'No additions or removals', value: '' });
    c.added?.forEach((s) => items.push({ label: `+ ${s}`, value: s, hint: 'added' }));
    c.removed?.forEach((s) => items.push({ label: `− ${s}`, value: '', hint: 'removed — favourites, charts and drawings kept' }));
    popMenu(anchor, items, (v) => { if (v && this.bySym.get(v)) this.onOpen(pub(this.bySym.get(v))); }, 'fno-menu');
  }

  highlight(token) { this.body.querySelectorAll('.fno-row').forEach((r) => r.classList.toggle('active', this.bySym.get(r.dataset.sym)?.token === token)); }
}

function short(s) { return s.length > 16 ? `${s.slice(0, 15)}…` : s; }
