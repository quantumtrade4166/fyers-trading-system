// REST helpers. Every call has a timeout; errors carry the server's message.
async function req(method, url, body, timeoutMs = 30000) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), timeoutMs);
  try {
    const r = await fetch(url, {
      method, signal: ctl.signal,
      headers: body !== undefined ? { 'Content-Type': 'application/json' } : undefined,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
    const txt = await r.text();
    let j = null;
    try { j = txt ? JSON.parse(txt) : null; } catch { /* not json */ }
    if (!r.ok) throw new Error((j && (j.error || j.detail)) || `${r.status} ${r.statusText}`);
    return j;
  } catch (e) {
    if (e.name === 'AbortError') throw new Error('request timed out');
    throw e;
  } finally { clearTimeout(timer); }
}

export const api = {
  get: (u, t) => req('GET', u, undefined, t),
  put: (u, b) => req('PUT', u, b),
  del: (u) => req('DELETE', u),
  req: (m, u, b, t) => req(m, u, b, t),

  search: (q, kinds = '', limit = 60) =>
    req('GET', `/api/search?q=${encodeURIComponent(q)}&limit=${limit}&kinds=${kinds}`),
  instrument: (token) => req('GET', `/api/instrument/${token}`),
  chainRoots: (tokens) => req('GET', `/api/chainroots?tokens=${tokens.join(',')}`),
  bars: (token, tf, before = null, count = 800) =>
    req('GET', `/api/bars?token=${token}&tf=${encodeURIComponent(tf)}&count=${count}` +
      (before ? `&before=${before}` : ''), undefined, 90000),
  derivatives: (root) => req('GET', `/api/derivatives/${encodeURIComponent(root)}`),
  chain: (root, expiry) => req('GET', `/api/chain/${encodeURIComponent(root)}/${expiry}`),
  fnoUniverse: () => req('GET', '/api/fno/universe'),
  fnoBoard: () => req('GET', '/api/fno/board'),
  chainQuotes: (root, expiry) => req('GET', `/api/chainq/${encodeURIComponent(root)}/${expiry}`),
  indices: () => req('GET', '/api/indices'),
  quote: (tokens) => req('GET', `/api/quote?tokens=${tokens.join(',')}`),
  vap: (token) => req('GET', `/api/vap/${token}`),
  status: () => req('GET', '/api/status'),

  // basket / positions (paper fills here; LIVE goes to the NSE desk, only while its owner has armed it)
  prices: (tokens) => req('GET', `/api/prices?tokens=${tokens.join(',')}`),
  deploy: (mode, legs, confirm = '') => req('POST', '/api/basket/deploy', { mode, legs, confirm }, 120000),
  analyse: (legs, funds = false) => req('POST', '/api/basket/analyse', { legs, funds }, 60000),
  positions: (book) => req('GET', `/api/positions?book=${book}`),
  paperExit: (token = null) => req('POST', '/api/paper/exit', { token }),
  paperClear: () => req('POST', '/api/paper/clear', {}),

  // per-user documents (workspaces, watchlists, drawings, templates, settings, alerts)
  list: (kind, body = 0) => req('GET', `/api/store/${kind}?body=${body}`),
  load: async (kind, key) => (await req('GET', `/api/store/${kind}/${encodeURIComponent(key)}`)).body,
  save: (kind, key, body) => req('PUT', `/api/store/${kind}/${encodeURIComponent(key)}`, body),
  remove: (kind, key) => req('DELETE', `/api/store/${kind}/${encodeURIComponent(key)}`),
};
