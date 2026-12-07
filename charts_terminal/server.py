"""
charts_terminal/server.py — the Charts Terminal web service (read-only; never places orders).

Run:  .venv\\Scripts\\python.exe -m charts_terminal.server           (http://127.0.0.1:47710)
"""
from __future__ import annotations

import asyncio
import json
import logging
import sys
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import aggregate as A
from .config import HOST, PORT, STATIC, ist_now
from .history import HistoryService, NoData
from .access import ChartsAccess
from .alerts import AlertEngine
from .fno import FnoManager
from .instruments import InstrumentStore, search
from .live import LiveHub
from .store import Store

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("charts.server")

INST = InstrumentStore()
HIST = HistoryService(INST)
STORE = Store()
FNO = FnoManager(INST, HIST.kite)
FNO.eod = HIST.eod                       # one set of NSE end-of-day files
HUB: LiveHub | None = None
ALERTS: AlertEngine | None = None
FLUSH_S = 0.25


def user_of(req) -> str:
    """The e-mail the login lock verified from Cloudflare's signed token ("local" on the PC / VPS).
    Never a plain header: anyone could type one."""
    return str(req.scope.get("charts_user") or "local").strip().lower()


async def _flusher():
    """Every 250 ms send each tab the ticks + quotes of the tokens it watches."""
    while True:
        await asyncio.sleep(FLUSH_S)
        if HUB is None:
            continue
        batch = HUB.drain()
        dead = []
        for ws, toks in list(_TABS.items()):
            if not batch:
                break
            d, q = {}, {}
            for tok in toks:
                hit = batch.get(tok)
                if hit:
                    d[tok] = hit[0]
                    q[tok] = hit[1]
            if d:
                try:
                    await ws.send_text(json.dumps({"type": "ticks", "d": d, "q": q},
                                                  separators=(",", ":")))
                except Exception:
                    dead.append(ws)
        for ws in dead:
            _drop_tab(ws)


async def _status_loop():
    while True:
        await asyncio.sleep(3)
        if HUB is None:
            continue
        msg = json.dumps({"type": "status", "live": HUB.status(), "kite": HIST.kite.available(),
                          "kite_error": HIST.kite.error})
        for ws in list(_TABS):
            try:
                await ws.send_text(msg)
            except Exception:
                _drop_tab(ws)


_TABS: dict = {}          # websocket -> set(tokens)
_TAB_USER: dict = {}      # websocket -> user (for alert notifications)


def _drop_tab(ws):
    toks = _TABS.pop(ws, None)
    _TAB_USER.pop(ws, None)
    if toks and HUB:
        HUB.release(toks)


@asynccontextmanager
async def lifespan(app):
    global HUB
    loop = asyncio.get_running_loop()
    await loop.run_in_executor(None, INST.master)          # warm the instrument lists
    loop.run_in_executor(None, HIST.eod.prewarm)           # recent NSE daily files (offline daily charts)
    HUB = LiveHub(tick_size=lambda tok: (INST.get(tok).tick if INST.get(tok) else 0.05))
    global ALERTS

    def notify(user, msg):                 # called from the tick thread or a worker thread
        loop.call_soon_threadsafe(lambda: asyncio.ensure_future(_send_user(user, msg)))

    ALERTS = AlertEngine(STORE, HIST, INST, HUB, notify=notify)
    HUB.listeners.append(ALERTS.on_tick)
    tasks = [asyncio.create_task(_flusher()), asyncio.create_task(_status_loop()),
             asyncio.create_task(_alert_loop())]
    log.info("charts terminal up on http://%s:%s", HOST, PORT)
    yield
    for t in tasks:
        t.cancel()
    ALERTS.worker.close()


async def _send_user(user: str, msg: dict):
    text = json.dumps(msg)
    for ws, u in list(_TAB_USER.items()):
        if u == user:
            try:
                await ws.send_text(text)
            except Exception:
                _drop_tab(ws)


async def _alert_loop():
    """Bar-close alerts: every 2 s, check the ones whose bar has closed (Kite + Node in a thread)."""
    loop = asyncio.get_running_loop()
    while True:
        await asyncio.sleep(2)
        if ALERTS is None:
            continue
        for key in ALERTS.due():
            loop.run_in_executor(None, ALERTS.check_bar, key)


app = FastAPI(title="Charts Terminal", lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=2000)
app.add_middleware(ChartsAccess)          # added last = runs first: nothing is served before the lock


def _err(e: Exception, code=400):
    return JSONResponse({"error": str(e)}, status_code=code)


# ── instruments ───────────────────────────────────────────────────────────────

@app.get("/api/search")
def api_search(q: str, limit: int = 50, kinds: str = "", exchange: str = ""):
    m = INST.master()
    ks = {k.strip().upper() for k in kinds.split(",") if k.strip()} or None
    return {"results": [i.public() for i in search(m, q, min(limit, 200), ks, exchange.upper() or None)]}


@app.get("/api/instrument/{token}")
def api_instrument(token: int):
    i = INST.get(token)
    if i is None:
        raise HTTPException(404, "not in today's instrument list (expired contract or delisted symbol)")
    u = INST.underlying_of(i)
    d = i.public()
    d["underlying"] = u.public() if u else None
    d["has_derivatives"] = i.root in INST.master().derivs
    return d


@app.get("/api/chainroots")
def api_chain_roots(tokens: str):
    """{token: option-chain root or null} for a watchlist: which symbols have options (and of what)."""
    m = INST.master()
    out = {}
    for t in [int(x) for x in tokens.split(",") if x.strip().isdigit()][:1000]:
        i = INST.get(t)
        u = INST.underlying_of(i) if i else None
        out[t] = u.root if (i and u and i.root in m.derivs and m.derivs[i.root].get("opt")) else None
    return {"roots": out}


@app.get("/api/resolve")
def api_resolve(symbol: str, exchange: str = "NSE"):
    """Kite tradingsymbol (+exchange) -> instrument (used by saved layouts and links)."""
    m = INST.master()
    for i in m.by_root.get(symbol.upper(), []) + [x for x in m.by_token.values()
                                                   if x.symbol == symbol.upper()][:5]:
        if i.symbol == symbol.upper() and i.exchange == exchange.upper():
            return i.public()
    raise HTTPException(404, "not found")


@app.get("/api/indices")
def api_indices():
    m = INST.master()
    return {"indices": [i.public() for i in m.indices]}


@app.get("/api/fno/universe")
def api_fno_universe():
    """Every NSE stock with F&O today, its sector, futures and expiries, plus changes vs the last list."""
    return FNO.universe()


@app.get("/api/fno/board")
def api_fno_board():
    """Price, volume and OI for the whole F&O universe (Kite quote; null with a note when offline)."""
    return FNO.board()


@app.get("/api/chainq/{root}/{expiry}")
def api_chain_quotes(root: str, expiry: str):
    """Option chain of one expiry with Kite quotes for every contract, spot and future."""
    return FNO.chain_quotes(root, expiry)


@app.get("/api/derivatives/{root}")
def api_derivatives(root: str):
    return INST.derivatives(root)


@app.get("/api/chain/{root}/{expiry}")
def api_chain(root: str, expiry: str):
    return {"root": root.upper(), "expiry": expiry, "strikes": INST.chain(root, expiry)}


@app.get("/api/master/status")
def api_master_status():
    m = INST.master()
    return {"files": m.files, "loaded_at": m.loaded_at, "tokens": len(m.by_token),
            "fno_stocks": len(m.fno_stocks)}


# ── history ───────────────────────────────────────────────────────────────────

@app.get("/api/bars")
def api_bars(token: int, tf: str, before: int | None = None, count: int = 800):
    count = max(10, min(count, 5000))
    as_of = int(time.time()) + 19_800        # ticks before this are already inside the answer
    try:
        t = A.parse_tf(tf)
        if t.kind == "s":
            live = HUB.seconds(token, t.n, count) if HUB else {"bars": [], "since": None}
            note = ("Seconds bars are built live from ticks — no broker keeps seconds history. "
                    + (f"Watching since {A.chart_time_to_ist(live['since']):%H:%M:%S}."
                       if live["since"] else "Waiting for the first tick."))
            return {"bars": [] if before else live["bars"], "source": "live-ticks",
                    "complete": True, "note": note, "tf": t.text, "as_of": as_of}
        out = HIST.bars(token, t.text, before, count)
        out["tf"] = t.text
        out["as_of"] = as_of
        return out
    except NoData as e:
        return _err(e, 404)
    except ValueError as e:
        return _err(e)


@app.get("/api/vap/{token}")
def api_vap(token: int):
    return HUB.vap(token) if HUB else {"rows": []}


@app.get("/api/quote")
def api_quote(tokens: str):
    toks = [int(x) for x in tokens.split(",") if x.strip().isdigit()][:500]
    out = {}
    for t in toks:
        q = HUB.quote(t) if HUB else None
        if q:
            out[t] = q
    return {"quotes": out}


@app.get("/api/status")
def api_status():
    return {"now_ist": ist_now().isoformat(timespec="seconds"),
            "live": HUB.status() if HUB else None, "kite": HIST.kite.available(),
            "kite_error": HIST.kite.error}


# ── persistence ───────────────────────────────────────────────────────────────

@app.get("/api/store/{kind}")
def store_list(kind: str, request: Request, body: int = 0):
    try:
        return {"items": STORE.list(user_of(request), kind, bool(body))}
    except ValueError as e:
        return _err(e)


@app.get("/api/store/{kind}/{key:path}")
def store_get(kind: str, key: str, request: Request):
    try:
        v = STORE.get(user_of(request), kind, key)
    except ValueError as e:
        return _err(e)
    return {"key": key, "body": v}


@app.put("/api/store/{kind}/{key:path}")
async def store_put(kind: str, key: str, request: Request):
    try:
        body = await request.json()
        return {"ok": True, "updated": STORE.put(user_of(request), kind, key, body)}
    except ValueError as e:
        return _err(e)


@app.delete("/api/store/{kind}/{key:path}")
def store_delete(kind: str, key: str, request: Request):
    try:
        return {"ok": STORE.delete(user_of(request), kind, key)}
    except ValueError as e:
        return _err(e)


# ── alerts ────────────────────────────────────────────────────────────────────

@app.get("/api/alerts")
def alerts_list(request: Request):
    return {"items": ALERTS.list(user_of(request)), "caps": ALERTS.capabilities()}


@app.put("/api/alerts/{aid}")
async def alerts_save(aid: str, request: Request):
    body = await request.json()
    body["id"] = aid
    try:
        return {"ok": True, "alert": ALERTS.save(user_of(request), body)}
    except ValueError as e:
        return _err(e)


@app.post("/api/alerts/{aid}/toggle")
def alerts_toggle(aid: str, request: Request):
    u = user_of(request)
    a = STORE.get(u, "alert", aid)
    if a is None:
        raise HTTPException(404, "no such alert")
    on = not a.get("active")
    a.update(active=on, rearm=on, expired=False if on else a.get("expired"))
    if on and a.get("expires"):
        import datetime as _dt
        try:
            w = _dt.datetime.fromisoformat(a["expires"])
            if (w.tzinfo is None and w < ist_now().replace(tzinfo=None)) or (w.tzinfo and w < ist_now()):
                a["expires"] = None             # switching an expired alert back on drops the old expiry
        except ValueError:
            a["expires"] = None
    try:
        return {"ok": True, "alert": ALERTS.save(u, a)}
    except ValueError as e:
        return _err(e)


@app.delete("/api/alerts/log")
def alerts_log_clear(request: Request):
    ALERTS.clear_log(user_of(request))
    return {"ok": True}


@app.get("/api/alerts/log")
def alerts_log(request: Request, limit: int = 200):
    return {"items": ALERTS.log(user_of(request), limit)}


@app.delete("/api/alerts/{aid}")
def alerts_delete(aid: str, request: Request):
    return {"ok": ALERTS.delete(user_of(request), aid)}


# ── websocket: one per browser tab ────────────────────────────────────────────

@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    await ws.accept()
    _TABS[ws] = set()
    _TAB_USER[ws] = user_of(ws)
    try:
        await ws.send_text(json.dumps({"type": "status", "live": HUB.status() if HUB else None,
                                       "kite": HIST.kite.available(), "kite_error": HIST.kite.error}))
        while True:
            msg = json.loads(await ws.receive_text())
            op = msg.get("op")
            toks = {int(t) for t in msg.get("tokens", [])}
            mine = _TABS.get(ws, set())
            if op == "sub":
                add = toks - mine
                refused = HUB.acquire(add) if HUB else list(add)
                mine |= (add - set(refused))
                snap = {t: HUB.quote(t) for t in add if HUB and HUB.quote(t)}
                await ws.send_text(json.dumps({"type": "subbed", "tokens": sorted(add - set(refused)),
                                               "refused": refused, "q": snap}))
            elif op == "unsub":
                rem = toks & mine
                mine -= rem
                if HUB:
                    HUB.release(rem)
            elif op == "ping":
                await ws.send_text('{"type":"pong"}')
            _TABS[ws] = mine
    except (WebSocketDisconnect, RuntimeError):
        pass
    except Exception as e:
        log.warning("ws error: %s", e)
    finally:
        _drop_tab(ws)


# ── static ────────────────────────────────────────────────────────────────────

@app.get("/")
def index():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


class _NoCacheStatic(StaticFiles):
    async def get_response(self, path, scope):
        r = await super().get_response(path, scope)
        r.headers["Cache-Control"] = "no-cache"
        return r


app.mount("/static", _NoCacheStatic(directory=str(STATIC)), name="static")


def main():
    import uvicorn
    uvicorn.run(app, host=HOST, port=PORT, log_level="warning", ws_ping_interval=20)


if __name__ == "__main__":
    main()
