"""
charts_terminal/orders.py — the option-chain BASKET: a PAPER book of its own, and LIVE orders through the
NSE desk (Kotak P).

PAPER  (this file, no broker call anywhere in it)
  Every leg fills at once at the latest price, all legs or none:
    1. the live tick from the Kite tick bus, if it is less than TICK_FRESH_S old
    2. else Kite's REST quote (last traded price; also right after the close)
    3. else NSE's end-of-day file (Kite not logged in: weekends, before the morning login)
  The price source is saved with every fill and shown on screen. A leg with no price at all refuses the
  whole basket. Positions use the average-cost method, one book per user (the Access e-mail), saved in
  the terminal's SQLite store.

LIVE   (the NSE desk at 127.0.0.1:47682 places the orders — this service never talks to Kotak)
  The basket is sent to the desk's own "basket" order (buys first, then sells; the desk's own book,
  freeze-quantity slicing, LIMIT pricing and audit log). The desk only takes NEW orders while its
  owner has ARMED LIVE on nse.trading.contact — this service never arms anything. It refuses unless:
    * the desk says mode LIVE, its order gateway is up and Kotak's order book is readable
    * every leg is a NIFTY / BANKNIFTY / SENSEX option the desk lists, with the same lot size
  Live positions are read from the desk (its own book: only trades the desk placed, Kotak P).
"""
from __future__ import annotations

import asyncio
import datetime as dt
import itertools
import json
import logging
import os
import threading
import time

from . import eod as EOD
from .config import IST_OFFSET, ist_now

log = logging.getLogger("charts.orders")

TICK_FRESH_S = 120                 # a bus tick older than this is not "the latest price"
QUOTE_CACHE_S = 3.0                # Kite REST prices reused for this long (positions screens poll)
MAX_LOTS = 300                     # per leg: a bigger number is a typo (the NSE desk's own cap)
MAX_LEGS = 20
DESK_WS = os.getenv("CHARTS_DESK_WS", "ws://127.0.0.1:47682/ws")
DESK_URL = os.getenv("CHARTS_DESK_URL", "https://nse.trading.contact")
DESK_CACHE_S = 3.0
_req = itertools.count(1)


def _now_chart() -> int:
    return int(time.time()) + IST_OFFSET


# ── latest prices ─────────────────────────────────────────────────────────────

class Pricer:
    """Latest price per token: live tick -> Kite quote -> NSE end-of-day close (never invented)."""

    def __init__(self, inst, hub, fno):
        self.inst, self.hub, self.fno = inst, hub, fno      # hub: callable -> LiveHub or None
        self._cache: dict = {}                              # token -> (monotonic, row)

    def prices(self, tokens) -> dict:
        out, want = {}, []
        hub = self.hub()
        bus = bool(hub and hub.bus_up)
        for t in tokens:
            q = hub.quote(t) if hub else None
            if bus and q and q.get("ltp") and q.get("t") and _now_chart() - q["t"] < TICK_FRESH_S:
                out[t] = {"price": float(q["ltp"]), "src": "live tick", "t": q["t"]}
                continue
            hit = self._cache.get(t)
            if hit and time.monotonic() - hit[0] < QUOTE_CACHE_S:
                out[t] = hit[1]
                continue
            want.append(t)
        if want:
            got = self._kite(want)
            for t in want:
                if t not in got:
                    e = self._eod(t)
                    if e:
                        got[t] = e
                if t in got:
                    self._cache[t] = (time.monotonic(), got[t])
                    out[t] = got[t]
        return out

    def _kite(self, tokens) -> dict:
        k = self.fno.kite.client()
        if k is None:
            return {}
        keys = {}
        for t in tokens:
            i = self.inst.get(t)
            if i is not None:
                keys[f"{i.exchange}:{i.symbol}"] = t
        if not keys:
            return {}
        try:
            with self.fno._lock:                            # shares the board / chain pacing
                q = self.fno._quote(k, list(keys))
        except Exception as e:
            log.warning("Kite quote for prices: %s", e)
            return {}
        out = {}
        for key, t in keys.items():
            r = q.get(key) or {}
            p = r.get("last_price")
            if p:
                when = r.get("last_trade_time")
                lbl = f"Kite last price {when:%d-%b %H:%M:%S}" if isinstance(when, dt.datetime) else "Kite quote"
                out[t] = {"price": float(p), "src": lbl, "t": None}
        return out

    def _eod(self, t) -> dict | None:
        i = self.inst.get(t)
        eod = getattr(self.fno, "eod", None)
        if i is None or eod is None:
            return None
        try:
            if i.exchange == "NFO" and i.kind in ("CE", "PE", "FUT"):
                got = eod.fo_quotes(i.root)
                if not got:
                    return None
                q = got["quotes"].get((i.expiry, None if i.kind == "FUT" else float(i.strike), i.kind))
                d = got["date"]
            elif i.exchange == "NSE" and i.kind == "EQ":
                got = eod.equity_quotes()
                if not got:
                    return None
                d, eq = got
                q = eq.get(i.symbol)
            else:
                return None
        except Exception as e:
            log.warning("NSE end-of-day price %s: %s", i.symbol, e)
            return None
        if not q or not q.get("last_price"):
            return None
        return {"price": float(q["last_price"]), "src": EOD.label(d), "t": None}


# ── margin (Kite's own calculator) ──────────────────────────────────────────

MARGIN_CACHE_S = 15.0


class MarginCalc:
    """Margin for a basket from Kite's basket-margin API (SPAN + exposure, hedge benefit included).
    Kite not logged in -> no number at all (never an estimate)."""

    def __init__(self, fno):
        self.fno = fno
        self._cache: dict = {}

    def basket(self, ok_legs) -> dict:
        key = tuple(sorted((l["inst"].token, l["side"], l["qty"]) for l in ok_legs))
        hit = self._cache.get(key)
        if hit and time.monotonic() - hit[0] < MARGIN_CACHE_S:
            return hit[1]
        k = self.fno.kite.client()
        if k is None:
            return {"ok": False, "msg": f"Margin needs Kite logged in ({self.fno.kite.error}) — no estimate shown."}
        params = [{"exchange": l["inst"].exchange, "tradingsymbol": l["inst"].symbol,
                   "transaction_type": "BUY" if l["side"] == "B" else "SELL", "variety": "regular",
                   "product": "NRML", "order_type": "MARKET", "quantity": l["qty"], "price": 0,
                   "trigger_price": 0} for l in ok_legs]
        try:
            with self.fno._lock:                            # same pacing as the quote calls (shared API key)
                wait = 1.1 - (time.monotonic() - self.fno._quote_t)
                if wait > 0:
                    time.sleep(wait)
                try:
                    r = k.basket_order_margins(params, consider_positions=False, mode="compact")
                finally:
                    self.fno._quote_t = time.monotonic()
        except Exception as e:
            log.warning("Kite basket margin: %s", e)
            return {"ok": False, "msg": f"Kite margin calculator failed: {e}"}
        fin, ini = r.get("final") or {}, r.get("initial") or {}
        out = {"ok": True, "total": fin.get("total"), "span": fin.get("span"), "exposure": fin.get("exposure"),
               "premium": fin.get("option_premium"), "without_hedge": ini.get("total"),
               "src": "Kite margin calculator (NRML, hedge benefit included)",
               "at": ist_now().isoformat(timespec="seconds")}
        self._cache = {c: v for c, v in self._cache.items() if time.monotonic() - v[0] < 120}
        self._cache[key] = (time.monotonic(), out)
        return out


# ── paper book ────────────────────────────────────────────────────────────────

def apply_fill(pos: dict, side: str, qty: int, px: float) -> float:
    """Average-cost position update; returns the realised P&L of this fill (pure; tested)."""
    sq = qty if side == "B" else -qty
    net, avg = pos["net"], pos["avg"]
    realised = 0.0
    if net == 0 or (net > 0) == (sq > 0):                   # opening / adding
        pos["avg"] = (avg * abs(net) + px * qty) / (abs(net) + qty)
    else:                                                   # reducing / flipping
        close = min(abs(net), qty)
        realised = (px - avg) * close * (1 if net > 0 else -1)
        if qty > abs(net):
            pos["avg"] = px
        elif qty == abs(net):
            pos["avg"] = 0.0
    pos["net"] = net + sq
    pos["realized"] = round(pos["realized"] + realised, 2)
    pos["bought" if side == "B" else "sold"] += qty
    return realised


def legs_in(inst, legs) -> tuple[list, str]:
    """Validate basket legs [{token, side, lots}] -> ([{inst, side, lots, qty}], error)."""
    if not isinstance(legs, list) or not legs:
        return [], "the basket is empty"
    if len(legs) > MAX_LEGS:
        return [], f"at most {MAX_LEGS} legs in one basket"
    out = []
    for l in legs:
        try:
            tok, lots = int(l["token"]), int(l["lots"])
        except Exception:
            return [], "every leg needs a token and a number of lots"
        side = str(l.get("side", "")).upper()[:1]
        i = inst.get(tok)
        if i is None:
            return [], f"token {tok} is not in today's instrument list (expired?)"
        if side not in ("B", "S"):
            return [], f"{i.symbol}: side must be BUY or SELL"
        if not 1 <= lots <= MAX_LOTS:
            return [], f"{i.symbol}: lots must be 1 to {MAX_LOTS}"
        out.append({"inst": i, "side": side, "lots": lots, "qty": lots * max(1, i.lot)})
    return out, ""


class PaperBook:
    KIND, KEY = "paperbook", "book"

    def __init__(self, store, inst, pricer):
        self.store, self.inst, self.pricer = store, inst, pricer
        self.lock = threading.Lock()

    def _load(self, user) -> dict:
        b = self.store.get(user, self.KIND, self.KEY) or {}
        b.setdefault("pos", {})
        b.setdefault("fills", [])
        return b

    def _save(self, user, b):
        b["fills"] = b["fills"][-500:]
        self.store.put(user, self.KIND, self.KEY, b)

    def deploy(self, user: str, legs) -> dict:
        ok, err = legs_in(self.inst, legs)
        if err:
            return {"ok": False, "msg": err}
        px = self.pricer.prices([l["inst"].token for l in ok])
        missing = [l["inst"].symbol for l in ok if l["inst"].token not in px]
        if missing:
            return {"ok": False, "msg": "No price for " + ", ".join(missing) + " (no live tick, no Kite quote, "
                    "not in NSE's end-of-day file) — nothing was filled."}
        when = ist_now().isoformat(timespec="seconds")
        lines = []
        with self.lock:
            b = self._load(user)
            for l in sorted(ok, key=lambda x: 0 if x["side"] == "B" else 1):     # buys first, like the desk
                i, p = l["inst"], px[l["inst"].token]
                pos = b["pos"].setdefault(str(i.token), {
                    "token": i.token, "symbol": i.symbol, "exchange": i.exchange, "root": i.root, "kind": i.kind,
                    "expiry": i.expiry, "strike": i.strike, "lot": i.lot, "net": 0, "avg": 0.0, "realized": 0.0,
                    "bought": 0, "sold": 0})
                apply_fill(pos, l["side"], l["qty"], p["price"])
                b["fills"].append({"at": when, "token": i.token, "symbol": i.symbol, "side": l["side"],
                                   "lots": l["lots"], "qty": l["qty"], "price": p["price"], "src": p["src"]})
                lines.append(f"{'BUY' if l['side'] == 'B' else 'SELL'} {l['lots']} lot {i.symbol} @ {p['price']:g} ({p['src']})")
            self._save(user, b)
        return {"ok": True, "msg": "PAPER filled: " + " · ".join(lines), "fills": len(lines)}

    def exit(self, user: str, token: int | None = None) -> dict:
        """Close one paper position (token) or all of them at the latest price."""
        with self.lock:
            b = self._load(user)
            open_ = [p for k, p in b["pos"].items() if p["net"] and (token is None or int(k) == token)]
        if not open_:
            return {"ok": False, "msg": "no open paper position"}
        legs = [{"token": p["token"], "side": "S" if p["net"] > 0 else "B", "lots": 1} for p in open_]
        px = self.pricer.prices([l["token"] for l in legs])
        missing = [p["symbol"] for p in open_ if p["token"] not in px]
        if missing:
            return {"ok": False, "msg": "No price for " + ", ".join(missing) + " — not closed."}
        when = ist_now().isoformat(timespec="seconds")
        lines = []
        with self.lock:
            b = self._load(user)
            for p0 in open_:
                pos = b["pos"].get(str(p0["token"]))
                if not pos or not pos["net"]:
                    continue
                side, qty, pr = ("S" if pos["net"] > 0 else "B"), abs(pos["net"]), px[pos["token"]]
                apply_fill(pos, side, qty, pr["price"])
                b["fills"].append({"at": when, "token": pos["token"], "symbol": pos["symbol"], "side": side,
                                   "lots": qty // max(1, pos["lot"]), "qty": qty, "price": pr["price"],
                                   "src": pr["src"], "exit": True})
                lines.append(f"closed {pos['symbol']} @ {pr['price']:g}")
            self._save(user, b)
        return {"ok": True, "msg": "PAPER " + " · ".join(lines)}

    def clear_closed(self, user: str) -> dict:
        with self.lock:
            b = self._load(user)
            n = len(b["pos"])
            b["pos"] = {k: p for k, p in b["pos"].items() if p["net"]}
            self._save(user, b)
        return {"ok": True, "msg": f"removed {n - len(b['pos'])} closed position(s)"}

    def view(self, user: str) -> dict:
        with self.lock:
            b = self._load(user)
        pos = list(b["pos"].values())
        px = self.pricer.prices([p["token"] for p in pos if p["net"]]) if pos else {}
        tot_open = tot_real = 0.0
        priced = True
        for p in pos:
            r = px.get(p["token"])
            p["ltp"], p["ltp_src"] = (r["price"], r["src"]) if r else (None, None)
            p["mtm"] = round((p["ltp"] - p["avg"]) * p["net"], 2) if p["net"] and p["ltp"] is not None else 0.0
            if p["net"] and p["ltp"] is None:
                priced = False
            p["pnl"] = round(p["mtm"] + p["realized"], 2)
            tot_open += p["mtm"]
            tot_real += p["realized"]
        pos.sort(key=lambda p: (not p["net"], p["symbol"]))
        return {"book": "paper", "positions": pos, "fills": b["fills"][-100:][::-1],
                "totals": {"mtm": round(tot_open, 2), "realized": round(tot_real, 2),
                           "pnl": round(tot_open + tot_real, 2), "complete": priced}}


# ── the NSE desk (LIVE) ───────────────────────────────────────────────────────

class DeskError(Exception):
    pass


class DeskBridge:
    """A short websocket conversation with the NSE desk per request (it is a screen like any other)."""

    def __init__(self, inst, url: str = DESK_WS):
        self.inst, self.url = inst, url
        self._snap = None                                   # (monotonic, view)
        self._funds = None
        self._alock = None

    async def _open(self):
        from websockets.asyncio.client import connect
        try:
            return await asyncio.wait_for(connect(self.url, max_size=None, ping_interval=None, open_timeout=5), 6)
        except Exception as e:
            raise DeskError(f"NSE desk not reachable ({type(e).__name__}) — is the NSE terminal running?")

    @staticmethod
    async def _wait(ws, pred, timeout: float):
        end = time.monotonic() + timeout
        while True:
            left = end - time.monotonic()
            if left <= 0:
                raise DeskError("the NSE desk did not answer in time")
            try:
                raw = await asyncio.wait_for(ws.recv(), left)
            except asyncio.TimeoutError:
                raise DeskError("the NSE desk did not answer in time")
            if isinstance(raw, bytes):
                continue
            m = json.loads(raw)
            if pred(m):
                return m

    async def _hello(self, ws) -> dict:
        """The desk sends meta, status and book first on every new connection."""
        got = {}
        while len(got) < 3:
            m = await self._wait(ws, lambda m: m.get("t") in ("meta", "status", "book") and m["t"] not in got, 10)
            got[m["t"]] = m
        return got

    @staticmethod
    def _state(h) -> dict:
        st, meta = h["status"], h["meta"]
        gw = st.get("gateway") or {}
        broker = st.get("broker") or {}
        why = ""
        if st.get("mode") != "LIVE":
            why = "The NSE desk is in PAPER mode. The owner arms LIVE on the NSE desk first."
        elif gw.get("on") and not gw.get("up"):
            why = "The NSE desk's order gateway is down."
        elif broker and broker.get("ok") is False:
            why = f"Kotak's order book is not readable: {broker.get('msg', '')}"
        elif not meta.get("live_orders", True):
            why = "Live orders are switched off on the NSE desk."
        return {"mode": st.get("mode"), "arm": st.get("arm") or {}, "live_open": st.get("live_open", 0),
                "live_working": st.get("live_working", 0), "ready": not why, "why": why,
                "broker": meta.get("broker", "Kotak P"), "products": [p["name"] for p in meta.get("products", [])],
                "max_lots": meta.get("max_lots"), "url": DESK_URL}

    def _kite_of(self, p) -> dict:
        """A desk position -> the same contract in Kite's list (for the chart's own live prices)."""
        try:
            for s in self.inst.chain(p.get("name", ""), p.get("expiry", "")):
                if abs(s["strike"] - float(p.get("strike") or 0)) < 1e-6 and s.get(p.get("kind")):
                    return s[p["kind"]]
        except Exception:
            pass
        return {}

    async def view(self) -> dict:
        if self._alock is None:
            self._alock = asyncio.Lock()
        async with self._alock:
            if self._snap and time.monotonic() - self._snap[0] < DESK_CACHE_S:
                return self._snap[1]
            try:
                ws = await self._open()
                try:
                    h = await self._hello(ws)
                finally:
                    await ws.close()
            except DeskError as e:
                return {"book": "live", "ok": False, "msg": str(e), "positions": [], "url": DESK_URL}
            st = self._state(h)
            out = {"book": "live", "ok": True, "desk": st, "positions": [], "url": DESK_URL}
            if st["mode"] == "LIVE":
                for p in h["book"].get("positions", []):
                    k = self._kite_of(p)
                    out["positions"].append({
                        "symbol": p.get("symbol"), "name": p.get("name"), "kind": p.get("kind"),
                        "strike": p.get("strike"), "expiry": p.get("expiry"), "lot": p.get("lot") or 1,
                        "net": p.get("net", 0), "avg": p.get("avg", 0.0), "realized": p.get("realized", 0.0),
                        "mult": p.get("mult") or 1, "product": p.get("product"),
                        "token": k.get("token"), "desk_token": p.get("token")})
                out["orders"] = [{k: o.get(k) for k in ("id", "symbol", "side", "qty", "filled", "avg", "status",
                                                        "reason", "source", "at", "t")}
                                 for o in (h["book"].get("orders") or [])[:30]]
            else:
                out["msg"] = (f"The NSE desk is in PAPER mode — its live book is shown here only while LIVE is "
                              f"armed. Live positions open on the desk: {st['live_open']}.")
            self._snap = (time.monotonic(), out)
            return out

    async def funds(self) -> dict:
        """Kotak P free margin as the NSE desk reads it (its read-only limits() call, every 30 s)."""
        if self._alock is None:
            self._alock = asyncio.Lock()
        async with self._alock:
            if self._funds and time.monotonic() - self._funds[0] < 30:
                return self._funds[1]
            try:
                ws = await self._open()
                try:
                    await self._hello(ws)
                    rid = f"charts{next(_req)}"
                    await ws.send(json.dumps({"op": "margin", "req": rid}))
                    a = await self._wait(ws, lambda m: m.get("t") == "ack" and m.get("req") == rid, 10)
                finally:
                    await ws.close()
            except DeskError as e:
                return {"ok": False, "msg": str(e)}
            out = {"ok": bool(a.get("ok")), "available": a.get("available"), "used": a.get("used"),
                   "msg": a.get("msg", ""), "src": "Kotak P via the NSE desk"}
            self._funds = (time.monotonic(), out)
            return out

    async def deploy(self, user: str, legs) -> dict:
        ok, err = legs_in(self.inst, legs)
        if err:
            return {"ok": False, "msg": err}
        try:
            ws = await self._open()
        except DeskError as e:
            return {"ok": False, "msg": str(e)}
        try:
            st = self._state(await self._hello(ws))
            if not st["ready"]:
                return {"ok": False, "msg": "LIVE not sent: " + st["why"], "desk": st}
            bad = [l["inst"].symbol for l in ok if l["inst"].kind not in ("CE", "PE") or l["inst"].root not in st["products"]]
            if bad:
                return {"ok": False, "msg": "LIVE not sent: the NSE desk trades only "
                        f"{', '.join(st['products'])} options — not {', '.join(bad)}. Use Paper for these."}
            chains = {}
            for l in ok:
                i = l["inst"]
                key = (i.root, i.expiry)
                if key not in chains:
                    await ws.send(json.dumps({"op": "chain", "name": i.root, "expiry": i.expiry}))
                    chains[key] = await self._wait(ws, lambda m: m.get("t") == "chain" and m.get("name") == i.root, 15)
                ch = chains[key]
                if ch.get("expiry") != i.expiry:
                    return {"ok": False, "msg": f"LIVE not sent: expiry {i.expiry} of {i.root} is not on the NSE desk."}
                if int(ch.get("lot") or 0) != int(i.lot):
                    return {"ok": False, "msg": f"LIVE not sent: lot size differs for {i.symbol} "
                            f"(Kite {i.lot}, NSE desk {ch.get('lot')})."}
                row = next((r for r in ch.get("rows", []) if abs(float(r["k"]) - float(i.strike)) < 1e-6), None)
                if row is None:
                    return {"ok": False, "msg": f"LIVE not sent: strike {i.strike:g} {i.kind} is not on the NSE desk."}
                l["desk_token"] = row["ce" if i.kind == "CE" else "pe"]
            rid = f"charts{next(_req)}"
            await ws.send(json.dumps({"op": "basket", "req": rid, "source": f"charts:{user}"[:60],
                                      "legs": [{"token": l["desk_token"], "side": l["side"], "lots": l["lots"]}
                                               for l in ok]}))
            ack = await self._wait(ws, lambda m: m.get("t") == "ack" and m.get("req") == rid, 90)
            self._snap = None
            log.warning("LIVE basket via NSE desk by %s: %s -> %s", user,
                        [(l["inst"].symbol, l["side"], l["lots"]) for l in ok], ack.get("msg"))
            return {"ok": bool(ack.get("ok")), "msg": ("LIVE (Kotak P via NSE desk): " if ack.get("ok") else
                                                       "LIVE refused by the NSE desk: ") + str(ack.get("msg", ""))}
        except DeskError as e:
            return {"ok": False, "msg": f"LIVE: {e} — check the NSE desk before trying again (an order may "
                    "have been placed)." if "answer" in str(e) else str(e)}
        finally:
            await ws.close()
