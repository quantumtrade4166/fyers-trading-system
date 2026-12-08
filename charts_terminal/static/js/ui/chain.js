// Option chain window: every strike of one expiry from Kite's instrument list, with Kite quotes
// (LTP, change, volume, OI) when a token is available. Click a call or put to chart it;
// Ctrl/⌘-click opens it in a new chart panel. The ATM strike is taken from the live spot quote,
// else the future, else the chart's last price — and the header says which.
import { api } from '../core/api.js';
import { el, esc, fmtNum, fmtVol, toast } from '../core/util.js';
import { fmtExpiry } from './fno.js';

const RANGES = [10, 20, 40, 0];      // strikes each side of ATM; 0 = all
let RANGE = 10;

/** ATM strike nearest to price (pure; tested). */
export function atmStrike(strikes, price) {
  if (!strikes.length || !(price > 0)) return null;
  let best = strikes[0].strike;
  for (const s of strikes) if (Math.abs(s.strike - price) < Math.abs(best - price)) best = s.strike;
  return best;
}

export async function openChain({ root, expiry = null, refPrice = null, refLabel = '', onPick, onNewPanel, onBasket = null }) {
  document.querySelector('.chain-back')?.remove();
  const back = el('div', 'modal-back chain-back');
  const m = el('div', 'modal chain-modal');
  back.append(m);
  m.innerHTML = `<div class="modal-head"><span class="ch-title">Option chain · ${esc(root)}</span><button class="x" title="Close (Esc)">✕</button></div>
    <div class="ch-exps"></div><div class="ch-info"></div>
    <div class="ch-table"><div class="wl-empty">Loading…</div></div>
    <div class="ch-foot"><span>Click a call or put to chart it · Ctrl-click: new chart panel · hover, then <b class="bs-b">B</b> / <b class="bs-s">S</b>: add to the basket</span>
      <span class="ch-range"></span></div>`;
  document.body.append(back);
  let timer = null, exp = expiry, data = null, centred = false, deriv = null, lastCloseTried = false;
  const close = () => { clearTimeout(timer); back.remove(); document.removeEventListener('keydown', key, true); };
  const key = (e) => { if (e.key === 'Escape') { e.stopPropagation(); close(); } };
  document.addEventListener('keydown', key, true);
  m.querySelector('.x').onclick = close;
  back.onmousedown = (e) => { if (e.target === back) close(); };

  try { deriv = await api.derivatives(root); } catch (e) { m.querySelector('.ch-table').innerHTML = `<div class="wl-empty">${esc(e.message)}</div>`; return; }
  if (!deriv.expiries.length) { m.querySelector('.ch-table').innerHTML = `<div class="wl-empty">${esc(root)} has no listed options.</div>`; return; }
  if (!exp || !deriv.expiries.some((e) => e.expiry === exp)) exp = deriv.expiries[0].expiry;

  const exps = m.querySelector('.ch-exps');
  const renderExps = () => {
    exps.innerHTML = '';
    for (const e of deriv.expiries) {
      const b = el('button', `ch-exp${e.expiry === exp ? ' on' : ''}`);
      b.innerHTML = `${fmtExpiry(e.expiry)} <i>${e.weekly ? 'W' : 'M'}</i>`;
      b.title = `${e.expiry} · ${e.weekly ? 'weekly' : 'monthly'} expiry · ${e.strikes} strikes`;
      b.onclick = () => { exp = e.expiry; centred = false; renderExps(); load(); };
      exps.append(b);
    }
  };
  const rng = m.querySelector('.ch-range');
  const renderRange = () => {
    rng.innerHTML = 'Strikes: ';
    for (const n of RANGES) {
      const b = el('button', `ch-rng${n === RANGE ? ' on' : ''}`, n ? `±${n}` : 'All');
      b.onclick = () => { RANGE = n; centred = false; renderRange(); render(); };
      rng.append(b);
    }
  };

  const load = async () => {
    clearTimeout(timer);
    const want = exp;
    try {
      const d = await api.chainQuotes(root, want);
      if (want !== exp || !back.isConnected) return;
      data = d;
      // no live quote and no chart of this underlying: centre on its last close from history
      if (!(d.spot > 0) && !(d.fut_ltp > 0) && !(refPrice > 0) && d.underlying?.token && !lastCloseTried) {
        lastCloseTried = true;
        try {
          const h = await api.bars(d.underlying.token, 'D', null, 2);
          const b = h.bars[h.bars.length - 1];
          if (b) {
            const day = new Date(b[0] * 1000).toUTCString().slice(5, 16);
            refPrice = b[4];
            refLabel = `last daily close ${day}${h.source === 'kite' ? '' : ', offline archive'}`;
          }
        } catch { /* no history either: ATM stays unknown */ }
      }
    } catch (e) { m.querySelector('.ch-info').innerHTML = `<span class="warn">${esc(e.message)}</span>`; }
    render();
    if (data?.source && back.isConnected) timer = setTimeout(load, data.source === 'kite-quote' ? 5000 : 60000);
  };

  const render = () => {
    if (!data) return;
    const q = data.quotes || {};
    let ref = data.spot, how = data.source === 'nse-eod' ? 'eod' : 'spot';
    if (!(ref > 0) && data.fut_ltp > 0) { ref = data.fut_ltp; how = 'future'; }
    if (!(ref > 0) && refPrice > 0) { ref = refPrice; how = refLabel || 'chart'; }
    const atm = atmStrike(data.strikes, ref);
    const u = data.underlying, f = data.future;
    const fq = f && q[f.token];
    m.querySelector('.ch-info').innerHTML =
      `<span>${esc(u?.symbol || root)} <b>${data.spot ? fmtNum(data.spot, 2) : '—'}</b></span>` +
      (f ? `<span>Future ${esc(fmtExpiry(f.expiry))} <b>${fq ? fmtNum(fq.ltp, 2) : '—'}</b></span>` : '') +
      `<span>Lot <b>${data.lot ?? '—'}</b></span><span>Expiry <b>${esc(data.expiry)}</b></span>` +
      `<span>ATM <b>${atm ?? '—'}</b>${atm !== null && how !== 'spot' && how !== 'eod' ? ` <i class="warn">from the ${esc(how)}${how.startsWith('last') ? '' : ' price'}${how !== 'future' ? ' (no live quote)' : ''}</i>` : ''}</span>` +
      (data.source === 'kite-quote' ? `<span class="muted">Kite quotes · ${esc((data.as_of || '').slice(11, 19))} IST</span>` : `<span class="warn">${esc(data.note)}</span>`);
    let rows = data.strikes;
    if (RANGE && atm !== null) {
      const i = rows.findIndex((s) => s.strike === atm);
      rows = rows.slice(Math.max(0, i - RANGE), i + RANGE + 1);
    }
    let maxOi = 0;
    for (const s of rows) for (const side of ['CE', 'PE']) { const r = s[side] && q[s[side].token]; if (r?.oi > maxOi) maxOi = r.oi; }
    const cell = (c, side) => {
      const r = c && q[c.token];
      const chgp = r?.chgp, cls = chgp === undefined || chgp === null ? '' : chgp >= 0 ? 'up' : 'dn';
      const oiW = r?.oi && maxOi ? Math.round((r.oi / maxOi) * 100) : 0;
      const oi = `<td class="ch-oi"><span class="ch-oibar ${side}" style="width:${oiW}%"></span><span>${r ? fmtVol(r.oi) : '—'}</span></td>`;
      const parts = [oi, `<td class="${cls}">${chgp === undefined || chgp === null ? '—' : `${chgp >= 0 ? '+' : ''}${chgp.toFixed(1)}%`}</td>`,
        `<td>${r ? fmtVol(r.v) : '—'}</td>`, `<td class="ch-ltp">${r ? fmtNum(r.ltp, 2) : c ? '—' : ''}</td>`];
      return side === 'CE' ? parts.join('') : parts.reverse().join('');
    };
    const tb = m.querySelector('.ch-table');
    const scroll = tb.scrollTop;
    tb.innerHTML = `<table><thead><tr><th colspan="4" class="ch-side">CALLS</th><th></th><th colspan="4" class="ch-side">PUTS</th></tr>
      <tr><th>OI</th><th>Chg%</th><th>Vol</th><th>LTP</th><th>Strike</th><th>LTP</th><th>Vol</th><th>Chg%</th><th>OI</th></tr></thead><tbody></tbody></table>`;
    const body = tb.querySelector('tbody');
    for (const s of rows) {
      const tr = el('tr', s.strike === atm ? 'atm' : '');
      tr.innerHTML = `${cell(s.CE, 'CE')}<td class="ch-strike">${fmtNum(s.strike, s.strike % 1 ? 2 : 0)}</td>${cell(s.PE, 'PE')}`;
      const tds = tr.children;
      for (let i = 0; i < 9; i++) {
        if (i === 4) continue;
        const c = i < 4 ? s.CE : s.PE;
        if (!c) continue;
        const itm = ref > 0 && (i < 4 ? s.strike < ref : s.strike > ref);
        if (itm) tds[i].classList.add('itm');
        tds[i].classList.add('pick');
        tds[i].title = `${c.symbol} · token ${c.token} · lot ${c.lot} · expiry ${c.expiry}`;
        tds[i].onclick = (e) => {
          if (e.ctrlKey || e.metaKey) { onNewPanel(c); toast(`${c.symbol} opened in a new chart panel`); return; }
          onPick(c); close();
        };
        if (onBasket && (i === 3 || i === 5)) {                       // LTP cell: hover shows Buy / Sell -> basket
          const bs = el('span', 'ch-bs');
          for (const side of ['B', 'S']) {
            const b = el('button', side === 'B' ? 'bs-b' : 'bs-s', side);
            b.title = `${side === 'B' ? 'Buy' : 'Sell'} ${c.symbol} — add to the basket`;
            b.onclick = (e) => { e.stopPropagation(); onBasket({ ...c, strike: s.strike, kind: i < 4 ? 'CE' : 'PE', root }, side); };
            bs.append(b);
          }
          tds[i].append(bs);
        }
      }
      body.append(tr);
    }
    if (!centred) {
      centred = true;
      const a = body.querySelector('tr.atm');
      if (a) tb.scrollTop = a.offsetTop - tb.clientHeight / 2 + a.offsetHeight;
    } else tb.scrollTop = scroll;
  };

  renderExps(); renderRange();
  await load();
}
