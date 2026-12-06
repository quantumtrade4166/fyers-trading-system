// One websocket per tab. Reference-counted token subscriptions; auto-reconnect with re-subscribe.
// listeners: on(token, fn(ticks, quote)) for bars; onQuote(token, fn(quote)) for watchlists.

class Stream {
  constructor() {
    this.ws = null;
    this.refs = new Map();          // token -> count
    this.tickFns = new Map();       // token -> Set(fn)
    this.quoteFns = new Map();      // token -> Set(fn)
    this.quotes = new Map();        // token -> last quote
    this.statusFns = new Set();
    this.alertFns = new Set();       // alert triggers pushed by the server for this user
    this.status = { connected: false, live: null, kite: false };
    this.refused = new Set();
    this._backoff = 500;
    this.connect();
    setInterval(() => this._send({ op: 'ping' }), 20000);
  }

  connect() {
    const url = `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws`;
    const ws = new WebSocket(url);
    this.ws = ws;
    ws.onopen = () => {
      this._backoff = 500;
      this._set({ connected: true });
      if (this.refs.size) this._send({ op: 'sub', tokens: [...this.refs.keys()] });
    };
    ws.onclose = () => {
      this._set({ connected: false });
      setTimeout(() => this.connect(), this._backoff);
      this._backoff = Math.min(this._backoff * 2, 8000);
    };
    ws.onerror = () => {};
    ws.onmessage = (ev) => this._msg(JSON.parse(ev.data));
  }

  _send(o) { if (this.ws && this.ws.readyState === 1) this.ws.send(JSON.stringify(o)); }
  _set(p) { Object.assign(this.status, p); this.statusFns.forEach((f) => f(this.status)); }

  _msg(m) {
    if (m.type === 'ticks') {
      for (const [tok, ticks] of Object.entries(m.d)) {
        const q = m.q[tok];
        if (q) this.quotes.set(+tok, q);
        (this.tickFns.get(+tok) || []).forEach((f) => f(ticks, q));
        if (q) (this.quoteFns.get(+tok) || []).forEach((f) => f(q));
      }
    } else if (m.type === 'subbed') {
      (m.refused || []).forEach((t) => this.refused.add(t));
      for (const [tok, q] of Object.entries(m.q || {})) {
        this.quotes.set(+tok, q);
        (this.quoteFns.get(+tok) || []).forEach((f) => f(q));
      }
    } else if (m.type === 'alert') {
      this.alertFns.forEach((f) => f(m));
    } else if (m.type === 'status') {
      this._set({ live: m.live, kite: m.kite, kiteError: m.kite_error });
    }
  }

  _ref(tok) {
    tok = +tok;
    const n = (this.refs.get(tok) || 0) + 1;
    this.refs.set(tok, n);
    if (n === 1) this._send({ op: 'sub', tokens: [tok] });
  }
  _unref(tok) {
    tok = +tok;
    const n = (this.refs.get(tok) || 0) - 1;
    if (n <= 0) { this.refs.delete(tok); this._send({ op: 'unsub', tokens: [tok] }); }
    else this.refs.set(tok, n);
  }

  onAlert(fn) { this.alertFns.add(fn); return () => this.alertFns.delete(fn); }

  /** Subscribe to ticks of one token. Returns an unsubscribe function. */
  onTicks(tok, fn) {
    tok = +tok;
    if (!this.tickFns.has(tok)) this.tickFns.set(tok, new Set());
    this.tickFns.get(tok).add(fn);
    this._ref(tok);
    return () => { this.tickFns.get(tok)?.delete(fn); this._unref(tok); };
  }

  /** Subscribe to quotes of many tokens (watchlists). Returns an unsubscribe function. */
  onQuotes(tokens, fn) {
    const toks = [...new Set(tokens.map(Number))];
    const fresh = [];
    for (const t of toks) {
      if (!this.quoteFns.has(t)) this.quoteFns.set(t, new Set());
      this.quoteFns.get(t).add(fn);
      const n = (this.refs.get(t) || 0) + 1;
      this.refs.set(t, n);
      if (n === 1) fresh.push(t);
      const q = this.quotes.get(t);
      if (q) fn(q, t);
    }
    if (fresh.length) this._send({ op: 'sub', tokens: fresh });
    return () => {
      const gone = [];
      for (const t of toks) {
        this.quoteFns.get(t)?.delete(fn);
        const n = (this.refs.get(t) || 0) - 1;
        if (n <= 0) { this.refs.delete(t); gone.push(t); } else this.refs.set(t, n);
      }
      if (gone.length) this._send({ op: 'unsub', tokens: gone });
    };
  }

  onStatus(fn) { this.statusFns.add(fn); fn(this.status); return () => this.statusFns.delete(fn); }
}

export const stream = new Stream();
