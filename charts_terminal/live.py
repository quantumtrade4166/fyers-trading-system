"""
charts_terminal/live.py — live ticks from the shared Kite tick bus, fanned out to browser tabs.

The terminal is one more LOCAL consumer of the tick bus (127.0.0.1:47670); it never opens its own
Zerodha websocket. The bus never unsubscribes tokens at Kite (only at the bus), so this service keeps
a DAILY budget of distinct tokens (config.MAX_LIVE_TOKENS) to never push the shared Kite socket
towards its 3,000-token limit and put the trading engines at risk.

Per token it keeps:
  * the latest quote (ltp, day o/h/l, previous close, cumulative volume, OI),
  * every tick since the last flush as [t, price, volume-delta] — the browser builds bars from these
    with the same bucket rule as aggregate.py, so a bar is exact even across a flush,
  * 1-second bars (for 1s–30s charts, which have no history anywhere),
  * a tick-estimated volume-at-price map for the day (volume increase put at the tick's price,
    split buy/sell by the tick rule). Labelled as an estimate everywhere it is shown.
"""
from __future__ import annotations

import asyncio
import collections
import datetime as dt
import logging
import threading
import time

from .config import BUS_HOST, BUS_PORT, IST_OFFSET, MAX_LIVE_TOKENS, SECONDS_BUFFER, ist_now

log = logging.getLogger("charts.live")


def _chart_t(v) -> int:
    """Kite tick datetime (naive, machine-local, from fromtimestamp) -> chart seconds."""
    if isinstance(v, dt.datetime):
        if v.tzinfo is None:
            return int(v.timestamp()) + IST_OFFSET
        return int(v.timestamp()) + IST_OFFSET
    return int(time.time()) + IST_OFFSET


class TokenState:
    __slots__ = ("token", "quote", "pending", "last_cum", "secs", "vap", "vap_day",
                 "last_price", "last_dir", "first_t", "touched")

    def __init__(self, token: int):
        self.token = token
        self.quote: dict = {}
        self.pending: list = []
        self.last_cum = None
        self.secs = collections.deque()          # [t, o, h, l, c, v]
        self.vap: dict = {}                      # price -> [buy, sell]
        self.vap_day = None
        self.last_price = None
        self.last_dir = 1
        self.first_t = None
        self.touched = time.monotonic()


class LiveHub:
    def __init__(self, tick_size=lambda tok: 0.05, connect: bool = True):
        self.tick_size = tick_size
        self.states: dict[int, TokenState] = {}
        self.refs: collections.Counter = collections.Counter()
        self.lock = threading.RLock()
        self.loop: asyncio.AbstractEventLoop | None = None
        self.clients: set = set()
        self.bus_up = False
        self.last_tick_at = 0.0
        self.budget_day = ist_now().date()
        self.budget: set[int] = set()
        self.ticker = None
        self.listeners: list = []          # fn(token, quote) after each tick (alert engine)
        if connect:
            self._start_bus()

    # ── bus ───────────────────────────────────────────────────────────────
    def _start_bus(self):
        try:
            import sys
            from .config import REPO
            p = str(REPO / "live_trading_options")
            if p not in sys.path:
                sys.path.insert(0, p)
            from tickbus.bus_client import BusTicker
        except Exception as e:
            log.error("tick bus client unavailable: %s", e)
            return
        t = BusTicker(host=BUS_HOST, port=BUS_PORT, log=lambda *a: None)
        t.on_ticks = lambda ws, ticks: self.on_ticks(ticks)
        t.on_connect = lambda ws, r: self._set_bus(True)
        t.on_close = lambda ws, c, r: self._set_bus(False)
        t.on_error = lambda ws, e: None
        self.ticker = t
        t.connect(threaded=True)

    def _set_bus(self, up: bool):
        self.bus_up = up
        log.info("tick bus %s", "connected" if up else "disconnected")

    def status(self) -> dict:
        age = time.time() - self.last_tick_at if self.last_tick_at else None
        return {"bus": self.bus_up, "last_tick_age_s": round(age, 1) if age is not None else None,
                "tokens_watched": len(self.refs), "budget_used": len(self.budget),
                "budget": MAX_LIVE_TOKENS}

    # ── subscriptions ─────────────────────────────────────────────────────
    def acquire(self, tokens) -> list[int]:
        """Reference-count tokens; subscribe new ones in FULL mode. Returns those refused (budget)."""
        refused, new = [], []
        with self.lock:
            today = ist_now().date()
            if today != self.budget_day:
                self.budget_day, self.budget = today, set(self.refs)
            for tok in tokens:
                tok = int(tok)
                if tok not in self.budget and len(self.budget) >= MAX_LIVE_TOKENS:
                    refused.append(tok)
                    continue
                self.budget.add(tok)
                if self.refs[tok] == 0:
                    new.append(tok)
                    self.states.setdefault(tok, TokenState(tok))
                self.refs[tok] += 1
                self.states[tok].touched = time.monotonic()
        if new and self.ticker is not None:
            self.ticker.subscribe(new)
            self.ticker.set_mode(self.ticker.MODE_FULL, new)
        return refused

    def release(self, tokens):
        gone = []
        with self.lock:
            for tok in tokens:
                tok = int(tok)
                if self.refs[tok] > 0:
                    self.refs[tok] -= 1
                    if self.refs[tok] == 0:
                        del self.refs[tok]
                        gone.append(tok)
        # Keep state (seconds bars, VAP) for tokens dropped recently; tell the bus to stop
        # forwarding them to us. The bus itself keeps Kite subscribed until its nightly restart.
        if gone and self.ticker is not None:
            try:
                from tickbus.protocol import T_UNSUBSCRIBE, pack
                with self.ticker._lock:
                    for t in gone:
                        self.ticker._desired.pop(t, None)
                self.ticker._safe_send(pack({"type": T_UNSUBSCRIBE, "tokens": gone}))
            except Exception as e:
                log.warning("unsubscribe failed: %s", e)

    # ── ticks (bus thread) ────────────────────────────────────────────────
    def on_ticks(self, ticks: list[dict]):
        now = time.time()
        self.last_tick_at = now
        seen = []
        with self.lock:
            for tk in ticks:
                tok = tk.get("instrument_token")
                st = self.states.get(tok)
                if st is None:
                    continue
                self._apply(st, tk)
                if self.listeners and st.quote:
                    seen.append((tok, dict(st.quote)))
        for tok, q in seen:                     # outside the lock, in tick order
            for fn in self.listeners:
                try:
                    fn(tok, q)
                except Exception as e:
                    log.warning("tick listener: %s", e)

    def _apply(self, st: TokenState, tk: dict):
        p = tk.get("last_price")
        if p is None:
            return
        t = _chart_t(tk.get("exchange_timestamp") or tk.get("last_trade_time"))
        cum = tk.get("volume_traded")
        dv = 0
        if cum is not None:
            if st.last_cum is not None and cum >= st.last_cum:
                dv = cum - st.last_cum
            st.last_cum = cum
        ohlc = tk.get("ohlc") or {}
        pc = ohlc.get("close") or 0
        q = st.quote
        q.update({"ltp": p, "t": t, "o": ohlc.get("open"), "h": ohlc.get("high"),
                  "l": ohlc.get("low"), "pc": pc, "v": cum, "oi": tk.get("oi"),
                  "oih": tk.get("oi_day_high"), "oil": tk.get("oi_day_low"),
                  "atp": tk.get("average_traded_price"), "bq": tk.get("total_buy_quantity"),
                  "sq": tk.get("total_sell_quantity")})
        if pc:
            q["chg"] = round(p - pc, 4)
            q["chgp"] = round((p - pc) / pc * 100, 3)
        st.pending.append([t, p, dv])
        # 1-second bars
        if st.first_t is None:
            st.first_t = t
        secs = st.secs
        if secs and secs[-1][0] == t:
            b = secs[-1]
            b[2] = max(b[2], p); b[3] = min(b[3], p); b[4] = p; b[5] += dv
        elif not secs or t > secs[-1][0]:
            secs.append([t, p, p, p, p, dv])
            while secs and secs[0][0] < t - SECONDS_BUFFER:
                secs.popleft()
        # tick-estimated volume at price (tick rule for the buy/sell split)
        day = t - t % 86400
        if st.vap_day != day:
            st.vap, st.vap_day = {}, day
        if dv:
            if st.last_price is not None and p != st.last_price:
                st.last_dir = 1 if p > st.last_price else -1
            ts = self.tick_size(st.token) or 0.05
            key = round(round(p / ts) * ts, 6)
            cell = st.vap.setdefault(key, [0, 0])
            cell[0 if st.last_dir > 0 else 1] += dv
        st.last_price = p

    # ── reads ─────────────────────────────────────────────────────────────
    def quote(self, tok: int) -> dict | None:
        st = self.states.get(int(tok))
        return dict(st.quote) if st and st.quote else None

    def seconds(self, tok: int, n: int, count: int = 2000) -> dict:
        st = self.states.get(int(tok))
        if not st or not st.secs:
            return {"bars": [], "since": None}
        out = []
        for b in list(st.secs):
            s = b[0] - b[0] % n
            if out and out[-1][0] == s:
                o = out[-1]
                o[2] = max(o[2], b[2]); o[3] = min(o[3], b[3]); o[4] = b[4]; o[5] += b[5]
            else:
                out.append([s, b[1], b[2], b[3], b[4], b[5], 0])
        return {"bars": out[-count:], "since": st.first_t}

    def vap(self, tok: int) -> dict:
        st = self.states.get(int(tok))
        if not st or not st.vap:
            return {"day": None, "rows": []}
        with self.lock:
            rows = [[p, b, s] for p, (b, s) in sorted(st.vap.items())]
        return {"day": st.vap_day, "since": st.first_t, "rows": rows}

    # ── fan-out to browser tabs (asyncio side) ────────────────────────────
    def drain(self) -> dict:
        """Pending ticks per token since the last call (called every flush by the server)."""
        out = {}
        with self.lock:
            for tok, st in self.states.items():
                if st.pending:
                    out[tok] = (st.pending, dict(st.quote))
                    st.pending = []
        return out
