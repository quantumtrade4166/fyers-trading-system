"""
charts_terminal/alerts.py — server-side alert engine (runs whether or not a browser is open).

An alert compares a LEFT value with a RIGHT value using an operator:
    left / right:  {"type": "price"}                         last traded price (ticks) or bar close
                   {"type": "value", "value": 70}            a fixed number
                   {"type": "volume", "scope": "bar"|"day"}  bar volume, or today's cumulative volume
                   {"type": "ind", "ind": "rsi", "inputs": {...}, "plot": "rsi", "label": "RSI 14"}
    op:            cross | cross_up | cross_down | gt | lt   (crossing = Pine ta.crossover / crossunder)
    freq:          once | once_per_bar | once_per_min

Two ways of checking, chosen from the condition:
  * REAL-TIME (price or day volume against a number): every live tick from the shared Kite tick
    bus. The engine holds a tick-bus subscription for each such symbol.
  * BAR CLOSE (anything with an indicator, or bar volume): at each bar close of the alert's
    interval, from Kite history (the bar must be published by Kite; retried for up to a minute).
    Indicator values are computed by the SAME JavaScript the charts use (indworker.mjs in Node),
    on the same 1,500-bar window a chart first loads, so the alert and the chart agree.
Only real market data triggers an alert. Without the tick bus, real-time alerts wait (status
says so); without a Kite token, bar-close alerts wait; nothing is ever simulated.

Every trigger is written to the user's alert log (kind "alertlog") and pushed to that user's open
terminal tabs (toast, sound, desktop notification if the browser allows it).
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import shutil
import subprocess
import threading
import time
import uuid

from . import aggregate as A
from .config import HERE, IST_OFFSET, SESSION_CLOSE, SESSION_OPEN, ist_now

log = logging.getLogger("charts.alerts")

OPS = {"cross": "crossing", "cross_up": "crossing up", "cross_down": "crossing down",
       "gt": "greater than", "lt": "less than"}
FREQS = {"once": "Only once", "once_per_bar": "Once per bar", "once_per_min": "Once per minute"}
GRACE_S = 4                 # wait after a bar boundary before asking Kite for the closed bar
RETRY_S = 5
RETRY_FOR_S = 60
IND_BARS = 1500             # same first window a chart loads, so seeded EMAs match the chart
LOG_KEEP = 500


# ── pure helpers (tested) ─────────────────────────────────────────────────────

def crossed(op: str, a0, b0, a1, b1) -> bool:
    """Is the condition true now? (a0, b0) = previous values, (a1, b1) = current values."""
    if a1 is None or b1 is None:
        return False
    if op == "gt":
        return a1 > b1
    if op == "lt":
        return a1 < b1
    if a0 is None or b0 is None:
        return False
    up = a1 > b1 and a0 <= b0
    dn = a1 < b1 and a0 >= b0
    return up if op == "cross_up" else dn if op == "cross_down" else (up or dn)


def is_realtime(a: dict) -> bool:
    L, R = a["left"], a["right"]
    rt = lambda s: s["type"] == "price" or (s["type"] == "volume" and s.get("scope") == "day")
    return rt(L) and R["type"] == "value"


def _session(exchange: str):
    ex = exchange if exchange in SESSION_OPEN else "NSE"
    o, c = SESSION_OPEN[ex], SESSION_CLOSE[ex]
    return o[0] * 3600 + o[1] * 60, c[0] * 3600 + c[1] * 60


def _weekday(day0: int) -> int:
    return dt.datetime.fromtimestamp(day0, dt.timezone.utc).weekday()


def next_boundary(now_ct: int, tf: A.TF, exchange: str) -> int:
    """The next bar close (chart time) after now: session open + k × interval, and the session
    close (where the last, shorter bar ends). Weekends are skipped; exchange holidays are not
    known here — on a holiday the check simply finds no new bar."""
    o, c = _session(exchange)
    span = tf.n * 60 if tf.kind == "m" else None
    today0 = now_ct - now_ct % 86400
    for d in range(0, 9):
        day0 = today0 + d * 86400
        if _weekday(day0) >= 5:
            continue
        if span is None:
            cands = [day0 + c]
        else:
            cands = list(range(day0 + o + span, day0 + c, span)) + [day0 + c]
        for b in cands:
            if b > now_ct:
                return b
    return now_ct + 86400


def bar_for_boundary(bars: list, boundary: int, tf: A.TF):
    """Closed bars for a boundary and whether the bar ending there is in (Kite publishes it
    a few seconds late). bars: [[t, o, h, l, c, v, ...], ...] ascending."""
    if tf.kind == "m":
        span = tf.n * 60
        closed = [b for b in bars if b[0] < boundary]
        ready = bool(closed) and closed[-1][0] >= boundary - span
    else:
        day = boundary - boundary % 86400
        closed = [b for b in bars if b[0] - b[0] % 86400 <= day]
        ready = bool(closed) and closed[-1][0] - closed[-1][0] % 86400 == day
    return closed, ready


def describe(a: dict) -> str:
    def side(s):
        t = s["type"]
        if t == "price":
            return "Price"
        if t == "value":
            return f"{s['value']:g}"
        if t == "volume":
            return "Volume (bar)" if s.get("scope") == "bar" else "Volume (day)"
        return s.get("label") or f"{s.get('ind')}.{s.get('plot')}"
    return f"{a['symbol']} {side(a['left'])} {OPS.get(a['op'], a['op'])} {side(a['right'])}"


def validate(a: dict, inst) -> dict:
    """Normalise an alert from the browser. Raises ValueError with a readable reason."""
    out = {k: a.get(k) for k in ("id", "name", "message", "expires", "created")}
    tok = int(a.get("token") or 0)
    i = inst.get(tok)
    if i is None:
        raise ValueError("unknown symbol")
    out.update(token=tok, symbol=i.symbol, exchange=i.exchange)
    op = a.get("op")
    if op not in OPS:
        raise ValueError("pick a condition")
    out["op"] = op
    freq = a.get("freq") or "once"
    if freq not in FREQS:
        raise ValueError("pick how often the alert may trigger")
    out["freq"] = freq
    tf = A.parse_tf(str(a.get("tf") or "5"))
    if not ((tf.kind == "m" and 1 <= tf.n <= 375) or (tf.kind == "D" and tf.n == 1)):
        raise ValueError("alerts work on minute intervals (1–375) or 1 day")
    out["tf"] = tf.text
    for k in ("left", "right"):
        s = a.get(k) or {}
        t = s.get("type")
        if t == "price":
            out[k] = {"type": "price"}
        elif t == "value":
            try:
                out[k] = {"type": "value", "value": float(s.get("value"))}
            except (TypeError, ValueError):
                raise ValueError("enter a number to compare with")
        elif t == "volume":
            out[k] = {"type": "volume", "scope": "day" if s.get("scope") == "day" else "bar"}
        elif t == "ind":
            if not s.get("ind") or not s.get("plot"):
                raise ValueError("pick an indicator line")
            out[k] = {"type": "ind", "ind": str(s["ind"]), "inputs": dict(s.get("inputs") or {}),
                      "plot": str(s["plot"]), "label": str(s.get("label") or "")}
        else:
            raise ValueError("incomplete condition")
    if out["left"]["type"] == "value":
        raise ValueError("the left side cannot be a fixed number")
    rt = is_realtime(out)
    day_vol = any(out[k]["type"] == "volume" and out[k]["scope"] == "day" for k in ("left", "right"))
    if day_vol and not rt:
        raise ValueError("day volume can only be compared with a number")
    out["mode"] = "realtime" if rt else "bar"
    if out["mode"] == "bar" and freq == "once_per_min":
        out["freq"] = "once_per_bar"
    out["active"] = bool(a.get("active", True))
    out["notify"] = {"sound": bool((a.get("notify") or {}).get("sound", True)),
                     "desktop": bool((a.get("notify") or {}).get("desktop", True)),
                     "whatsapp": bool((a.get("notify") or {}).get("whatsapp", False))}
    out["id"] = out["id"] or uuid.uuid4().hex[:12]
    out["name"] = (out["name"] or describe(out))[:120]
    out["message"] = (out["message"] or "")[:500]
    out["created"] = out["created"] or ist_now().isoformat(timespec="seconds")
    if out["expires"]:
        try:
            dt.datetime.fromisoformat(out["expires"])
        except ValueError:
            raise ValueError("expiry must be a date and time")
    for k in ("fired", "last_fired", "last_bar"):
        out[k] = a.get(k) if a.get(k) is not None else (0 if k == "fired" else None)
    return out


# ── indicator values through the charts' own JavaScript ──────────────────────

class IndWorker:
    def __init__(self):
        self.node = shutil.which("node")
        self.proc = None
        self.lock = threading.Lock()
        self.seq = 0

    def available(self) -> bool:
        return self.node is not None

    def calc(self, ind: str, inputs: dict, bars: list, last: int = 2) -> dict:
        if not self.node:
            raise RuntimeError("indicator alerts need Node.js on the server")
        B = {"t": [], "o": [], "h": [], "l": [], "c": [], "v": []}
        for b in bars:
            for k, x in zip("tohlcv", b[:6]):
                B[k].append(x)
        with self.lock:
            if self.proc is None or self.proc.poll() is not None:
                self.proc = subprocess.Popen([self.node, str(HERE / "indworker.mjs")], cwd=str(HERE),
                                             stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                             stderr=subprocess.DEVNULL, text=True, encoding="utf-8")
            self.seq += 1
            self.proc.stdin.write(json.dumps({"id": self.seq, "ind": ind, "inputs": inputs, "bars": B, "last": last}) + "\n")
            self.proc.stdin.flush()
            line = self.proc.stdout.readline()
        if not line:
            self.proc = None
            raise RuntimeError("indicator worker stopped")
        r = json.loads(line)
        if r.get("error"):
            raise RuntimeError(r["error"])
        return r["plots"]

    def close(self):
        if self.proc and self.proc.poll() is None:
            self.proc.kill()


# ── the engine ────────────────────────────────────────────────────────────────

class AlertEngine:
    def __init__(self, store, hist, inst, hub=None, notify=lambda user, msg: None, worker: IndWorker | None = None):
        self.store, self.hist, self.inst, self.hub = store, hist, inst, hub
        self.notify = notify
        self.worker = worker or IndWorker()
        self.lock = threading.RLock()
        self.alerts: dict[tuple, dict] = {}      # (user, id) -> alert
        self.state: dict[tuple, dict] = {}       # (user, id) -> {next, boundary, retry_until, note, busy}
        self.last_px: dict[int, float] = {}
        self.last_vol: dict[int, float] = {}
        self.held: set[int] = set()              # tick-bus tokens this engine holds
        self.reload()

    # loading -------------------------------------------------------------
    def reload(self):
        with self.lock:
            fresh = {}
            for user, key, body in self.store.all_users("alert"):
                fresh[(user, key)] = body
            self.alerts = fresh
            self.state = {k: self.state.get(k, {}) for k in fresh}
            want = {a["token"] for a in fresh.values() if a.get("active") and a.get("mode") == "realtime"}
        if self.hub is not None:
            add, drop = want - self.held, self.held - want
            if add:
                refused = self.hub.acquire(add)
                for t in refused:
                    for k, a in self.alerts.items():
                        if a["token"] == t:
                            self.state[k]["note"] = "live feed budget full today — cannot watch this symbol"
                self.held |= add - set(refused)
            if drop:
                self.hub.release(drop)
                self.held -= drop

    def list(self, user: str) -> list[dict]:
        with self.lock:
            out = []
            for (u, k), a in self.alerts.items():
                if u != user:
                    continue
                out.append({**a, "text": describe(a), "status": self._status((u, k), a)})
            return sorted(out, key=lambda a: a.get("created") or "", reverse=True)

    def _status(self, key, a) -> dict:
        st = self.state.get(key, {})
        if a.get("expired"):
            return {"state": "expired", "note": "expired"}
        if not a.get("active"):
            return {"state": "triggered" if a.get("freq") == "once" and a.get("fired") else "inactive",
                    "note": "triggered — switch on to re-arm" if a.get("freq") == "once" and a.get("fired") else "off"}
        if st.get("note"):
            return {"state": "waiting", "note": st["note"]}
        if a.get("mode") == "realtime":
            bus = bool(self.hub and self.hub.bus_up)
            return {"state": "active" if bus else "waiting",
                    "note": "watching live ticks" if bus else "waiting for the live tick feed"}
        if not self.hist.kite.available():
            return {"state": "waiting", "note": f"waiting for a Kite session ({self.hist.kite.error})"}
        nxt = st.get("boundary")
        tfl = f"{a['tf']}m" if a["tf"].isdigit() else "1D"
        return {"state": "active", "note": f"checked at each {tfl} bar close" +
                (f" · next {A.chart_time_to_ist(nxt):%d-%b %H:%M}" if nxt else "")}

    # writes from the API ---------------------------------------------------
    def save(self, user: str, body: dict) -> dict:
        a = validate(body, self.inst)
        old = self.alerts.get((user, a["id"]))
        if old and body.get("rearm"):
            a["fired"], a["last_fired"], a["last_bar"], a["expired"] = old.get("fired", 0), None, None, False
        if a["mode"] == "bar" and any(a[k]["type"] == "ind" for k in ("left", "right")) and not self.worker.available():
            raise ValueError("indicator alerts need Node.js on the server, which is not installed")
        self.store.put(user, "alert", a["id"], a)
        with self.lock:
            self.state[(user, a["id"])] = {}
        self.reload()
        return a

    def delete(self, user: str, aid: str) -> bool:
        ok = self.store.delete(user, "alert", aid)
        self.reload()
        return ok

    def log(self, user: str, limit: int = 200) -> list[dict]:
        items = self.store.list(user, "alertlog", True)
        items.sort(key=lambda x: x["key"], reverse=True)
        return [x["body"] for x in items[:limit]]

    def clear_log(self, user: str):
        for x in self.store.list(user, "alertlog"):
            self.store.delete(user, "alertlog", x["key"])

    # real-time checks (tick-bus thread) --------------------------------------
    def on_tick(self, tok: int, q: dict):
        px, vol = q.get("ltp"), q.get("v")
        prev_px, prev_vol = self.last_px.get(tok), self.last_vol.get(tok)
        if px is not None:
            self.last_px[tok] = px
        if vol is not None:
            self.last_vol[tok] = vol
        t = q.get("t") or int(time.time()) + IST_OFFSET
        fire = []
        with self.lock:
            for key, a in self.alerts.items():
                if a["token"] != tok or not a.get("active") or a.get("mode") != "realtime":
                    continue
                if self._expired(key, a):
                    continue
                L = a["left"]
                if L["type"] == "price":
                    a0, a1 = prev_px, px
                else:
                    a0, a1 = prev_vol, vol
                b = a["right"]["value"]
                if crossed(a["op"], a0, b, a1, b) and self._allowed(a, t):
                    fire.append((key, a, a1))
        for key, a, v in fire:
            self._fire(key, a, v, t)

    def _allowed(self, a: dict, t: int) -> bool:
        lf = a.get("last_fired")
        if a["freq"] == "once":
            return True
        if lf is None:
            return True
        if a["freq"] == "once_per_min":
            return t - lf >= 60
        tf = A.parse_tf(a["tf"])
        span = tf.n * 60 if tf.kind == "m" else 86400
        return (t // span) != (lf // span)

    def _expired(self, key, a) -> bool:
        e = a.get("expires")
        if not e:
            return False
        when = dt.datetime.fromisoformat(e)
        if when.tzinfo is None:
            when = when.replace(tzinfo=ist_now().tzinfo)
        if ist_now() > when:
            a["active"], a["expired"] = False, True
            self.store.put(key[0], "alert", key[1], a)
            return True
        return False

    def _fire(self, key, a, value, t, bar=None):
        user, aid = key
        with self.lock:
            a["fired"] = (a.get("fired") or 0) + 1
            a["last_fired"] = t
            if bar is not None:
                a["last_bar"] = bar
            if a["freq"] == "once":
                a["active"] = False
            self.store.put(user, "alert", aid, a)
        when = A.chart_time_to_ist(t)
        entry = {"alert_id": aid, "token": a["token"], "name": a["name"], "symbol": a["symbol"], "text": describe(a),
                 "message": a.get("message") or "", "value": value, "t": t,
                 "time": f"{when:%d-%b-%Y %H:%M:%S}", "tf": a["tf"], "mode": a["mode"]}
        self.store.put(user, "alertlog", f"{int(time.time() * 1000):013d}-{aid}", entry)
        olds = sorted(x["key"] for x in self.store.list(user, "alertlog"))
        for k in olds[:-LOG_KEEP]:
            self.store.delete(user, "alertlog", k)
        log.info("alert %s fired for %s: %s", aid, user, entry["text"])
        if a["freq"] == "once":
            self.reload()
        self.notify(user, {"type": "alert", **entry, "notify": a.get("notify") or {}})

    # bar-close checks (async loop, work in a thread) -------------------------
    def due(self, now_ct: int | None = None) -> list[tuple]:
        """Alerts whose next bar check is due now (marks them busy)."""
        now_ct = now_ct or int(time.time()) + 19800
        out = []
        with self.lock:
            for key, a in self.alerts.items():
                if not a.get("active") or a.get("mode") != "bar":
                    continue
                if self._expired(key, a):
                    continue
                st = self.state.setdefault(key, {})
                if st.get("busy"):
                    continue
                if not st.get("boundary"):
                    st["boundary"] = next_boundary(now_ct, A.parse_tf(a["tf"]), a["exchange"])
                    st["next"] = st["boundary"] + GRACE_S
                if now_ct >= st["next"]:
                    st["busy"] = True
                    out.append(key)
        return out

    def check_bar(self, key, now_ct: int | None = None):
        """Evaluate one bar alert at its boundary (blocking: Kite + Node)."""
        now_ct = now_ct or int(time.time()) + 19800
        with self.lock:
            a = self.alerts.get(key)
            st = self.state.setdefault(key, {})
        if a is None:
            return
        try:
            tf = A.parse_tf(a["tf"])
            b = st["boundary"]
            uses_ind = any(a[k]["type"] == "ind" for k in ("left", "right"))
            r = self.hist.bars(a["token"], a["tf"], count=IND_BARS if uses_ind else 5)
            if r.get("source") != "kite":
                st["note"] = "waiting for Kite history (the offline archive is not live data)"
                st["next"] = now_ct + 60
                return
            closed, ready = bar_for_boundary(r["bars"], b, tf)
            if not ready or len(closed) < 2:
                if now_ct < b + GRACE_S + RETRY_FOR_S:
                    st["next"] = now_ct + RETRY_S            # Kite publishes the bar a little late
                    return
                st["note"] = ""
                self._advance(st, now_ct, tf, a)           # no bar at all (holiday / no trades)
                return
            if a.get("last_bar") == closed[-1][0]:
                self._advance(st, now_ct, tf, a)
                return
            vals = {k: self._series(a[k], closed) for k in ("left", "right")}
            (a0, a1), (b0, b1) = vals["left"], vals["right"]
            st["note"] = ""
            st["last_values"] = {"left": a1, "right": b1}
            if crossed(a["op"], a0, b0, a1, b1):
                self._fire(key, a, a1, b, bar=closed[-1][0])
            self._advance(st, now_ct, tf, a)
        except Exception as e:
            log.warning("alert %s: %s", key, e)
            st["note"] = f"error: {e}"
            st["next"] = now_ct + 60
        finally:
            st["busy"] = False

    def _advance(self, st, now_ct, tf, a):
        st["boundary"] = next_boundary(max(now_ct, st["boundary"]), tf, a["exchange"])
        st["next"] = st["boundary"] + GRACE_S

    def _series(self, s: dict, closed: list) -> tuple:
        t = s["type"]
        if t == "value":
            return s["value"], s["value"]
        if t == "price":
            return closed[-2][4], closed[-1][4]
        if t == "volume":
            return closed[-2][5], closed[-1][5]
        p = self.worker.calc(s["ind"], s["inputs"], closed, last=2).get(s["plot"])
        if p is None:
            raise RuntimeError(f"{s.get('label') or s['ind']} has no line '{s['plot']}'")
        return p[0], p[1]

    def capabilities(self) -> dict:
        return {"node": self.worker.available(), "bus": bool(self.hub and self.hub.bus_up),
                "kite": self.hist.kite.available(), "kite_error": self.hist.kite.error}
