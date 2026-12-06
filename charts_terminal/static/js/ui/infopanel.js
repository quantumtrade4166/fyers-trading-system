// Right sidebar "Symbol info": what the active chart shows, with the live quote when the bus has one.
import { api } from '../core/api.js';
import { stream } from '../core/stream.js';
import { el, esc, fmtNum, fmtVol, decimalsOf } from '../core/util.js';
import { fmtTime } from '../core/tf.js';

export class InfoPanel {
  constructor(host) {
    this.root = el('div', 'side-panel info-panel');
    host.append(this.root);
    this.inst = null;
    this.detail = null;
    this._unsub = null;
    this.q = null;
  }

  async show(inst) {
    if (!inst) return;
    if (this.inst?.token === inst.token) { this.render(); return; }
    this.inst = inst;
    this.q = stream.quotes.get(inst.token) || null;
    if (this._unsub) this._unsub();
    this._unsub = stream.onQuotes([inst.token], (q) => { this.q = q; this.renderQuote(); });
    this.render();
    try { this.detail = await api.instrument(inst.token); } catch { this.detail = null; }
    this.render();
  }

  render() {
    const i = this.inst;
    if (!i) { this.root.innerHTML = '<div class="sp-empty">No symbol</div>'; return; }
    const d = this.detail || i;
    const u = d.underlying;
    const rows = [
      ['Exchange', i.exchange], ['Type', { EQ: 'Equity', INDEX: 'Index', FUT: 'Futures', CE: 'Call option', PE: 'Put option' }[i.kind] || i.kind],
      ['Kite token', i.token], ['Tick size', i.tick], ['Lot size', i.lot],
    ];
    if (i.expiry) rows.push(['Expiry', i.expiry]);
    if (i.strike) rows.push(['Strike', fmtNum(i.strike, i.strike % 1 ? 2 : 0)]);
    if (u && u.token !== i.token) rows.push(['Underlying', `${u.symbol} (${u.exchange})`]);
    this.root.innerHTML = `<div class="sp-title">${esc(i.symbol)}</div>
      <div class="sp-sub">${esc(i.name || '')}</div>
      <div class="sp-quote"></div>
      <table class="sp-table">${rows.map(([k, v]) => `<tr><td>${k}</td><td>${esc(v)}</td></tr>`).join('')}</table>
      <div class="sp-note"></div>`;
    this.renderQuote();
  }

  renderQuote() {
    const box = this.root.querySelector('.sp-quote');
    const note = this.root.querySelector('.sp-note');
    if (!box) return;
    const q = this.q;
    const dec = decimalsOf(this.inst.tick);
    if (!q) {
      box.innerHTML = '<div class="sp-noq">No live quote</div>';
      note.textContent = stream.status.live?.bus ? 'Waiting for the first tick (the market may be closed).'
        : 'Live feed not connected — the Kite tick bus runs on the VPS on trading days.';
      return;
    }
    const cls = (q.chg ?? 0) >= 0 ? 'up' : 'dn';
    const age = Date.now() / 1000 + 19800 - q.t;
    const stale = !stream.status.live?.bus || age > 120;
    box.classList.toggle('stale', stale);
    box.innerHTML = `<div class="sp-ltp ${cls}">${fmtNum(q.ltp, dec)}</div>
      <div class="sp-chg ${cls}">${q.chg >= 0 ? '+' : ''}${fmtNum(q.chg, dec)} (${q.chgp >= 0 ? '+' : ''}${(q.chgp ?? 0).toFixed(2)}%)</div>
      <table class="sp-table">
        <tr><td>Open</td><td>${fmtNum(q.o, dec)}</td><td>Prev close</td><td>${fmtNum(q.pc, dec)}</td></tr>
        <tr><td>High</td><td>${fmtNum(q.h, dec)}</td><td>Low</td><td>${fmtNum(q.l, dec)}</td></tr>
        ${q.v ? `<tr><td>Volume</td><td>${fmtVol(q.v)}</td><td>ATP</td><td>${fmtNum(q.atp, dec)}</td></tr>` : ''}
        ${q.oi ? `<tr><td>OI</td><td>${fmtVol(q.oi)}</td><td>OI hi/lo</td><td>${fmtVol(q.oih)}/${fmtVol(q.oil)}</td></tr>` : ''}
      </table>`;
    note.textContent = `Last tick ${fmtTime(q.t, true, true)} IST` + (stale ? ' — not live now' : '');
  }
}
