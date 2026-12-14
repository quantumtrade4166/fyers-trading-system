"""Nightly download of hourly option / futures candles, so 1h (2h, 4h) F&O charts open with Kite off.

At 00:00 IST, while the day's Kite login is still valid (until 06:00), for every F&O underlying:
the current and next expiry, the STRIKES_EACH_SIDE strikes either side of the price (calls and puts),
and the two nearest futures. Candles go into the chart server's own Kite cache (history._kite_range),
so the charts use them exactly like candles saved while browsing. Only days not saved yet are asked for,
one Kite call at a time, at most one a second. Stops at STOP_AT (Kite login ends at 06:00).
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import threading
import time

from .config import CACHE, ist_now

log = logging.getLogger("charts.prefetch")

INTERVAL = "60minute"
STRIKES_EACH_SIDE = 10
EXPIRIES = 2
FUTURES = 2
FIRST_DAYS = 100            # how far back a contract seen for the first time is fetched
RUN_AT = dt.time(0, 0)      # IST
STOP_AT = dt.time(5, 30)    # IST: leave before the Kite login expires
PRUNE_AFTER_DAYS = 30       # saved candles of a contract gone from Kite's list are deleted after this
PACE_S = 0.5                # at most two Kite calls a second, only in this night window (Kite: 3/s per key;
                            # nothing trades on NSE then). Daytime chart calls keep config.KITE_PACE_S.
EXCHANGES = ("NFO", "BFO")  # NSE + BSE derivatives (not MCX)


def pick(master, spots: dict, today: dt.date) -> list:
    """[(root, inst)] to keep: near strikes of the first EXPIRIES expiries + the first FUTURES futures."""
    out = []
    roots = sorted(master.derivs.items(), key=lambda kv: (kv[0] in master.equity, kv[0]))   # indices first
    for root, d in roots:
        for f in sorted((x for x in d.get("fut", []) if x.expiry >= today.isoformat() and x.exchange in EXCHANGES),
                        key=lambda x: x.expiry)[:FUTURES]:
            out.append((root, f))
        spot = spots.get(root)
        if not spot or not d.get("opt"):
            continue
        for exp in sorted(e for e in d["opt"] if e >= today.isoformat())[:EXPIRIES]:
            strikes = sorted(d["opt"][exp])
            if not strikes:
                continue
            atm = min(range(len(strikes)), key=lambda i: abs(strikes[i] - spot))
            for k in strikes[max(0, atm - STRIKES_EACH_SIDE): atm + STRIKES_EACH_SIDE + 1]:
                for kind in ("CE", "PE"):
                    i = d["opt"][exp][k].get(kind)
                    if i is not None and i.exchange in EXCHANGES:
                        out.append((root, i))
    return out


class NightPrefetch:
    def __init__(self, hist, inst):
        self.hist, self.inst = hist, inst
        self.status = {"state": "waiting", "next_run": None, "last": None}
        self._stop = threading.Event()

    # ── which contracts, at what price ───────────────────────────────────────
    def spots(self) -> dict:
        """root -> underlying price: NSE's latest F&O file, then Kite for the rest (BSE indices)."""
        out = {}
        got = self.hist.eod.latest("fo")
        if got:
            df = got[1][["TckrSymb", "UndrlygPric"]].dropna()
            out = {r: float(p) for r, p in zip(df["TckrSymb"].str.upper(), df["UndrlygPric"]) if p > 0}
        m = self.inst.master()
        missing = [r for r, d in m.derivs.items() if d.get("opt") and r not in out]
        k = self.hist.kite.client()
        if k is not None and missing:
            names = {}
            for r in missing:
                d = m.derivs[r]
                any_i = next((v for e in d["opt"].values() for kk in e.values() for v in kk.values()), None)
                u = self.inst.underlying_of(any_i) if any_i else None
                if u is not None:
                    names[f"{u.exchange}:{u.symbol}"] = r
            try:
                q = k.ltp(list(names)) if names else {}
                for name, v in q.items():
                    if v.get("last_price"):
                        out[names[name]] = float(v["last_price"])
            except Exception as e:
                log.warning("prefetch spots from Kite: %s", e)
        return out

    def _saved_to(self, token: int) -> dt.date | None:
        _, meta = self.hist._paths(token, INTERVAL)
        try:
            return dt.date.fromisoformat(json.loads(meta.read_text())["to"])
        except Exception:
            return None

    def prune(self, cache=None) -> int:
        """Delete saved candles of contracts no longer in Kite's list (expired) once untouched PRUNE_AFTER_DAYS."""
        import shutil
        cache = cache or CACHE
        known = self.inst.master().by_token
        cutoff = time.time() - PRUNE_AFTER_DAYS * 86400
        n = 0
        for d in cache.iterdir() if cache.exists() else []:
            if not d.is_dir() or not d.name.isdigit() or int(d.name) in known:
                continue
            files = list(d.iterdir())
            if files and max(f.stat().st_mtime for f in files) > cutoff:
                continue
            shutil.rmtree(d, ignore_errors=True)
            n += 1
        return n

    # ── one night ─────────────────────────────────────────────────────────────
    def run_once(self, now: dt.datetime | None = None, sleep=time.sleep) -> dict:
        now = now or ist_now()
        today = now.date()
        last_day = today - dt.timedelta(days=1)           # the newest day that is final
        rep = {"started": now.isoformat(timespec="seconds"), "contracts": 0, "fetched": 0,
               "up_to_date": 0, "failed": 0, "stopped": "", "finished": None}
        self.status.update(state="running", last=rep)
        if not self.hist.kite.available():
            rep["stopped"] = f"Kite off: {self.hist.kite.error}"
            rep["finished"] = ist_now().isoformat(timespec="seconds")
            self.status["state"] = "waiting"
            log.warning("prefetch skipped: %s", rep["stopped"])
            return rep
        todo = pick(self.inst.master(), self.spots(), today)
        rep["contracts"] = len(todo)
        try:
            rep["pruned"] = self.prune()
        except Exception as e:
            log.warning("prefetch prune: %s", e)
        day_pace, self.hist.kite.pace = self.hist.kite.pace, PACE_S
        try:
            self._fetch_all(todo, today, last_day, rep, sleep)
        finally:
            self.hist.kite.pace = day_pace
        rep["finished"] = ist_now().isoformat(timespec="seconds")
        self.status["state"] = "waiting"
        log.info("prefetch done: %s", rep)
        return rep

    def _fetch_all(self, todo, today, last_day, rep, sleep):
        for root, i in todo:
            if self._stop.is_set():
                rep["stopped"] = "server stopping"
                break
            t = ist_now()
            if t.date() != today or t.time() >= STOP_AT:
                rep["stopped"] = f"stopped at {t:%H:%M} IST (Kite login ends 06:00)"
                break
            saved = self._saved_to(i.token)
            if saved is not None and saved >= last_day:
                rep["up_to_date"] += 1
                continue
            start = last_day - dt.timedelta(days=FIRST_DAYS) if saved is None else saved + dt.timedelta(days=1)
            t0 = time.monotonic()
            try:
                self.hist._kite_range(i.token, INTERVAL, start, last_day, False)
                rep["fetched"] += 1
            except Exception as e:
                rep["failed"] += 1
                if rep["failed"] <= 5:
                    log.warning("prefetch %s: %s", i.symbol, e)
                if "token" in str(e).lower() or not self.hist.kite.available():
                    rep["stopped"] = f"Kite stopped answering: {e}"
                    break
            wait = PACE_S - (time.monotonic() - t0)
            if wait > 0:
                sleep(wait)

    # ── schedule ──────────────────────────────────────────────────────────────
    def next_run(self, now: dt.datetime) -> dt.datetime:
        nxt = dt.datetime.combine(now.date(), RUN_AT, tzinfo=now.tzinfo)
        return nxt if nxt > now else nxt + dt.timedelta(days=1)

    def loop(self):
        while not self._stop.is_set():
            nxt = self.next_run(ist_now())
            self.status["next_run"] = nxt.isoformat(timespec="minutes")
            while not self._stop.is_set() and ist_now() < nxt:
                self._stop.wait(min(60, max(1, (nxt - ist_now()).total_seconds())))
            if self._stop.is_set():
                break
            try:
                self.run_once()
            except Exception as e:
                log.exception("prefetch run failed: %s", e)
                self.status["state"] = "waiting"

    def start(self):
        threading.Thread(target=self.loop, name="night-prefetch", daemon=True).start()

    def stop(self):
        self._stop.set()
