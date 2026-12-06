"""
charts_terminal/fno.py — the NSE F&O stock manager: universe changes, sectors, a market board and
option-chain quotes.

Universe   — every NSE equity with stock futures in Kite's NFO instrument list (instruments.py),
             rebuilt daily. Each day's list is kept on disk so additions / removals against the
             previous list can be shown. Nothing is hard-coded.
Sectors    — the "Industry" column of NSE's official Nifty 500 constituent file (downloaded weekly,
             cached). A stock outside the Nifty 500 shows "Other (not in Nifty 500)" — never a guess.
Board      — Kite REST `quote` for every F&O equity and its nearest future, one call (≤ 500
             instruments), at most once every QUOTE_MIN_S seconds. Price fields come from the equity,
             OI from the nearest future. This does not touch the tick bus or its daily token budget.
OI change  — Kite quotes carry no previous OI, so it is today's OI minus the future's OI at the
             close of the previous session (Kite daily candles with oi=True, fetched once a day in
             the background, paced with the history calls). Until a stock's candle is in, its OI
             change shows as unknown.
Chain      — Kite quote for every contract of one expiry (CE + PE, batched by 500).
Without a Kite token everything still lists (contracts, expiries, lots) and prices are null with
the reason in `note`.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import json
import logging
import threading
import time

from . import eod as EOD
from .config import KITE_QUOTE_GAP_S, MASTER, QUOTE_MIN_S, ist_now

log = logging.getLogger("charts.fno")

SECTOR_URL = "https://niftyindices.com/IndexConstituent/ind_nifty500list.csv"
SECTOR_MAX_AGE_DAYS = 7
OTHER_SECTOR = "Other (not in Nifty 500)"


# ── pure helpers (tested) ─────────────────────────────────────────────────────

def parse_sectors(text: str) -> dict[str, str]:
    """NSE constituent CSV -> {symbol: industry}."""
    out = {}
    for r in csv.DictReader(io.StringIO(text)):
        sym, ind = (r.get("Symbol") or "").strip(), (r.get("Industry") or "").strip()
        if sym and ind:
            out[sym] = ind
    return out


def universe_changes(today: list[str], previous: list[str] | None) -> dict:
    if previous is None:
        return {"added": [], "removed": [], "previous": None}
    a, b = set(today), set(previous)
    return {"added": sorted(a - b), "removed": sorted(b - a)}


def prev_session_oi(candles: list[list], session_date: str) -> int | None:
    """OI at the close of the last session before `session_date` (candles: [[YYYY-MM-DD, oi], ...])."""
    best = None
    for d, oi in candles:
        if d < session_date and oi is not None and (best is None or d > best[0]):
            best = (d, oi)
    return best[1] if best else None


def board_row(eq_q: dict | None, fut_q: dict | None, prev_oi: int | None) -> dict:
    """One F&O board row from Kite quotes (either may be missing)."""
    row = {"ltp": None, "chg": None, "chgp": None, "o": None, "h": None, "l": None, "pc": None,
           "v": None, "oi": None, "oi_chg": None, "oi_chgp": None, "t": None}
    if eq_q:
        o = eq_q.get("ohlc") or {}
        ltp, pc = eq_q.get("last_price"), o.get("close")
        row.update(ltp=ltp, o=o.get("open"), h=o.get("high"), l=o.get("low"), pc=pc,
                   v=eq_q.get("volume"), t=_ts(eq_q.get("last_trade_time") or eq_q.get("timestamp")))
        if ltp is not None and pc:
            row["chg"] = round(ltp - pc, 4)
            row["chgp"] = round((ltp - pc) / pc * 100, 3)
    if fut_q:
        oi = fut_q.get("oi")
        row["oi"] = oi
        if oi is not None and prev_oi:
            row["oi_chg"] = oi - prev_oi
            row["oi_chgp"] = round((oi - prev_oi) / prev_oi * 100, 3)
    return row


def quote_row(q: dict | None) -> dict | None:
    if not q:
        return None
    o = q.get("ohlc") or {}
    ltp, pc = q.get("last_price"), o.get("close")
    r = {"ltp": ltp, "pc": pc, "v": q.get("volume"), "oi": q.get("oi"),
         "oih": q.get("oi_day_high"), "oil": q.get("oi_day_low"), "t": _ts(q.get("last_trade_time"))}
    if ltp is not None and pc:
        r["chg"] = round(ltp - pc, 4)
        r["chgp"] = round((ltp - pc) / pc * 100, 3)
    return r


def _ts(v) -> int | None:
    """Kite datetime (naive IST) -> chart seconds (IST epoch)."""
    if isinstance(v, dt.datetime):
        return int(v.replace(tzinfo=dt.timezone.utc).timestamp())
    return None


# ── the manager ───────────────────────────────────────────────────────────────

class FnoManager:
    def __init__(self, instruments, kite):
        self.inst = instruments
        self.kite = kite                       # history.KiteSource (shares its pacing lock)
        self._lock = threading.Lock()
        self._board = None
        self._board_t = 0.0
        self._quote_t = 0.0                  # last Kite quote call (board and chains share the pace)
        self._chain_cache: dict = {}         # (root, expiry) -> (monotonic, quotes)
        self.eod = EOD.EodFiles()            # NSE end-of-day files when Kite is not logged in
        self._sectors: dict | None = None
        self._sector_date = None
        self._oi: dict[int, list] = {}         # future token -> [[date, oi], ...]
        self._oi_day = None
        self._oi_thread = None

    # universe ------------------------------------------------------------
    def universe(self) -> dict:
        m = self.inst.master()
        sectors = self.sectors()
        stocks = []
        for sym in m.fno_stocks:
            eq, d = m.equity[sym], m.derivs[sym]
            futs = d["fut"]
            stocks.append({**eq.public(), "sector": sectors["map"].get(sym, OTHER_SECTOR),
                           "lot": futs[0].lot if futs else None,
                           "fut": futs[0].public() if futs else None,
                           "futures": [f.public() for f in futs],
                           "expiries": sorted(d["opt"])})
        day = (m.files.get("NFO") or {}).get("date")
        changes = self._changes(m.fno_stocks, day)
        return {"stocks": stocks, "count": len(stocks), "as_of": m.files.get("NFO"),
                "loaded_at": m.loaded_at, "changes": changes,
                "sectors": {"source": sectors["source"], "date": sectors["date"]}}

    def _changes(self, today: list[str], day: str | None) -> dict:
        if not day:
            return universe_changes(today, None)
        f = MASTER / f"fno_universe_{day}.json"
        if not f.exists():
            f.write_text(json.dumps(today), encoding="utf-8")
        olds = sorted(p for p in MASTER.glob("fno_universe_*.json") if p.stem.split("_")[-1] < day)
        for p in olds[:-5]:
            p.unlink(missing_ok=True)
        if not olds:
            return universe_changes(today, None)
        prev = json.loads(olds[-1].read_text(encoding="utf-8"))
        out = universe_changes(today, prev)
        out["previous"] = olds[-1].stem.split("_")[-1]
        return out

    # sectors -------------------------------------------------------------
    def sectors(self) -> dict:
        today = ist_now().date()
        if self._sectors is not None and self._sector_date == today:
            return self._sectors
        files = sorted(MASTER.glob("nifty500_*.csv"))
        newest = files[-1] if files else None
        text, date = None, None
        if newest:
            d = dt.date.fromisoformat(newest.stem.split("_")[-1])
            if (today - d).days < SECTOR_MAX_AGE_DAYS:
                text, date = newest.read_text(encoding="utf-8"), d.isoformat()
        if text is None:
            try:
                import requests
                t = requests.get(SECTOR_URL, timeout=20, headers={"User-Agent": "Mozilla/5.0"}).text
                if "Industry" not in t[:200]:
                    raise RuntimeError(f"unexpected reply {t[:80]!r}")
                (MASTER / f"nifty500_{today.isoformat()}.csv").write_text(t, encoding="utf-8")
                for p in files[:-2]:
                    p.unlink(missing_ok=True)
                text, date = t, today.isoformat()
            except Exception as e:
                log.warning("sector list download failed: %s", e)
                if newest:
                    text, date = newest.read_text(encoding="utf-8"), newest.stem.split("_")[-1]
        self._sectors = {"map": parse_sectors(text) if text else {}, "date": date,
                         "source": "NSE Nifty 500 constituents" if text else None}
        self._sector_date = today
        return self._sectors

    # board ---------------------------------------------------------------
    def board(self) -> dict:
        with self._lock:
            if self._board and time.monotonic() - self._board_t < QUOTE_MIN_S:
                return self._board
            k = self.kite.client()
            m = self.inst.master()
            if k is None:
                eq_keys = {sym: None for sym in m.fno_stocks}
                got = self._board_eod(m, eq_keys, None)
                if got:
                    self._board, self._board_t = got, time.monotonic() + 55      # re-read once a minute
                    return got
                return {"rows": {}, "source": None, "as_of": None,
                        "note": f"No market data: {self.kite.error}. Kite quotes need today's token."}
            eq_keys, fut_keys = {}, {}
            for sym in m.fno_stocks:
                eq_keys[sym] = f"NSE:{sym}"
                futs = m.derivs[sym]["fut"]
                if futs:
                    fut_keys[sym] = (f"NFO:{futs[0].symbol}", futs[0].token)
            try:
                q = self._quote(k, list(eq_keys.values()) + [x[0] for x in fut_keys.values()])
            except Exception as e:
                log.warning("board quote failed: %s", e)
                if self._board:
                    return {**self._board, "note": f"Kite quote failed ({e}) — last good snapshot"}
                return {"rows": {}, "source": None, "as_of": None, "note": f"Kite quote failed: {e}"}
            self._ensure_oi(m)
            rows = {}
            for sym, key in eq_keys.items():
                eq_q = q.get(key)
                fk = fut_keys.get(sym)
                fut_q = q.get(fk[0]) if fk else None
                prev = None
                if fk and fk[1] in self._oi:
                    sess = _session_date(fut_q) or _session_date(eq_q)
                    prev = prev_session_oi(self._oi[fk[1]], sess) if sess else None
                rows[sym] = board_row(eq_q, fut_q, prev)
            pending = sum(1 for x in fut_keys.values() if x[1] not in self._oi)
            self._board = {"rows": rows, "source": "kite-quote",
                           "as_of": ist_now().isoformat(timespec="seconds"),
                           "note": f"OI change loading for {pending} stocks" if pending else ""}
            self._board_t = time.monotonic()
            return self._board

    # end-of-day fallback (Kite not logged in) -----------------------------
    def _chain_eod(self, out, root, expiry, strikes, u, fut) -> dict:
        why = f"Kite not logged in ({self.kite.error})"
        exch = (fut or {}).get("exchange") or next((s[x]["exchange"] for s in strikes for x in ("CE", "PE") if s.get(x)), "")
        if exch != "NFO":
            out["note"] = f"No prices: {why}, and NSE's end-of-day file has no {exch or 'BSE'} contracts."
            return out
        try:
            e = self.eod.fo_quotes(root)
        except Exception as ex:
            log.warning("eod chain %s: %s", root, ex)
            e = None
        if not e or not e["quotes"]:
            out["note"] = f"No prices: {why}, and NSE's end-of-day file could not be read."
            return out
        q = e["quotes"]
        for s_ in strikes:
            for side in ("CE", "PE"):
                c = s_.get(side)
                r = c and quote_row(q.get((c["expiry"], float(s_["strike"]), side)))
                if r:
                    out["quotes"][c["token"]] = r
        if fut:
            r = quote_row(q.get((fut["expiry"], None, "FUT")))
            if r:
                out["quotes"][fut["token"]] = r
                out["fut_ltp"] = r["ltp"]
        out["spot"] = e["spot"]
        if u and e["spot"]:
            out["quotes"][u.token] = {"ltp": e["spot"]}
        out["source"] = "nse-eod"
        out["as_of"] = e["date"].isoformat()
        out["note"] = f"{EOD.label(e['date'])} — {why}. Prices are the day's closing prices, not live."
        return out

    def _board_eod(self, m, eq_keys, fut_keys) -> dict | None:
        try:
            eq = self.eod.equity_quotes()
            fq = self.eod.future_quotes()
        except Exception as ex:
            log.warning("eod board: %s", ex)
            return None
        if not eq and not fq:
            return None
        rows = {}
        for sym in eq_keys:
            futs = m.derivs[sym]["fut"]
            f = fq[1].get((sym, futs[0].expiry)) if fq and futs else None
            rows[sym] = board_row(eq[1].get(sym) if eq else None, f, f.get("prev_oi") if f else None)
        d = (eq or fq)[0]
        return {"rows": rows, "source": "nse-eod", "as_of": d.isoformat(),
                "note": f"{EOD.label(d)} — Kite not logged in ({self.kite.error}). Closing prices, not live."}

    def _quote(self, k, keys: list[str]) -> dict:
        """Kite quote in 500-key pages, each call at least KITE_QUOTE_GAP_S after the last (caller holds _lock)."""
        out = {}
        for i in range(0, len(keys), 500):
            wait = KITE_QUOTE_GAP_S - (time.monotonic() - self._quote_t)
            if wait > 0:
                time.sleep(wait)
            try:
                out.update(k.quote(keys[i:i + 500]) or {})
            finally:
                self._quote_t = time.monotonic()
        return out

    def _ensure_oi(self, m):
        """Start (once a day) the background fill of each nearest future's recent daily OI."""
        day = ist_now().date().isoformat()
        if self._oi_day != day:
            self._oi_day = day
            f = MASTER / f"fno_prev_oi_{day}.json"
            self._oi = {int(k): v for k, v in json.loads(f.read_text(encoding="utf-8")).items()} if f.exists() else {}
        if self._oi_thread and self._oi_thread.is_alive():
            return
        todo = [d["fut"][0] for s in m.fno_stocks if (d := m.derivs[s])["fut"] and d["fut"][0].token not in self._oi]
        if not todo:
            return

        def run():
            end = ist_now().date()
            start = end - dt.timedelta(days=12)
            f = MASTER / f"fno_prev_oi_{day}.json"
            for n, fut in enumerate(todo, 1):
                try:
                    df = self.kite.fetch(fut.token, "day", start, end)
                    self._oi[fut.token] = [[dt.datetime.fromtimestamp(int(t), dt.timezone.utc).date().isoformat(), int(oi)]
                                           for t, oi in zip(df["t"], df["oi"])] if "oi" in df else []
                except Exception as e:
                    log.warning("prev OI %s: %s", fut.symbol, e)
                    self._oi[fut.token] = []
                if n % 25 == 0 or n == len(todo):
                    f.write_text(json.dumps(self._oi), encoding="utf-8")
            for p in sorted(MASTER.glob("fno_prev_oi_*.json"))[:-2]:
                p.unlink(missing_ok=True)

        self._oi_thread = threading.Thread(target=run, name="fno-prev-oi", daemon=True)
        self._oi_thread.start()

    # option chain quotes ---------------------------------------------------
    def chain_quotes(self, root: str, expiry: str) -> dict:
        strikes = self.inst.chain(root, expiry)
        d = self.inst.derivatives(root)
        m = self.inst.master()
        u = None
        for i in m.by_root.get(root.upper(), []):
            if i.kind in ("EQ", "INDEX"):
                u = i
                break
        if u is None:
            u = next((i for i in m.indices if i.root == root.upper()), None)
        fut = next((f for f in d["futures"] if f["expiry"] >= expiry), d["futures"][-1] if d["futures"] else None)
        out = {"root": root.upper(), "expiry": expiry, "lot": d["lot"], "strikes": strikes,
               "underlying": u.public() if u else None, "future": fut, "quotes": {}, "spot": None,
               "fut_ltp": None, "source": None, "note": ""}
        k = self.kite.client()
        if k is None:
            return self._chain_eod(out, root, expiry, strikes, u, fut)
        keys = {}
        for s in strikes:
            for side in ("CE", "PE"):
                c = s.get(side)
                if c:
                    keys[f"{c['exchange']}:{c['symbol']}"] = c["token"]
        if u:
            keys[f"{u.exchange}:{u.symbol}"] = u.token
        if fut:
            keys[f"{fut['exchange']}:{fut['symbol']}"] = fut["token"]
        ck = (root.upper(), expiry)
        try:
            with self._lock:
                hit = self._chain_cache.get(ck)
                if hit and time.monotonic() - hit[0] < QUOTE_MIN_S:
                    q = hit[1]                        # several tabs on one chain share one Kite call
                else:
                    q = self._quote(k, list(keys))
                    self._chain_cache = {c: v for c, v in self._chain_cache.items()
                                         if time.monotonic() - v[0] < 60}
                    self._chain_cache[ck] = (time.monotonic(), q)
        except Exception as e:
            out["note"] = f"Kite quote failed: {e}"
            return out
        for key, tok in keys.items():
            r = quote_row(q.get(key))
            if r:
                out["quotes"][tok] = r
        if u and u.token in out["quotes"]:
            out["spot"] = out["quotes"][u.token]["ltp"]
        if fut and fut["token"] in out["quotes"]:
            out["fut_ltp"] = out["quotes"][fut["token"]]["ltp"]
        out["source"] = "kite-quote"
        out["as_of"] = ist_now().isoformat(timespec="seconds")
        return out


def _session_date(q: dict | None) -> str | None:
    if not q:
        return None
    v = q.get("last_trade_time") or q.get("timestamp")
    return v.date().isoformat() if isinstance(v, dt.datetime) else None
