// Basket (legs added from the option chain) and Positions (paper book here; live book of the NSE desk).
// PAPER fills every leg at once at the latest price (live tick, else Kite quote, else NSE close — shown per fill).
// LIVE sends the basket to the NSE desk (Kotak P), which takes it only while its owner has armed LIVE there.
import { api } from '../core/api.js';
import { stream } from '../core/stream.js';
import { el, esc, fmtNum, toast, debounce } from '../core/util.js';
import { fmtExpiry } from './fno.js';
import { payoff, valueAt } from './payoff.js';

const legs = [];                       // [{token, symbol, exchange, kind, strike, expiry, lot, root, side, lots}]
const changed = new Set();
let saveLater = null;
const notify = () => { changed.forEach((f) => f()); saveLater?.(); };

export async function initBasket() {
  saveLater = debounce(() => api.save('basket', 'current', { legs }).catch(() => {}), 400);
  const b = await api.load('basket', 'current').catch(() => null);
  if (b?.legs?.length) { legs.push(...b.legs); changed.forEach((f) => f()); }
}
export function onBasket(fn) { changed.add(fn); fn(); return () => changed.delete(fn); }
export function basketCount() { return legs.length; }

/** From the option chain: add a contract (or one more lot of the same contract and side). */
export function addLeg(c, side) {
  const same = legs.find((l) => l.token === c.token && l.side === side);
  if (same) same.lots += 1;
  else legs.push({ token: c.token, symbol: c.symbol, exchange: c.exchange, kind: c.kind, strike: c.strike,
    expiry: c.expiry, lot: c.lot, root: c.root, side, lots: 1 });
  notify();
  toast(`${side === 'B' ? 'BUY' : 'SELL'} ${c.symbol} added to the basket (${legs.length} leg${legs.length > 1 ? 's' : ''})`);
}

const PF = { W: 600, H: 200, L: 54, R: 8, T: 8, B: 20 };
const niceStep = (raw) => { const p = 10 ** Math.floor(Math.log10(raw || 1)), f = raw / p;
  return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10) * p; };
const compact = (v) => { const a = Math.abs(v), s = v < 0 ? '-' : '';
  return a >= 1e7 ? `${s}${(a / 1e7).toFixed(1)}Cr` : a >= 1e5 ? `${s}${(a / 1e5).toFixed(1)}L` : a >= 1e3 ? `${s}${(a / 1e3).toFixed(1)}K` : `${s}${a.toFixed(0)}`; };
const legName = (l) => l.kind === 'CE' || l.kind === 'PE'
  ? `${l.root} ${fmtNum(l.strike, l.strike % 1 ? 2 : 0)} ${l.kind}` : l.symbol;

// ── shared floating panel (one at a time, under its top-bar button) ─────────
function panel(anchor, cls, title) {
  document.querySelector('.ord-panel')?._close?.();
  const p = el('div', `ord-panel ${cls}`);
  p.innerHTML = `<div class="op-head"><span class="op-title">${title}</span><span class="op-fill"></span><button class="x" title="Close (Esc)">✕</button></div><div class="op-body"></div>`;
  document.body.append(p);
  const r = anchor.getBoundingClientRect();
  p.style.top = `${r.bottom + 6}px`;
  p.style.left = `${Math.max(8, Math.min(r.left, innerWidth - p.offsetWidth - 8))}px`;
  const fns = [];
  const close = () => { fns.forEach((f) => f()); p.remove(); document.removeEventListener('keydown', key, true); anchor.classList.remove('on'); };
  const key = (e) => { if (e.key === 'Escape' && !document.querySelector('.modal-back')) { e.stopPropagation(); close(); } };
  document.addEventListener('keydown', key, true);
  p.querySelector('.x').onclick = close;
  p._close = close;
  p.onCleanup = (f) => fns.push(f);
  anchor.classList.add('on');
  return p;
}

/** Latest prices of tokens: live stream first, else the server's price (Kite quote / NSE close). */
function priceFeed(p, tokensOf, onUpdate) {
  const srv = new Map();
  let unsub = null, timer = null, toks = '';
  const resub = () => {
    const t = tokensOf();
    if (t.join() === toks) return;
    toks = t.join();
    unsub?.();
    unsub = t.length ? stream.onQuotes(t, () => onUpdate()) : null;
  };
  const poll = async () => {
    resub();
    const t = tokensOf().filter((x) => !(stream.status.live?.bus && stream.quotes.get(x)));
    if (t.length) {
      try { const r = await api.prices(t); for (const [k, v] of Object.entries(r.prices)) srv.set(+k, v); } catch { /* keep last */ }
      onUpdate();
    }
    timer = setTimeout(poll, 5000);
  };
  p.onCleanup(() => { clearTimeout(timer); unsub?.(); });
  poll();
  return (tok) => {
    const q = stream.quotes.get(tok);
    if (q?.ltp && stream.status.live?.bus) return { price: q.ltp, src: 'live tick' };
    return srv.get(tok) || null;
  };
}

// ── basket ──────────────────────────────────────────────────────────────────
function drawPayoffSvg(svg, pf, hoverS) {
  if (!pf) return;
  const { W, H, L: PL, R: PR, T: PT, B: PB } = PF;
  const xs = pf.xs, x0 = xs[0], x1 = xs[xs.length - 1];
  const all = [...pf.atExp, ...(pf.today || []), 0];
  let y0 = Math.min(...all), y1 = Math.max(...all);
  const padY = (y1 - y0) * 0.08 || 1; y0 -= padY; y1 += padY;
  const X = (v) => PL + (v - x0) / (x1 - x0) * (W - PL - PR), Y = (v) => PT + (y1 - v) / (y1 - y0) * (H - PT - PB);
  svg._geo = { x0, x1 };
  const line = (ys) => ys.map((y, i) => `${i ? 'L' : 'M'}${X(xs[i]).toFixed(1)},${Y(y).toFixed(1)}`).join('');
  const zero = Y(0);
  const area = `${line(pf.atExp)}L${X(x1).toFixed(1)},${zero.toFixed(1)}L${X(x0).toFixed(1)},${zero.toFixed(1)}Z`;
  let g = `<defs><clipPath id="pf-up${svg._uid}"><rect x="0" y="0" width="${W}" height="${zero}"/></clipPath>
    <clipPath id="pf-dn${svg._uid}"><rect x="0" y="${zero}" width="${W}" height="${H - zero}"/></clipPath></defs>
    <path d="${area}" class="pf-a-up" clip-path="url(#pf-up${svg._uid})"/><path d="${area}" class="pf-a-dn" clip-path="url(#pf-dn${svg._uid})"/>
    <line x1="${PL}" x2="${W - PR}" y1="${zero}" y2="${zero}" class="pf-zero"/>`;
  const ys = niceStep((y1 - y0) / 4), xstep = niceStep((x1 - x0) / 6);
  for (let v = Math.ceil(y0 / ys) * ys; v <= y1; v += ys) {           // axes on round numbers (0 included)
    g += `<line x1="${PL}" x2="${W - PR}" y1="${Y(v)}" y2="${Y(v)}" class="pf-grid"/><text x="${PL - 4}" y="${Y(v) + 3}" class="pf-ay">${compact(v)}</text>`;
  }
  for (let v = Math.ceil(x0 / xstep) * xstep; v <= x1; v += xstep) g += `<text x="${X(v)}" y="${H - 6}" class="pf-ax">${fmtNum(v, 0)}</text>`;
  if (pf.today) g += `<path d="${line(pf.today)}" class="pf-today"/>`;
  g += `<path d="${line(pf.atExp)}" class="pf-exp"/>`;
  for (const b of pf.be) g += `<circle cx="${X(b)}" cy="${zero}" r="3" class="pf-be"/>`;
  g += `<line x1="${X(pf.spot)}" x2="${X(pf.spot)}" y1="${PT}" y2="${H - PB}" class="pf-spot"/><text x="${X(pf.spot) + 3}" y="${PT + 9}" class="pf-spot-t">spot</text>`;
  if (hoverS !== null && hoverS >= x0 && hoverS <= x1) {
    const e = valueAt(xs, pf.atExp, hoverS), t = pf.today ? valueAt(xs, pf.today, hoverS) : null;
    const hx = X(hoverS), right = hx > W * 0.6;
    g += `<line x1="${hx}" x2="${hx}" y1="${PT}" y2="${H - PB}" class="pf-hover"/><circle cx="${hx}" cy="${Y(e)}" r="3" class="pf-dot"/>`;
    const lines = [`${fmtNum(hoverS, 0)} (${((hoverS / pf.spot - 1) * 100).toFixed(1)}%)`, `Expiry ${e >= 0 ? '+' : '−'}₹${fmtNum(Math.abs(e), 0)}`];
    if (t !== null) lines.push(`Today ${t >= 0 ? '+' : '−'}₹${fmtNum(Math.abs(t), 0)}`);
    const bx = right ? hx - 136 : hx + 8;
    g += `<rect x="${bx}" y="${PT + 14}" width="128" height="${lines.length * 14 + 8}" rx="3" class="pf-tip"/>` +
      lines.map((s, i) => `<text x="${bx + 6}" y="${PT + 28 + i * 14}" class="pf-tip-t ${i === 1 ? (e >= 0 ? 'up' : 'dn') : i === 2 ? (t >= 0 ? 'up' : 'dn') : ''}">${esc(s)}</text>`).join('');
  }
  svg.innerHTML = g;
}


let _svgSeq = 0;
/** Hover read-out on a payoff svg; pfOf() gives the current payoff. */
function bindPayoffSvg(svg, pfOf, hov = { s: null }) {      // hov survives repaints (the caller keeps it)
  svg._uid = ++_svgSeq;
  svg.onmousemove = (e) => {
    const r = svg.getBoundingClientRect(), g = svg._geo;
    if (!g) return;
    const x = (e.clientX - r.left) * (PF.W / r.width);
    hov.s = x < PF.L || x > PF.W - PF.R ? null : g.x0 + (x - PF.L) / (PF.W - PF.L - PF.R) * (g.x1 - g.x0);
    drawPayoffSvg(svg, pfOf(), hov.s);
  };
  svg.onmouseleave = () => { hov.s = null; drawPayoffSvg(svg, pfOf(), null); };
  drawPayoffSvg(svg, pfOf(), hov.s);
}
const money = (v, unl) => (unl ? 'Unlimited' : `${v < 0 ? '−' : ''}₹${fmtNum(Math.abs(v), 0)}`);
function payoffHtml(pf, todayLabel = 'Today (Black-Scholes, each leg’s own implied volatility)') {
  return `<div class="pf-stats">
      <div><span>Max profit</span><b class="up">${money(pf.maxProfit, pf.unlimitedProfit)}</b></div>
      <div><span>Max loss</span><b class="dn">${money(pf.maxLoss, pf.unlimitedLoss)}</b></div>
      <div><span>Breakeven${pf.be.length > 1 ? 's' : ''}</span><b>${pf.be.length ? pf.be.map((x) => fmtNum(x, 0)).join(' · ') : '—'}</b></div>
      <div><span>${esc(pf.symbol || 'Spot')}</span><b title="${esc(pf.spotSrc || '')}">${fmtNum(pf.spot, 2)}</b></div></div>
    <svg class="pf-svg" viewBox="0 0 ${PF.W} ${PF.H}" preserveAspectRatio="none"></svg>
    <div class="pf-legend"><span class="pf-l-exp">P&amp;L at expiry ${esc(fmtExpiry(pf.expiry))}</span>${pf.today ? `<span class="pf-l-today">${todayLabel}</span>` : ''}
      ${pf.note ? `<span class="muted">${esc(pf.note)}</span>` : ''}</div>`;
}

export function openBasket(anchor) {
  if (anchor.classList.contains('on')) { document.querySelector('.ord-panel')?._close?.(); return; }
  const p = panel(anchor, 'bk-panel', 'Basket');
  const body = p.querySelector('.op-body');
  let desk = null, busy = false, msg = null;
  let an = null, anKey = '', anTimer = null, raf = 0;
  const hov = { s: null };
  const repaint = () => { if (!raf) raf = requestAnimationFrame(() => { raf = 0; paint(); }); };
  const price = priceFeed(p, () => [...legs.map((l) => l.token), ...Object.values(an?.spots || {}).map((x) => x.token)], repaint);

  // spot + Kite margin + Kotak P free margin; again when the legs change and every 30 s
  const loadAn = async (force = false) => {
    clearTimeout(anTimer);
    const key = JSON.stringify(legs.map((l) => [l.token, l.side, l.lots]));
    if (legs.length && (force || key !== anKey)) {
      anKey = key;
      try { const r = await api.analyse(legs.map((l) => ({ token: l.token, side: l.side, lots: l.lots })), true); if (key === anKey) an = r; }
      catch (e) { an = { ok: false, msg: e.message }; }
      repaint();
    }
    if (p.isConnected) anTimer = setTimeout(() => loadAn(true), 30000);
  };
  const legsChanged = debounce(() => loadAn(), 500);
  p.onCleanup(() => clearTimeout(anTimer));

  const loadDesk = async () => {
    try { desk = await api.positions('live'); } catch (e) { desk = { ok: false, msg: e.message }; }
    paint();
  };

  const deploy = async (mode) => {
    if (!legs.length || busy) return;
    const payload = legs.map((l) => ({ token: l.token, side: l.side, lots: l.lots }));
    let confirm = '';
    if (mode === 'live') {
      confirm = await confirmLive(legs, price);
      if (!confirm) return;
    }
    busy = true; msg = { cls: 'muted', text: mode === 'live' ? 'Sending to the NSE desk…' : 'Filling on paper…' }; paint();
    try {
      const r = await api.deploy(mode, payload, confirm);
      msg = { cls: r.ok ? 'ok' : 'err', text: r.msg };
      toast(r.msg, r.ok ? 'info' : 'err', 6000);
      if (r.ok) document.dispatchEvent(new CustomEvent('positions-changed'));
    } catch (e) { msg = { cls: 'err', text: e.message }; }
    busy = false;
    paint();
    if (mode === 'live') loadDesk();
  };

  let pf = null;
  function analysisHtml() {
    const roots = [...new Set(legs.map((l) => l.root))];
    pf = null;
    let graph = '';
    if (roots.length > 1) graph = `<div class="pf-note">Payoff graph needs legs of one underlying (this basket has ${roots.map(esc).join(', ')}).</div>`;
    else if (!an) graph = '<div class="pf-note">Loading the payoff…</div>';
    else if (!an.ok) graph = `<div class="pf-note err">${esc(an.msg || 'analysis failed')}</div>`;
    else {
      const sp = an.spots?.[roots[0]] || {};
      const q = stream.status.live?.bus && sp.token ? stream.quotes.get(sp.token) : null;
      const spot = q?.ltp || sp.price;
      pf = payoff(legs.map((l) => ({ ...l, qty: l.lots * l.lot, entry: price(l.token)?.price })), spot);
      if (pf.error) { graph = `<div class="pf-note">${esc(pf.error)}</div>`; pf = null; }
      else {
        pf.spotSrc = q?.ltp ? 'live tick' : sp.src;
        pf.symbol = sp.symbol;
        graph = payoffHtml(pf);
      }
    }
    const m = an?.margin, f = an?.funds;
    let margin = '<div class="pf-margin"><span>Margin needed</span><b class="muted">…</b></div>';
    if (m && m.ok) {
      const short = f?.ok && f.available !== null && f.available !== undefined && m.total > f.available;
      margin = `<div class="pf-margin"><span title="${esc(m.src)} · ${esc((m.at || '').slice(11, 19))} IST">Margin needed</span><b>₹${fmtNum(m.total, 0)}</b>
        ${m.without_hedge && m.without_hedge > m.total + 1 ? `<i>without hedge ₹${fmtNum(m.without_hedge, 0)}</i>` : ''}
        <span class="op-fill"></span>${f?.ok && f.available !== null && f.available !== undefined ? `<span>Kotak P free</span><b class="${short ? 'dn' : ''}">₹${fmtNum(f.available, 0)}</b>${short ? '<i class="dn">not enough for live</i>' : ''}` : ''}</div>
        <div class="pf-src">Margin from Kite's margin calculator (NRML, SPAN + exposure, hedge benefit included). Kotak's own figure can differ a little.</div>`;
    } else if (m) margin = `<div class="pf-margin"><span>Margin needed</span><b class="muted">—</b><i>${esc(m.msg)}</i></div>`;
    return `<div class="pf-box">${graph}${margin}</div>`;
  }

  function paint() {
    if (!p.isConnected) return;
    if (document.activeElement?.tagName === 'INPUT' && body.contains(document.activeElement)) return;   // typing lots
    p.querySelector('.op-title').textContent = `Basket${legs.length ? ` · ${legs.length} leg${legs.length > 1 ? 's' : ''}` : ''}`;
    if (!legs.length) {
      body.innerHTML = `<div class="op-empty">The basket is empty.<br>Open an option chain and hover a call or put:
        <b class="bs-b">B</b> adds a buy, <b class="bs-s">S</b> a sell.</div>`;
      return;
    }
    let net = 0, priced = true;
    const rows = legs.map((l, i) => {
      const pr = price(l.token);
      if (pr) net += (l.side === 'B' ? -1 : 1) * pr.price * l.lots * l.lot; else priced = false;
      return `<tr data-i="${i}">
        <td><button class="bk-side ${l.side === 'B' ? 'b' : 's'}" title="Switch buy / sell">${l.side}</button></td>
        <td class="bk-sym" title="${esc(l.symbol)}"><b>${esc(legName(l))}</b><i>${esc(fmtExpiry(l.expiry || ''))}</i></td>
        <td class="bk-lots"><button class="bk-m">−</button><input value="${l.lots}" inputmode="numeric"><button class="bk-p">+</button></td>
        <td class="bk-qty">${l.lots * l.lot}</td>
        <td class="bk-ltp" title="${esc(pr?.src || 'no price yet')}">${pr ? fmtNum(pr.price, 2) : '—'}</td>
        <td><button class="bk-del" title="Remove">✕</button></td></tr>`;
    }).join('');
    const live = desk?.desk;
    const liveReady = !!live?.ready;
    const liveWhy = !desk ? 'Checking the NSE desk…' : !desk.ok ? desk.msg : live?.why || '';
    body.innerHTML = `<table class="bk-table"><thead><tr><th></th><th>Contract</th><th>Lots</th><th>Qty</th><th>LTP</th><th></th></tr></thead><tbody>${rows}</tbody></table>
      <div class="bk-sum"><span>${net >= 0 ? 'Premium received' : 'Premium paid'}${priced ? '' : ' (some prices missing)'}</span>
        <b class="${net >= 0 ? 'up' : 'dn'}">₹${fmtNum(Math.abs(net), 0)}</b></div>
      ${analysisHtml()}
      <div class="bk-actions"><button class="btn bk-clear">Clear</button><span class="op-fill"></span>
        <button class="btn bk-paper">Deploy in Paper</button>
        <button class="btn bk-live" ${liveReady ? '' : 'disabled'} title="${esc(liveReady ? `Real orders on ${live.broker} through the NSE desk` : liveWhy)}">Deploy Live</button></div>
      <div class="bk-live-note ${liveReady ? 'armed' : ''}">${liveReady
        ? `LIVE armed on the NSE desk${live.arm?.by ? ` by ${esc(live.arm.by)} at ${esc(live.arm.at || '')}` : ''} — orders go to ${esc(live.broker)}.`
        : `Live: ${esc(liveWhy)}`}${desk?.url ? ` <a href="${esc(desk.url)}" target="_blank" rel="noopener">NSE desk ↗</a>` : ''}</div>
      ${msg ? `<div class="bk-msg ${msg.cls}">${esc(msg.text)}</div>` : ''}`;
    body.querySelectorAll('tbody tr').forEach((tr) => {
      const l = legs[+tr.dataset.i];
      tr.querySelector('.bk-side').onclick = () => { l.side = l.side === 'B' ? 'S' : 'B'; notify(); };
      tr.querySelector('.bk-m').onclick = () => { l.lots = Math.max(1, l.lots - 1); notify(); };
      tr.querySelector('.bk-p').onclick = () => { l.lots = Math.min(300, l.lots + 1); notify(); };
      const inp = tr.querySelector('input');
      inp.addEventListener('keydown', (e) => { e.stopPropagation(); if (e.key === 'Enter') inp.blur(); });
      inp.addEventListener('blur', () => setTimeout(paint));
      inp.onchange = () => { const v = parseInt(inp.value, 10); l.lots = v >= 1 ? Math.min(300, v) : l.lots; notify(); };
      tr.querySelector('.bk-del').onclick = () => { legs.splice(+tr.dataset.i, 1); notify(); };
    });
    const svg = body.querySelector('.pf-svg');
    if (svg) bindPayoffSvg(svg, () => pf, hov);
    body.querySelector('.bk-clear').onclick = () => { legs.length = 0; msg = null; notify(); };
    body.querySelector('.bk-paper').onclick = () => deploy('paper');
    body.querySelector('.bk-live').onclick = () => deploy('live');
    body.querySelectorAll('.bk-paper, .bk-live').forEach((b) => { b.disabled ||= busy; });
  }
  const off = onBasket(() => { legsChanged(); paint(); });
  p.onCleanup(off);
  loadDesk();
  loadAn(true);
}

/** LIVE confirmation: every leg listed, the user types LIVE. Resolves 'LIVE' or ''. */
function confirmLive(list, price) {
  return new Promise((done) => {
    const back = el('div', 'modal-back');
    const rows = list.map((l) => { const pr = price(l.token);
      return `<tr><td class="${l.side === 'B' ? 'up' : 'dn'}">${l.side === 'B' ? 'BUY' : 'SELL'}</td><td>${esc(l.symbol)}</td><td>${l.lots} lot (${l.lots * l.lot})</td><td>${pr ? fmtNum(pr.price, 2) : '—'}</td></tr>`; }).join('');
    back.innerHTML = `<div class="modal live-confirm"><div class="modal-head"><span>Deploy LIVE — real orders</span><button class="x">✕</button></div>
      <div class="modal-body"><div class="warn">These orders go to Kotak P through the NSE desk (buys first, then sells) as limit orders at the
      market. They are real money.</div><table class="bk-table">${rows}</table>
      <label><span>Type <b>LIVE</b> to confirm</span><input class="lc-in" spellcheck="false" autocomplete="off"></label></div>
      <div class="modal-foot"><button class="btn cancel">Cancel</button><button class="btn danger lc-go" disabled>Place LIVE orders</button></div></div>`;
    document.body.append(back);
    const inp = back.querySelector('.lc-in'), go = back.querySelector('.lc-go');
    const end = (v) => { back.remove(); done(v); };
    inp.oninput = () => { go.disabled = inp.value.trim().toUpperCase() !== 'LIVE'; };
    inp.addEventListener('keydown', (e) => { e.stopPropagation(); if (e.key === 'Escape') end(''); if (e.key === 'Enter' && !go.disabled) end('LIVE'); });
    back.querySelector('.x').onclick = () => end('');
    back.querySelector('.cancel').onclick = () => end('');
    go.onclick = () => end('LIVE');
    setTimeout(() => inp.focus());
  });
}

// ── positions ───────────────────────────────────────────────────────────────
/** Payoff of one instrument's open positions (Positions → Analyse). P&L is measured from the average
 *  price, so the curves show the position's total open P&L; booked P&L of closed legs is shown apart. */
function openPosPayoff(name, rows, book) {
  document.querySelector('.modal-back.pp-back')?._close?.();
  const back = el('div', 'modal-back pp-back');
  back.innerHTML = `<div class="modal pos-payoff"><div class="modal-head"><span>${esc(name)} — payoff of ${book === 'live' ? 'live' : 'paper'} positions</span><button class="x" title="Close (Esc)">✕</button></div>
    <div class="modal-body pp-body"><div class="pf-note">Loading…</div></div></div>`;
  document.body.append(back);
  const body = back.querySelector('.pp-body');
  const fns = [];
  back.onCleanup = (f) => fns.push(f);
  const close = () => { fns.forEach((f) => f()); back.remove(); document.removeEventListener('keydown', key, true); };
  const key = (e) => { if (e.key === 'Escape') { e.stopPropagation(); close(); } };
  document.addEventListener('keydown', key, true);
  back._close = close;
  back.querySelector('.x').onclick = close;
  back.addEventListener('mousedown', (e) => { if (e.target === back) close(); });

  const open = rows.filter((x) => x.net && x.token);
  const booked = rows.reduce((a, x) => a + (x.realized || 0), 0);
  const optExp = open.filter((x) => x.kind === 'CE' || x.kind === 'PE').map((x) => x.expiry).sort()[0];
  const today = new Date(Date.now() + 5.5 * 3600e3).toISOString().slice(0, 10);
  const legs = open.map((x) => {
    const lot = x.lot || 1, opt = x.kind === 'CE' || x.kind === 'PE';
    return { token: x.token, symbol: x.symbol, root: x.root || x.name, kind: opt ? x.kind : 'FUT', strike: x.strike,
      expiry: opt || x.kind === 'FUT' ? x.expiry : (optExp || today), side: x.net > 0 ? 'B' : 'S',
      qty: Math.abs(x.net) * (x.mult || 1), lots: Math.max(1, Math.round(Math.abs(x.net) / lot)), entry: x.avg };
  });
  let an = null, pf = null, raf = 0;
  const hov = { s: null };
  const repaint = () => { if (!raf) raf = requestAnimationFrame(() => { raf = 0; paint(); }); };
  const price = priceFeed(back, () => [...legs.map((l) => l.token), ...Object.values(an?.spots || {}).map((x) => x.token)], repaint);

  function paint() {
    if (!back.isConnected) return;
    if (!legs.length) { body.innerHTML = `<div class="pf-note">No open positions in ${esc(name)}.</div>`; return; }
    let graph;
    if (!an) graph = '<div class="pf-note">Loading the payoff…</div>';
    else if (!an.ok) graph = `<div class="pf-note err">${esc(an.msg || 'analysis failed')}</div>`;
    else {
      const sp = Object.values(an.spots || {})[0] || {};
      const q = stream.status.live?.bus && sp.token ? stream.quotes.get(sp.token) : null;
      const spot = q?.ltp || sp.price;
      pf = payoff(legs.map((l) => ({ ...l, mark: price(l.token)?.price })), spot);
      if (pf.error) { graph = `<div class="pf-note">${esc(pf.error)}</div>`; pf = null; }
      else {
        pf.spotSrc = q?.ltp ? 'live tick' : sp.src;
        pf.symbol = sp.symbol;
        graph = payoffHtml(pf, 'Today (Black-Scholes at each option\u2019s current implied volatility)');
      }
    }
    let mtm = 0, priced = true;
    const tbl = legs.map((l) => {
      const pr = price(l.token);
      const m = pr ? (l.side === 'B' ? 1 : -1) * (pr.price - l.entry) * l.qty : null;
      if (m === null) priced = false; else mtm += m;
      return `<tr><td class="${l.side === 'B' ? 'up' : 'dn'}">${l.side === 'B' ? 'BUY' : 'SELL'}</td><td class="bk-sym"><b>${esc(legName(l))}</b><i>${esc(fmtExpiry(l.expiry || ''))}</i></td>
        <td>${l.qty}</td><td>${fmtNum(l.entry, 2)}</td><td title="${esc(pr?.src || '')}">${pr ? fmtNum(pr.price, 2) : '—'}</td>
        <td class="${(m || 0) >= 0 ? 'up' : 'dn'}">${m === null ? '—' : fmtNum(m || 0, 0)}</td></tr>`;
    }).join('');
    const mg = an?.margin;
    const margin = mg?.ok ? `<div class="pf-margin"><span title="${esc(mg.src)}">Margin for these positions</span><b>₹${fmtNum(mg.total, 0)}</b>
        ${mg.without_hedge && mg.without_hedge > mg.total + 1 ? `<i>without hedge ₹${fmtNum(mg.without_hedge, 0)}</i>` : ''}</div>`
      : mg ? `<div class="pf-margin"><span>Margin</span><b class="muted">—</b><i>${esc(mg.msg)}</i></div>` : '';
    body.innerHTML = `<table class="bk-table"><thead><tr><th></th><th>Contract</th><th>Qty</th><th>Avg</th><th>LTP</th><th>P&amp;L ₹</th></tr></thead><tbody>${tbl}</tbody></table>
      <div class="bk-sum"><span>Open P&amp;L${priced ? '' : ' (some prices missing)'}${booked ? ` · booked ₹${fmtNum(booked, 0)} not in the graph` : ''}</span>
        <b class="${mtm >= 0 ? 'up' : 'dn'}">₹${fmtNum(mtm || 0, 0)}</b></div>
      <div class="pf-box">${graph}${margin}</div>
      <div class="pf-src">Curves are P&amp;L from your average prices: at the spot line, "Today" ≈ the open P&amp;L above.${legs.some((l) => !['CE', 'PE'].includes(l.kind)) ? ' Futures and shares move one-for-one with the underlying.' : ''}</div>`;
    const svg = body.querySelector('.pf-svg');
    if (svg) bindPayoffSvg(svg, () => pf, hov);
  }
  (async () => {
    if (!legs.length) return paint();
    try { an = await api.analyse(legs.map((l) => ({ token: l.token, side: l.side, lots: l.lots })), false); }
    catch (e) { an = { ok: false, msg: e.message }; }
    paint();
  })();
  paint();
}

let posTab = 'paper';

export function openPositions(anchor) {
  if (anchor.classList.contains('on')) { document.querySelector('.ord-panel')?._close?.(); return; }
  const p = panel(anchor, 'pos-panel', 'Positions');
  const head = p.querySelector('.op-head');
  const tabs = el('div', 'pos-tabs');
  tabs.innerHTML = '<button data-t="paper">Paper</button><button data-t="live">Live</button>';
  head.insertBefore(tabs, head.querySelector('.op-fill'));
  const body = p.querySelector('.op-body');
  let data = null, timer = null, showFills = false;
  const openGroups = new Set();                   // instruments whose positions are listed
  const price = priceFeed(p, () => (data?.positions || []).filter((x) => x.net && x.token).map((x) => x.token), () => paint());

  const load = async () => {
    clearTimeout(timer);
    const want = posTab;
    try { const d = await api.positions(want); if (want === posTab) data = d; } catch (e) { data = { error: e.message }; }
    paint();
    if (p.isConnected) timer = setTimeout(load, posTab === 'live' ? 5000 : 10000);
  };
  const refresh = () => load();
  document.addEventListener('positions-changed', refresh);
  p.onCleanup(() => { clearTimeout(timer); document.removeEventListener('positions-changed', refresh); });
  tabs.querySelectorAll('button').forEach((b) => { b.onclick = () => { posTab = b.dataset.t; data = null; paint(); load(); }; });

  function paint() {
    if (!p.isConnected) return;
    tabs.querySelectorAll('button').forEach((b) => b.classList.toggle('on', b.dataset.t === posTab));
    if (!data) { body.innerHTML = '<div class="op-empty">Loading…</div>'; return; }
    if (data.error) { body.innerHTML = `<div class="op-empty err">${esc(data.error)}</div>`; return; }
    const live = posTab === 'live';
    let tot = 0, priced = true;
    const groups = new Map();                      // instrument -> {rows, pnl, open, priced}
    (data.positions || []).forEach((x) => {
      const pr = x.net && x.token ? price(x.token) : null;
      const ltp = pr?.price ?? x.ltp ?? null;
      const mtm = x.net ? (ltp !== null ? (ltp - x.avg) * x.net * (x.mult || 1) : null) : 0;
      if (x.net && mtm === null) priced = false;
      const pnl = (mtm || 0) + (x.realized || 0);
      tot += pnl;
      const g0 = (x.root || x.name || x.symbol || '?').toUpperCase();
      if (!groups.has(g0)) groups.set(g0, { rows: [], pnl: 0, open: 0, n: 0, priced: true });
      const g = groups.get(g0);
      g.pnl += pnl; g.n += 1; if (x.net) g.open += 1; if (x.net && mtm === null) g.priced = false;
      const lots = x.lot ? x.net / x.lot : x.net;
      g.rows.push(`<tr class="pos-leg ${x.net ? '' : 'closed'}" data-g="${esc(g0)}" ${openGroups.has(g0) ? '' : 'hidden'}><td class="bk-sym" title="${esc(x.symbol || '')}"><b>${esc(legName({ ...x, root: x.root || x.name }))}</b><i>${esc(fmtExpiry(x.expiry || ''))}</i></td>
        <td class="${x.net > 0 ? 'up' : x.net < 0 ? 'dn' : 'muted'}">${x.net ? `${x.net > 0 ? '+' : ''}${fmtNum(lots, lots % 1 ? 2 : 0)} lot` : 'closed'}<i>${x.net ? Math.abs(x.net) : ''}</i></td>
        <td>${fmtNum(x.avg, 2)}</td><td title="${esc(pr?.src || x.ltp_src || '')}">${x.net ? fmtNum(ltp, 2) : '—'}</td>
        <td class="${pnl >= 0 ? 'up' : 'dn'}">${x.net && mtm === null ? '—' : fmtNum(pnl || 0, 0)}</td>
        <td>${!live && x.net ? `<button class="btn tiny pos-exit" data-t="${x.token}">Exit</button>` : ''}</td></tr>`);
    });
    const rows = [...groups.entries()].sort((a, b) => (b[1].open > 0) - (a[1].open > 0) || a[0].localeCompare(b[0])).map(([name, g]) => {
      const on = openGroups.has(name);
      return `<tr class="pos-group ${on ? 'on' : ''} ${g.open ? '' : 'closed'}" data-g="${esc(name)}"><td class="bk-sym"><span class="pos-caret">${on ? '▾' : '▸'}</span><b>${esc(name)}</b></td>
        <td class="muted" colspan="3">${g.open ? `${g.open} open` : 'all closed'}${g.n > g.open ? ` · ${g.n - g.open} closed` : ''}</td>
        <td class="${g.pnl >= 0 ? 'up' : 'dn'}"><b>${g.priced ? fmtNum(g.pnl || 0, 0) : '—'}</b></td>
        <td class="pos-gbtn">${g.open ? `<button class="btn tiny pos-an" data-g="${esc(name)}" title="Payoff graph of the open ${esc(name)} positions">Analyse</button>` : ''}${!live && g.open ? `<button class="btn tiny pos-exitg" data-g="${esc(name)}">Exit</button>` : ''}</td></tr>${g.rows.join('')}`;
    }).join('');
    let top = '';
    if (live) {
      const d = data.desk;
      top = `<div class="bk-live-note ${d?.mode === 'LIVE' ? 'armed' : ''}">${!data.ok ? esc(data.msg)
        : d.mode === 'LIVE' ? `NSE desk LIVE (${esc(d.broker)}${d.arm?.by ? `, armed by ${esc(d.arm.by)} ${esc(d.arm.at || '')}` : ''}) — the desk's own book: every trade it placed, including these baskets.`
        : esc(data.msg || '')} ${data.url ? `<a href="${esc(data.url)}" target="_blank" rel="noopener">Manage on the NSE desk ↗</a>` : ''}</div>`;
    }
    const empty = !(data.positions || []).length;
    body.innerHTML = `${top}${empty ? `<div class="op-empty">No ${live ? 'live' : 'paper'} positions.</div>` : `
      <table class="bk-table pos-table"><thead><tr><th>Contract</th><th>Qty</th><th>Avg</th><th>LTP</th><th>P&amp;L ₹</th><th></th></tr></thead><tbody>${rows}</tbody></table>
      <div class="bk-sum"><span>Total P&amp;L${priced ? '' : ' (some prices missing)'}</span><b class="${tot >= 0 ? 'up' : 'dn'}">₹${fmtNum(tot || 0, 0)}</b></div>`}
      ${!live ? `<div class="bk-actions"><button class="btn bk-fills">${showFills ? 'Hide' : 'Show'} paper trades</button><span class="op-fill"></span>
        <button class="btn pos-clear" ${empty ? 'disabled' : ''}>Clear closed</button><button class="btn danger pos-exitall" ${(data.positions || []).some((x) => x.net) ? '' : 'disabled'}>Exit all</button></div>
        ${showFills ? `<table class="bk-table fills">${(data.fills || []).map((f) => `<tr><td class="muted">${esc((f.at || '').slice(5, 16).replace('T', ' '))}</td>
          <td class="${f.side === 'B' ? 'up' : 'dn'}">${f.side === 'B' ? 'BUY' : 'SELL'}${f.exit ? ' (exit)' : ''}</td><td>${esc(f.symbol)}</td><td>${f.qty}</td>
          <td>${fmtNum(f.price, 2)}</td><td class="muted">${esc(f.src)}</td></tr>`).join('') || '<tr><td class="muted">No paper trades.</td></tr>'}</table>` : ''}`
        : ''}`;
    body.querySelectorAll('.pos-exit').forEach((b) => { b.onclick = (e) => { e.stopPropagation(); act(() => api.paperExit(+b.dataset.t)); }; });
    body.querySelectorAll('.pos-group').forEach((r) => {
      r.onclick = () => { const g = r.dataset.g; if (openGroups.has(g)) openGroups.delete(g); else openGroups.add(g); paint(); };
    });
    body.querySelectorAll('.pos-an').forEach((b) => {
      b.onclick = (e) => {
        e.stopPropagation();
        openPosPayoff(b.dataset.g, (data.positions || []).filter((x) => (x.root || x.name || x.symbol || '?').toUpperCase() === b.dataset.g), posTab);
      };
    });
    body.querySelectorAll('.pos-exitg').forEach((b) => {
      b.onclick = async (e) => {
        e.stopPropagation();
        const toks = (data.positions || []).filter((x) => x.net && x.token && (x.root || x.name || x.symbol || '?').toUpperCase() === b.dataset.g).map((x) => x.token);
        if (!toks.length || !confirm(`Close all ${toks.length} open PAPER position(s) in ${b.dataset.g} at the latest price?`)) return;
        const msgs = [];
        for (const t of toks) { try { const r = await api.paperExit(t); msgs.push(r.msg); } catch (err) { msgs.push(err.message); } }
        toast(msgs.join(' · '), 'info', 6000);
        load();
      };
    });
    body.querySelector('.pos-exitall')?.addEventListener('click', () => { if (confirm('Close every open PAPER position at the latest price?')) act(() => api.paperExit()); });
    body.querySelector('.pos-clear')?.addEventListener('click', () => act(() => api.paperClear()));
    body.querySelector('.bk-fills')?.addEventListener('click', () => { showFills = !showFills; paint(); });
  }
  async function act(fn) {
    try { const r = await fn(); toast(r.msg, r.ok ? 'info' : 'err', 5000); } catch (e) { toast(e.message, 'err'); }
    load();
  }
  paint();
  load();
}
