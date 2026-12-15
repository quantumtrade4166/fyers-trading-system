"""
live_tick_engine.py  —  V2 (tick-built) combined-premium engine
================================================================

STANDALONE process with its OWN Fyers WebSocket. Builds the combined-premium
5-min candles from the live TICK stream of the day's two option legs (per index),
giving tick-exact high/low — unlike V1 which reconstructs from 1-minute history.

Writes a parallel archive `{date}_{index}_V2.json` (same schema as V1 + version),
so the web app can show V1 vs V2 side by side and we can verify which matches
iCharts. PAPER ONLY — this module never places orders.

SAFETY: deliberately separate from deployment/live_feed.py (the StatArb feed) so
it can't disturb that working production socket. Run as its own process during
market hours, after 9:20 (needs the day's strike selection):

    python live_trading_options/strangle_strategy/live_tick_engine.py

NOTE: cannot be tested outside market hours (no ticks). First live run is the test.
"""

import sys
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

import json
import os
import time
import threading
import datetime as dt
from pathlib import Path

import pandas as pd
from fyers_apiv3.FyersWebsocket import data_ws

ROOT = Path(__file__).resolve().parent
sys.path.append(str(ROOT))

from core.fyers_client import load_raw_token, CLIENT_ID, token_status
from core.signal_engine import simulate_day, pair_trades, mtm_series
from live_capture import select_and_cache, INDICES
from core import symbol_master
from data.chart_archive import ARCHIVE_DIR

_PARAMS = json.loads((ROOT / "config" / "parameters.json").read_text())
_LOT_SIZES = _PARAMS["lot_sizes"]

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
MKT_START = dt.time(9, 15)
MKT_END   = dt.time(15, 30)
BUCKET_MIN = 5


def _floor_5min(t: dt.datetime) -> dt.datetime:
    return t.replace(minute=(t.minute // BUCKET_MIN) * BUCKET_MIN, second=0, microsecond=0)


class IndexBook:
    """Per-index live combined-candle builder from CE+PE ticks."""

    def __init__(self, index: str, ce_sym: str, pe_sym: str, otm_level, meta: dict):
        self.index, self.ce_sym, self.pe_sym = index, ce_sym, pe_sym
        self.otm_level, self.meta = otm_level, meta
        self.ltp = {ce_sym: None, pe_sym: None}
        self.cumvol = {ce_sym: 0.0, pe_sym: 0.0}
        self.cur_bucket = None        # datetime of current 5-min bucket
        self.o = self.h = self.l = self.c = None
        self.bucket_start_cumvol = 0.0
        self.candles: list[dict] = []  # finalized candles
        self.lock = threading.Lock()
        self.controller = None         # Zerodha live/paper-live controller (attached only if enabled)
        self.controller_kotak = None   # INDEPENDENT Kotak Bhaiya mirror controller
        self.controller_kotak_rohit = None  # INDEPENDENT Kotak Rohit mirror controller (3rd broker)
        self.controller_kotak_d = None  # INDEPENDENT Kotak D mirror controller (4th broker)
        # resume support: if the engine restarts mid-day, the bucket that was still
        # forming before the restart is restored here and CONTINUED from live ticks
        # (its true bucket-open / high / low are preserved, never reset to V1).
        self._resume_bucket = None    # dt of the forming bucket to resume, or None
        self._resume_ohlc = None      # (o, h, l, c) of that bucket at restart
        self._resume_vol = 0.0        # volume already accumulated in that bucket

    def seed_closed(self, candles: list[dict]):
        """Restore already-finalized candles from a prior archive so VWAP
        accumulates from 9:15 and past candles survive a restart forever."""
        self.candles = [{"time": c["time"], "open": c["open"], "high": c["high"],
                         "low": c["low"], "close": c["close"], "volume": c["volume"]}
                        for c in candles]

    def seed_forming(self, candle: dict, bucket: dt.datetime):
        """Restore the bucket that was still forming at restart, to be CONTINUED by
        live ticks (its open/high/low from before the restart are kept)."""
        self._resume_bucket = bucket
        self._resume_ohlc = (candle["open"], candle["high"], candle["low"], candle["close"])
        self._resume_vol = float(candle.get("volume", 0) or 0)

    def _combined(self):
        a, b = self.ltp[self.ce_sym], self.ltp[self.pe_sym]
        return None if (a is None or b is None) else a + b

    def on_tick(self, sym: str, ltp: float, cumvol: float):
        if sym not in self.ltp:
            return
        with self.lock:
            self.ltp[sym] = ltp
            if cumvol is not None:
                self.cumvol[sym] = cumvol
            comb = self._combined()
            if comb is None:
                return
            now = dt.datetime.now(IST).replace(tzinfo=None)
            if not (MKT_START <= now.time() <= MKT_END):
                return
            bucket = _floor_5min(now)
            if self.cur_bucket is None:
                if self._resume_bucket is not None and bucket == self._resume_bucket:
                    self._resume_bucket_open(bucket, comb)   # continue the pre-restart candle
                else:
                    if self._resume_bucket is not None:      # it fully elapsed during downtime
                        self._finalize_resume()
                    self._open_bucket(bucket, comb)
            elif bucket != self.cur_bucket:
                self._finalize_bucket()
                self._open_bucket(bucket, comb)
            else:
                self.h = max(self.h, comb)
                self.l = min(self.l, comb)
                self.c = comb
            # live tap — feed ALL controllers, each in its OWN try/except so an error in
            # one broker can NEVER reach the others or the capture loop.
            _hm = now.strftime("%H:%M")
            for _ctrl, _bk in ((self.controller, "live"),
                               (self.controller_kotak, "kotak"),
                               (self.controller_kotak_rohit, "kotak_rohit"),
                               (self.controller_kotak_d, "kotak_d")):
                if _ctrl is not None:
                    try:
                        _ctrl.on_tick(comb, self.ltp[self.ce_sym], self.ltp[self.pe_sym], _hm)
                    except Exception as e:
                        print(f"  [{_bk}] {self.index} on_tick error: {e}")

    def _open_bucket(self, bucket, comb):
        self.cur_bucket = bucket
        self.o = self.h = self.l = self.c = comb
        self.bucket_start_cumvol = self.cumvol[self.ce_sym] + self.cumvol[self.pe_sym]

    def _resume_bucket_open(self, bucket, comb):
        """Re-open a bucket that was forming before a restart: keep its prior open/
        high/low, extend high/low/close with the tick, and set the volume baseline
        so this bucket's volume = prior partial + volume since restart."""
        o, h, l, _ = self._resume_ohlc
        self.cur_bucket = bucket
        self.o, self.h, self.l, self.c = o, max(h, comb), min(l, comb), comb
        total_now = self.cumvol[self.ce_sym] + self.cumvol[self.pe_sym]
        self.bucket_start_cumvol = total_now - self._resume_vol
        self._resume_bucket = self._resume_ohlc = None
        self._resume_vol = 0.0

    def _finalize_resume(self):
        """The pre-restart forming bucket fully elapsed before the first tick —
        persist it as-is (partial) rather than dropping it and leaving a gap."""
        o, h, l, c = self._resume_ohlc
        self.candles.append({"time": self._resume_bucket.strftime("%H:%M"),
                             "open": round(o, 2), "high": round(h, 2),
                             "low": round(l, 2), "close": round(c, 2),
                             "volume": int(self._resume_vol)})
        self._resume_bucket = self._resume_ohlc = None
        self._resume_vol = 0.0

    def _finalize_bucket(self):
        vol = max(0.0, (self.cumvol[self.ce_sym] + self.cumvol[self.pe_sym]) - self.bucket_start_cumvol)
        candle = {"time": self.cur_bucket.strftime("%H:%M"),
                  "open": round(self.o, 2), "high": round(self.h, 2),
                  "low": round(self.l, 2), "close": round(self.c, 2), "volume": int(vol)}
        self.candles.append(candle)
        # live tap — feed ALL controllers, each isolated; never break capture
        for _ctrl, _bk in ((self.controller, "live"),
                           (self.controller_kotak, "kotak"),
                           (self.controller_kotak_rohit, "kotak_rohit")):
            if _ctrl is not None:
                try:
                    _ctrl.on_candle(candle)
                except Exception as e:
                    print(f"  [{_bk}] {self.index} on_candle error: {e}")

    def snapshot_candles(self) -> list[dict]:
        """Finalized candles + the still-forming bucket (so the chart is near-live)."""
        with self.lock:
            out = list(self.candles)
            if self.cur_bucket is not None:
                vol = max(0.0, (self.cumvol[self.ce_sym] + self.cumvol[self.pe_sym]) - self.bucket_start_cumvol)
                out.append({"time": self.cur_bucket.strftime("%H:%M"),
                            "open": round(self.o, 2), "high": round(self.h, 2),
                            "low": round(self.l, 2), "close": round(self.c, 2),
                            "volume": int(vol)})
            elif self._resume_bucket is not None:      # restarted, awaiting first tick
                o, h, l, c = self._resume_ohlc
                out.append({"time": self._resume_bucket.strftime("%H:%M"),
                            "open": round(o, 2), "high": round(h, 2),
                            "low": round(l, 2), "close": round(c, 2),
                            "volume": int(self._resume_vol)})
            return out

    def write_archive(self, date_str: str):
        candles = self.snapshot_candles()
        if not candles:
            return
        df = pd.DataFrame(candles)
        df["datetime"] = pd.to_datetime(date_str + " " + df["time"])
        df["typ"] = (df.high + df.low + df.close) / 3
        df["pv"] = df.typ * df.volume
        cv = df.volume.cumsum().replace(0, pd.NA)
        df["vwap"] = (df.pv.cumsum() / cv).ffill().fillna(df.close).round(2)
        df["is_red"] = df.close < df.open
        df["below_vwap"] = df.close < df.vwap
        df["above_vwap"] = df.close > df.vwap

        events = simulate_day(df, dte=self.meta.get("dte"))
        lot = symbol_master.lot_size(self.index) if False else self.meta.get("lot_size", 1)
        pnl = pair_trades(events, lot_size=lot, lots=1)
        pnl["mtm"] = mtm_series(df, events, lot_size=lot, lots=1)

        rec = {
            "date": date_str, "index": self.index, "version": "V2",
            "ce_symbol": self.ce_sym, "pe_symbol": self.pe_sym, "otm_level": self.otm_level,
            "captured_at": dt.datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S"),
            "n_candles": len(candles),
            "candles": [{**c, "vwap": float(df.loc[i, "vwap"])} for i, c in enumerate(candles)],
            "events": events, "pnl": pnl, "selection": self.meta,
        }
        # Direct in-place write with retry. IMPORTANT: do NOT use a temp+os.replace
        # here. On Windows os.replace() (rename-over) fails with Errno 13 whenever the
        # dashboard has this file open for reading (the browser polls the strangle
        # chart every ~2s) — a read-open does not grant FILE_SHARE_DELETE, so the
        # rename is denied. That froze today's V2 file, which made _ensure_v2_running
        # see freshest>480s and Stop-Process the engine every cycle -> permanent churn.
        # A plain write_text SUCCEEDS past a concurrent reader (read-open grants
        # FILE_SHARE_WRITE). The retry still rides out a transient Defender/backup lock.
        _path = ARCHIVE_DIR / f"{date_str}_{self.index}_V2.json"
        _blob = json.dumps(rec, indent=2)
        for _attempt in range(10):
            try:
                _path.write_text(_blob)
                break
            except (PermissionError, OSError):
                if _attempt == 9:
                    raise
                time.sleep(0.4)   # transient AV/backup lock — let it release, retry


# ── module-level engine ───────────────────────────────────────────────────
_books: dict[str, IndexBook] = {}
_sym_to_book: dict[str, IndexBook] = {}
_ws = None
_last_tick = None          # time.monotonic() of the last processed tick


def _on_message(msg):
    # Bulletproof: a single bad message/tick must NEVER escape and kill the WS
    # read loop (that's one way the feed can silently stall). Skip and continue.
    global _last_tick
    try:
        ticks = []
        if isinstance(msg, dict):
            d = msg.get("d")
            ticks = d if isinstance(d, list) else ([d] if isinstance(d, dict) else [msg])
        elif isinstance(msg, list):
            ticks = msg
        for t in ticks:
            try:
                if not isinstance(t, dict):
                    continue
                sym = t.get("symbol")
                ltp = t.get("ltp")
                if not sym or ltp is None:
                    continue
                vol = t.get("vol_traded_today", t.get("volume"))
                book = _sym_to_book.get(sym)
                if book:
                    book.on_tick(sym, float(ltp), float(vol) if vol is not None else None)
                    _last_tick = time.monotonic()
            except Exception as e:
                print(f"  [V2] tick skipped: {e}")
    except Exception as e:
        print(f"  [V2] on_message error: {e}")


def _on_open():
    syms = list(_sym_to_book.keys())
    print(f"  [V2] WS connected — subscribing {len(syms)} legs: {syms}")
    _ws.subscribe(symbols=syms, data_type="SymbolUpdate")


def _on_error(m): print(f"  [V2] WS error: {m}")
def _on_close(m): print(f"  [V2] WS closed: {m}")


def _seed_book(book: "IndexBook", idx: str, date_str: str):
    """Seed a freshly-(re)started engine so a mid-day restart NEVER loses data.

    Prefers this engine's OWN previously-written V2 candles (tick-exact) and only
    falls back to V1 (1-min) for buckets V2 never captured. The bucket that was
    still forming at the last V2 write is RESUMED from live ticks (its open/high/
    low are kept). Net effect: once V2 has written a candle, it survives forever —
    a crash / WS stall / dashboard restart no longer reverts it to V1 wicks."""
    def _load(path):
        try:
            return json.loads(path.read_text())["candles"] if path.exists() else []
        except Exception:
            return []

    now_dt = dt.datetime.now(IST).replace(tzinfo=None)
    cur_bucket_dt = _floor_5min(now_dt)
    now_bkt = cur_bucket_dt.strftime("%H:%M")

    v1 = _load(ARCHIVE_DIR / f"{date_str}_{idx}.json")
    v2 = _load(ARCHIVE_DIR / f"{date_str}_{idx}_V2.json")

    # V2's LAST stored candle is the one that was still forming at the last write;
    # everything before it is properly finalized (tick-exact).
    v2_forming = v2[-1] if v2 else None
    v2_final = v2[:-1] if v2 else []

    closed: dict[str, dict] = {}
    for c in v1:                                    # base layer: V1 (1-min history)
        if c["time"] < now_bkt:
            closed[c["time"]] = c
    for c in v2_final:                              # override with tick-exact V2
        if c["time"] < now_bkt:
            closed[c["time"]] = c

    forming = None
    if v2_forming is not None:
        if v2_forming["time"] == now_bkt:
            forming = v2_forming                    # still forming now → resume live
        elif v2_forming["time"] < now_bkt and v2_forming["time"] not in closed:
            closed[v2_forming["time"]] = v2_forming  # elapsed & V1 lacks it → keep partial

    book.seed_closed([closed[t] for t in sorted(closed)])
    if forming is not None:
        book.seed_forming(forming, cur_bucket_dt)
    print(f"  [V2] {idx}: seeded {len(book.candles)} closed candles"
          + (f" + resuming {forming['time']}" if forming else "")
          + f" (from V2={len(v2)}, V1={len(v1)})")


def _maybe_attach_controller(book, idx, date_str, pick, meta):
    """Attach the live/paper-live controller to a book — ONLY when live_orders.enabled
    and this is the configured index. Fully gated: if disabled, the tick tap in the
    book stays a no-op and the V2 capture is byte-for-byte unchanged. Best-effort
    resolves the Kite contracts so it CAN arm live later; runs paper-only otherwise."""
    lo = _PARAMS.get("live_orders", {})
    # attach for EVERY configured live index (NIFTY and/or SENSEX). Each index runs its
    # own controller + its own per-index arm switch, so they trade independently.
    indices = lo.get("indices") or ([lo.get("index")] if lo.get("index") else [])
    if not lo.get("enabled") or idx not in indices:
        return
    try:
        from live.controller import LiveController
        kite, kite_syms = None, {}
        try:                                      # resolve Kite symbols (for potential live arming)
            from live import kite_executor as kx
            kite = kx.get_kite()
            for fy, strike, typ in [(pick["ce_symbol"], pick["ce_strike"], "CE"),
                                    (pick["pe_symbol"], pick["pe_strike"], "PE")]:
                kite_syms[fy] = kx.resolve(kite, idx, pick["expiry"], strike, typ)
            print(f"  [live] {idx} Kite: {[v['tradingsymbol'] for v in kite_syms.values()]}")
        except Exception as e:
            kite, kite_syms = None, {}
            print(f"  [live] {idx} Kite resolve skipped (paper-only): {e}")
        # prefer the broker's own lot size (correct per contract: NIFTY 65, SENSEX 20…)
        kite_lot = next((v.get("lot_size") for v in kite_syms.values() if v.get("lot_size")), None)
        lot_size = kite_lot or _LOT_SIZES.get(idx, 1)
        ctrl = LiveController(
            idx, date_str, pick["ce_symbol"], pick["pe_symbol"], meta.get("dte"),
            lot_size=lot_size, lots=lo.get("lots", 1),
            max_cycles=lo.get("max_cycles", 4), mtm_stop=lo.get("mtm_stop", 1000),
            entry_cutoff=_PARAMS.get("entry_cutoff", "14:30"),
            square_off=_PARAMS.get("square_off", "15:15"),
            mode="paper", allow_live=lo.get("allow_live", False), kite=kite,
            kite_syms=kite_syms, product=_PARAMS.get("product", "MIS"),
            expiry=pick.get("expiry"), ce_strike=pick.get("ce_strike"),
            pe_strike=pick.get("pe_strike"))
        if book.candles:                          # seed VWAP + state from the morning
            ctrl.seed(list(book.candles), lambda comb: (round(comb / 2, 2), round(comb / 2, 2)))
        ctrl.reconcile_broker()                   # recover any REAL position (restart-safe)
        book.controller = ctrl
        print(f"  [live] {idx}: controller attached (mode=paper, lot_size={lot_size}, "
              f"allow_live={lo.get('allow_live')})")
        try:
            from live import audit
            audit.log(idx, "CONTROLLER_ATTACH", ce=pick["ce_symbol"], pe=pick["pe_symbol"],
                      dte=meta.get("dte"), lot=lot_size, broker_ready=bool(kite and kite_syms),
                      seeded_candles=len(book.candles))
        except Exception:
            pass
    except Exception as e:
        print(f"  [live] {idx} controller attach failed: {e}")


_kotak_client = None            # ONE Kotak session for the whole process (Bhaiya's account)
_kotak_client_rohit = None      # ONE Kotak session for Rohit's account (separate login)


def _get_kotak_client():
    """Log into Kotak Bhaiya ONCE and reuse the session for every index."""
    global _kotak_client
    if _kotak_client is None:
        from live import kotak_auth
        _kotak_client = kotak_auth.login()
    return _kotak_client


def _get_kotak_client_rohit():
    """Log into Kotak Rohit ONCE and reuse the session for every index.
    Separate client because each Kotak account allows only one active session."""
    global _kotak_client_rohit
    if _kotak_client_rohit is None:
        from live import kotak_auth
        _kotak_client_rohit = kotak_auth.login(rohit=True)
    return _kotak_client_rohit


def _maybe_attach_kotak(book, idx, date_str, pick, meta):
    """Attach the INDEPENDENT Kotak mirror controller — ONLY when kotak_orders.enabled and
    this index is configured. Fully gated: if disabled, book.controller_kotak stays None and
    the tick taps skip it, so the Zerodha path is byte-for-byte unchanged. A login/resolve
    failure runs it paper-only (a live entry would then safely fail + kill KOTAK ONLY). The
    whole thing is wrapped so ANY failure here can never affect the Zerodha controller."""
    ko = _PARAMS.get("kotak_orders", {})
    indices = ko.get("indices") or ([ko.get("index")] if ko.get("index") else [])
    if not ko.get("enabled") or idx not in indices:
        return
    try:
        from live.kotak_controller import KotakController
        kotak, kotak_syms = None, {}
        try:
            from live import kotak_executor as ke
            kotak = _get_kotak_client()           # shared session across indices
            for fy, strike, typ in [(pick["ce_symbol"], pick["ce_strike"], "CE"),
                                    (pick["pe_symbol"], pick["pe_strike"], "PE")]:
                kotak_syms[fy] = ke.resolve(kotak, idx, pick["expiry"], strike, typ)
            print(f"  [kotak] {idx}: {[v['trading_symbol'] for v in kotak_syms.values()]}")
        except Exception as e:
            kotak, kotak_syms = None, {}
            print(f"  [kotak] {idx} login/resolve skipped (paper-only): {e}")
        kot_lot = next((v.get("lot_size") for v in kotak_syms.values() if v.get("lot_size")), None)
        lot_size = kot_lot or _LOT_SIZES.get(idx, 1)
        ctrl = KotakController(
            idx, date_str, pick["ce_symbol"], pick["pe_symbol"], meta.get("dte"),
            lot_size=lot_size, lots=ko.get("lots", 1),
            max_cycles=ko.get("max_cycles", 4), mtm_stop=ko.get("mtm_stop", 1000),
            entry_cutoff=_PARAMS.get("entry_cutoff", "14:30"),
            square_off=_PARAMS.get("square_off", "15:14"),
            kotak=kotak, kotak_syms=kotak_syms)
        if book.candles:                          # seed VWAP + state from the morning
            ctrl.seed(list(book.candles), lambda comb: (round(comb / 2, 2), round(comb / 2, 2)))
        ctrl.reconcile_kotak()                     # recover any REAL Kotak position (restart-safe)
        book.controller_kotak = ctrl
        print(f"  [kotak] {idx}: mirror controller attached "
              f"(lot_size={lot_size}, broker_ready={bool(kotak and kotak_syms)})")
        try:
            from live import audit
            audit.log(idx, "KOTAK_ATTACH", ce=pick["ce_symbol"], pe=pick["pe_symbol"],
                      dte=meta.get("dte"), lot=lot_size, broker_ready=bool(kotak and kotak_syms),
                      seeded_candles=len(book.candles))
        except Exception:
            pass
    except Exception as e:
        print(f"  [kotak] {idx} mirror attach failed (Zerodha unaffected): {e}")


def _maybe_attach_kotak_rohit(book, idx, date_str, pick, meta):
    """Attach the INDEPENDENT Kotak Rohit mirror controller — ONLY when
    kotak_rohit_orders.enabled and this index is configured. Fully isolated from both
    Zerodha and Kotak Bhaiya: own control flags (KOTAK_ROHIT_{INDEX}), own snapshot
    files, own order tag prefix (vwsk2), own Kotak login session. A failure here can
    never affect the other two brokers."""
    kro = _PARAMS.get("kotak_rohit_orders", {})
    indices = kro.get("indices") or ([kro.get("index")] if kro.get("index") else [])
    if not kro.get("enabled") or idx not in indices:
        return
    try:
        from live.kotak_rohit_controller import KotakRohitController
        kotak, kotak_syms = None, {}
        try:
            from live import kotak_executor as ke
            kotak = _get_kotak_client_rohit()       # Rohit's own session (separate from Bhaiya)
            for fy, strike, typ in [(pick["ce_symbol"], pick["ce_strike"], "CE"),
                                    (pick["pe_symbol"], pick["pe_strike"], "PE")]:
                kotak_syms[fy] = ke.resolve(kotak, idx, pick["expiry"], strike, typ)
            print(f"  [kotak_rohit] {idx}: {[v['trading_symbol'] for v in kotak_syms.values()]}")
        except Exception as e:
            kotak, kotak_syms = None, {}
            print(f"  [kotak_rohit] {idx} login/resolve skipped (paper-only): {e}")
        kot_lot = next((v.get("lot_size") for v in kotak_syms.values() if v.get("lot_size")), None)
        lot_size = kot_lot or _LOT_SIZES.get(idx, 1)
        ctrl = KotakRohitController(
            idx, date_str, pick["ce_symbol"], pick["pe_symbol"], meta.get("dte"),
            lot_size=lot_size, lots=kro.get("lots", 1),
            max_cycles=kro.get("max_cycles", 4), mtm_stop=kro.get("mtm_stop", 1000),
            entry_cutoff=_PARAMS.get("entry_cutoff", "14:30"),
            square_off=_PARAMS.get("square_off", "15:14"),
            kotak=kotak, kotak_syms=kotak_syms)
        if book.candles:
            ctrl.seed(list(book.candles), lambda comb: (round(comb / 2, 2), round(comb / 2, 2)))
        ctrl.reconcile_kotak()
        book.controller_kotak_rohit = ctrl
        print(f"  [kotak_rohit] {idx}: Rohit controller attached "
              f"(lot_size={lot_size}, broker_ready={bool(kotak and kotak_syms)})")
        try:
            from live import audit
            audit.log(idx, "ROHIT_ATTACH", ce=pick["ce_symbol"], pe=pick["pe_symbol"],
                      dte=meta.get("dte"), lot=lot_size, broker_ready=bool(kotak and kotak_syms),
                      seeded_candles=len(book.candles))
        except Exception:
            pass
    except Exception as e:
        print(f"  [kotak_rohit] {idx} attach failed (others unaffected): {e}")


def _resolve_with_retry(client, idx, date_str, tries: int = 5, pause: float = 2.5):
    """select_and_cache, retrying on the Fyers -360 '5 requests/second' limit.

    NIFTY and SENSEX resolve back-to-back at ~9:20 and the burst of Fyers calls
    (index spot + option quotes) can exceed the Standard plan's 5 req/s, throwing
    -360. Before this, the loser of that race hit `continue` and was SKIPPED for the
    whole run — that is exactly why SENSEX missed days (e.g. its 11-18 1-DTE). The
    selection is internally time-gated to the 9:20 price, so retrying a few seconds
    later still picks the correct strikes. Non-rate-limit errors are NOT retried."""
    last = None
    for attempt in range(1, tries + 1):
        try:
            return select_and_cache(client, idx, date_str)
        except Exception as e:
            last = e
            m = str(e)
            if "-360" in m or "requests/second" in m or "requests per second" in m:
                print(f"  [V2] {idx} strike resolve hit Fyers rate-limit "
                      f"(try {attempt}/{tries}); retrying in {pause}s")
                time.sleep(pause)
                continue
            print(f"  [V2] {idx} strike resolve failed: {e}")
            return None
    print(f"  [V2] {idx} strike resolve gave up after {tries} tries (rate-limit): {last}")
    return None


def build_books(date_str: str):
    """Resolve the day's strikes (cached) and create a book per index."""
    from core.fyers_client import get_client
    client = get_client()
    for n, idx in enumerate(INDICES):
        if n:
            time.sleep(1.5)        # space index resolutions apart (Fyers Standard = 5 req/s)
        pick = _resolve_with_retry(client, idx, date_str)
        if pick is None:
            continue
        meta = {k: pick.get(k) for k in ("spot", "atm", "otm_level", "ce_strike",
                "pe_strike", "combined_premium", "threshold", "dte")}
        meta["lot_size"] = _LOT_SIZES.get(idx, 1)
        book = IndexBook(idx, pick["ce_symbol"], pick["pe_symbol"], pick["otm_level"], meta)
        _seed_book(book, idx, date_str)
        _maybe_attach_controller(book, idx, date_str, pick, meta)
        _maybe_attach_kotak(book, idx, date_str, pick, meta)
        _maybe_attach_kotak_rohit(book, idx, date_str, pick, meta)
        _books[idx] = book
        _sym_to_book[pick["ce_symbol"]] = book
        _sym_to_book[pick["pe_symbol"]] = book
        print(f"  [V2] {idx}: {pick['ce_symbol']} + {pick['pe_symbol']}")


def _backfill_early_history(date_str: str):
    """Backfill the 9:15+ combined candles from Fyers 1-min HISTORY into each book.

    WHY: the engine starts ~9:20, but at that moment the 1-min option history for the
    9:15-9:20 bar isn't queryable yet (Fyers lags a few minutes at the open), so
    `_seed_book` finds no V1/V2 archive and seeds ZERO candles — the live VWAP then
    starts from the first live bar (~9:20) instead of 9:15, diverging from V1/V2/backtest
    (that's why an entry can fire off a slightly different VWAP; observed 2026-08-17).

    This retries every ~25s for ~25 min; once the history is available it splices the
    missing EARLY candles into the book (so the chart + V2 archive start from 9:15) and
    RE-SEEDS the controller's VWAP — but ONLY while the controller is still flat with no
    cycles (the clean pre-trade window), so it can never disturb a live position."""
    from core.fyers_client import get_client
    done: set[str] = set()
    deadline = time.monotonic() + 25 * 60
    split_fn = lambda comb: (round(comb / 2, 2), round(comb / 2, 2))
    first = True
    while time.monotonic() < deadline:
        if not first:
            time.sleep(25)
        first = False
        now = dt.datetime.now(IST).replace(tzinfo=None)
        if now.time() > dt.time(15, 30):
            return
        try:
            client = get_client()
        except Exception:
            continue
        cur_bkt = _floor_5min(now).strftime("%H:%M")
        for idx, book in list(_books.items()):
            if idx in done:
                continue
            try:                                          # one book's failure never kills the loop
                from core.premium_builder import combined_for_strikes
                try:
                    dfc = combined_for_strikes(client, book.ce_sym, book.pe_sym, date_str, date_str)
                except Exception:
                    continue                              # history not ready yet — retry next loop
                hist = [{"time": r["datetime"].strftime("%H:%M"),
                         "open": round(float(r["open"]), 2), "high": round(float(r["high"]), 2),
                         "low": round(float(r["low"]), 2), "close": round(float(r["close"]), 2),
                         "volume": int(r["volume"])}
                        for _, r in dfc.iterrows() if r["datetime"].strftime("%H:%M") < cur_bkt]
                if not hist:
                    continue
                with book.lock:                           # all controller access is under this lock
                    have = {c["time"] for c in book.candles}
                    earliest = min(have) if have else "99:99"
                    # only the EARLY closed candles the live book never captured (before it started)
                    missing = [c for c in hist if c["time"] < earliest and c["time"] not in have]
                    if missing:
                        book.candles = sorted(missing + book.candles, key=lambda c: c["time"])
                        ctrl = book.controller
                        reseeded = False
                        if ctrl is not None and not ctrl.cycles and not ctrl.trigger.in_pos:
                            ctrl.seed(list(book.candles), split_fn)   # VWAP now cumulative from 9:15
                            ctrl.reconcile_broker()
                            reseeded = True
                        kc = book.controller_kotak                    # same backfill for the Kotak twin
                        if kc is not None and not kc.cycles and not kc.trigger.in_pos:
                            kc.seed(list(book.candles), split_fn)
                            kc.reconcile_kotak()
                        kr = book.controller_kotak_rohit             # backfill for Rohit too
                        if kr is not None and not kr.cycles and not kr.trigger.in_pos:
                            kr.seed(list(book.candles), split_fn)
                            kr.reconcile_kotak()
                        try:
                            from live import audit
                            audit.log(idx, "HISTORY_BACKFILL", added=len(missing),
                                      first=missing[0]["time"], reseeded=reseeded,
                                      book_candles=len(book.candles))
                        except Exception:
                            pass
                        print(f"  [V2] {idx}: backfilled {len(missing)} early candle(s) "
                              f"from history (reseeded={reseeded})")
                    if "09:15" in {c["time"] for c in book.candles}:
                        done.add(idx)
            except Exception as e:
                print(f"  [V2] {idx} backfill iteration error: {e}")
        if _books and len(done) >= len(_books):
            print("  [V2] history backfill complete for all books")
            return


def _push_sheets_eod(date_str: str):
    """Best-effort EOD push of the day's V2 P&L to Google Sheets (if enabled in
    parameters.json). Never raises — a Sheets/network failure must not affect the
    engine or its archive write."""
    if not _PARAMS.get("google_sheets", {}).get("enabled"):
        return
    idxs = list(_books.keys())
    try:
        from reporting.sheets_logger import log_paper_day
        log_paper_day(date_str, idxs)
    except Exception as e:
        print(f"  [V2] sheets push failed: {e}")
    # Also log the REAL live-tab result (LIVE.json) into the 'Vwap Live Zerodha' tab.
    # Separate try so a failure in one push never blocks the other.
    try:
        from reporting.sheets_logger import log_live_day
        log_live_day(date_str, idxs)
    except Exception as e:
        print(f"  [V2] live sheets push failed: {e}")


def _writer_loop(date_str: str, every: int = 15):
    import os, subprocess
    STALL_SECS = 90
    while True:
        time.sleep(every)
        now = dt.datetime.now(IST)
        if now.time() > dt.time(15, 35):
            for b in _books.values():
                b.write_archive(date_str)
            _push_sheets_eod(date_str)
            # HARD EXIT: the Fyers WS keeps the main thread's _ws.connect() blocked
            # forever, so a plain `return` here leaves the process alive overnight as
            # a zombie — and the next day's _ensure_v2_running sees it "running" and
            # never starts a fresh engine (that skipped days 07-13/15/16/21/22/24).
            # os._exit terminates the whole process so tomorrow starts clean.
            print("  [V2] market closed — final archive written, process exiting.")
            os._exit(0)
        # Self-heal a SILENT WS stall: if ticks were flowing but stopped for
        # STALL_SECS during market hours, don't sit as a zombie — launch a fresh
        # engine (re-seeds + reconnects) and exit. (Root defence; the dashboard
        # watchdog is the backup.)
        if (_last_tick is not None
                and (time.monotonic() - _last_tick) > STALL_SECS
                and dt.time(9, 20) < now.time() < dt.time(15, 30)):
            print(f"  [V2] tick stall >{STALL_SECS}s — restarting engine")
            try:
                subprocess.run(["schtasks", "/Run", "/TN", "StrangleV2Engine"], capture_output=True)
            finally:
                os._exit(1)
        for b in _books.values():
            try:
                b.write_archive(date_str)
            except Exception as e:
                print(f"  [V2] write error {b.index}: {e}")


def main():
    global _ws
    # Single-instance guard: the broken venv double-launches this script under the
    # system python. Only ONE engine may run (two would race on the same archive
    # and double-subscribe the Fyers socket). The duplicate stands down here.
    from core.singleton import acquire, PORT_V2_ENGINE
    if not acquire(PORT_V2_ENGINE):
        print("  [V2] another engine already holds the lock — this duplicate exits.")
        return
    st = token_status()
    print(f"  [V2] token date={st['date']} valid={st['valid']}")
    try:
        import os as _os
        from live import audit
        audit.log("SYSTEM", "ENGINE_START", pid=_os.getpid(),
                  fyers_token=st.get("date"), fyers_valid=st.get("valid"))
    except Exception:
        pass
    if not st["valid"]:
        print("  [V2] token invalid — aborting."); return
    date_str = dt.date.today().isoformat()
    build_books(date_str)
    if not _sym_to_book:
        print("  [V2] no books (run after 9:20 on a trading day) — aborting."); return

    _ws = data_ws.FyersDataSocket(
        access_token=f"{CLIENT_ID}:{load_raw_token()}",
        log_path="", litemode=False, write_to_file=False, reconnect=True,
        on_connect=_on_open, on_close=_on_close, on_error=_on_error, on_message=_on_message,
    )
    threading.Thread(target=_writer_loop, args=(date_str,), daemon=True, name="V2writer").start()
    # backfill the 9:15+ history (lags at the open) so live VWAP starts from 9:15 like V1/V2
    threading.Thread(target=_backfill_early_history, args=(date_str,), daemon=True,
                     name="V2backfill").start()
    _ws.connect()


if __name__ == "__main__":
    main()
