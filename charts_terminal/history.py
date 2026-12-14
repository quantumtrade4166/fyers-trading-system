"""
charts_terminal/history.py — historical candles: Kite first, local archive as an offline fallback.

* Kite history is fetched in windows no bigger than Kite allows per call (config.KITE_MAX_DAYS),
  paced at ≤ 3 calls/s, and cached per (token, interval) in data/cache/. Days before today are
  final and never re-fetched; today is re-fetched (cached in memory for a few seconds).
* When there is no valid Kite session (the token is only written on the VPS each morning), NSE
  stocks and the NIFTY 50 index can still be charted from the local parquet archive. Every answer
  says which source it came from — the UI shows it — so archive data is never mistaken for live.
* Nothing is ever invented: a gap in the data is a gap on the chart.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import threading
import time
from pathlib import Path

import numpy as np
import pandas as pd

from . import aggregate as A
from . import integrity as I
from . import eod as EOD
from .config import CACHE, KITE_MAX_DAYS, KITE_PACE_S, REPO, ist_now, load_env

log = logging.getLogger("charts.history")
COLS = ["t", "o", "h", "l", "c", "v", "oi"]


class NoData(Exception):
    """Raised with a human-readable reason when a chart cannot be served."""


# ── Kite ──────────────────────────────────────────────────────────────────────

class KiteSource:
    name = "kite"

    def __init__(self):
        self._kite = None
        self._token_date = None
        self._lock = threading.Lock()
        self._last_call = 0.0
        self.pace = KITE_PACE_S          # seconds between history calls (the night prefetch lowers it)
        self.error = ""

    @staticmethod
    def token_valid(token_date: str, now: dt.datetime | None = None) -> bool:
        """A Kite login is good until 06:00 IST the next morning (so after midnight too)."""
        try:
            d = dt.date.fromisoformat(token_date)
        except (TypeError, ValueError):
            return False
        now = now or ist_now()
        until = dt.datetime.combine(d + dt.timedelta(days=1), dt.time(6, 0), tzinfo=now.tzinfo)
        return d <= now.date() and now < until

    def client(self):
        """A KiteConnect on a token that is still valid, or None (with self.error saying why)."""
        today = ist_now().date().isoformat()
        if self._kite is not None and self.token_valid(self._token_date):
            return self._kite
        self._kite = None
        load_env()
        key = os.getenv("KITE_API_KEY", "")
        f = REPO / "deployment" / "zerodha_token.json"
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except Exception as e:
            self.error = f"no Kite token file ({e.__class__.__name__})"
            return None
        if not key:
            self.error = "KITE_API_KEY not set"
            return None
        if not self.token_valid(d.get("date")):
            self.error = f"Kite token is from {d.get('date')} (today {today})"
            return None
        from kiteconnect import KiteConnect
        k = KiteConnect(api_key=key)
        k.set_access_token(d.get("access_token", ""))
        self._kite, self._token_date, self.error = k, d.get("date"), ""
        return k

    def available(self) -> bool:
        return self.client() is not None

    def fetch(self, token: int, interval: str, start: dt.date, end: dt.date,
              continuous: bool = False) -> pd.DataFrame:
        """Bars for [start, end] (dates, inclusive) in one or more paced calls."""
        k = self.client()
        if k is None:
            raise NoData(self.error)
        span = KITE_MAX_DAYS[interval]
        frames, a = [], start
        while a <= end:
            b = min(end, a + dt.timedelta(days=span - 1))
            with self._lock:
                wait = self.pace - (time.monotonic() - self._last_call)
                if wait > 0:
                    time.sleep(wait)
                try:
                    rows = k.historical_data(token, dt.datetime.combine(a, dt.time(0, 0)),
                                             dt.datetime.combine(b, dt.time(23, 59, 59)),
                                             interval, continuous=continuous, oi=True)
                finally:
                    self._last_call = time.monotonic()
            if rows:
                frames.append(_kite_rows(rows))
            a = b + dt.timedelta(days=1)
        if not frames:
            return pd.DataFrame(columns=COLS)
        return pd.concat(frames, ignore_index=True).drop_duplicates("t", keep="last").sort_values("t")


def _kite_rows(rows: list[dict]) -> pd.DataFrame:
    df = pd.DataFrame(rows)
    t = df["date"].map(A.to_chart_time).astype("int64")
    return pd.DataFrame({"t": t, "o": df["open"].astype(float), "h": df["high"].astype(float),
                         "l": df["low"].astype(float), "c": df["close"].astype(float),
                         "v": df["volume"].astype("int64"),
                         "oi": df["oi"].astype("int64") if "oi" in df else 0})


# ── local archive (offline fallback) ──────────────────────────────────────────

class LocalSource:
    """NSE stocks: data/NSE_<SYM>_EQ/<year>/ohlcv_5min.parquet (5-min, 2024→);
    NIFTY 50: data/BREEZE_OPTIONS/NIFTY/index_1min.parquet (1-min, 2020→, no volume);
    every NSE stock / ETF, daily: Bhavcopy/_ohlcv/<SYM>.parquet (2005→, split/bonus adjusted by
    backtesting/engine/bhav_fix), topped up with days from the 5-min archive where that is newer."""
    name = "local-archive"
    NIFTY_TOKEN = 256265

    def __init__(self, root: Path = REPO / "data"):
        self.root = root
        self._mem: dict = {}
        self.rep: dict = {}               # key -> data-check counts (integrity.clean)

    def base_minutes(self, token: int, symbol: str, kind: str) -> int | None:
        if token == self.NIFTY_TOKEN:
            return 1 if (self.root / "BREEZE_OPTIONS/NIFTY/index_1min.parquet").exists() else None
        if kind == "EQ" and self._eq_dir(symbol).exists():
            return 5
        return None

    def has_daily(self, symbol: str, kind: str) -> bool:
        return kind == "EQ" and (REPO / "Bhavcopy" / "_ohlcv" / f"{symbol}.parquet").exists()

    def daily(self, token: int, symbol: str, kind: str) -> pd.DataFrame:
        key = ("D", token)
        if key in self._mem:
            return self._mem[key]
        try:
            from backtesting.engine.bhav_fix import load as bhav_load
            raw = bhav_load(symbol)
        except Exception:                                  # repair layer unavailable: raw bhav
            raw = pd.read_parquet(REPO / "Bhavcopy" / "_ohlcv" / f"{symbol}.parquet")
        raw = raw.dropna(subset=["open", "high", "low", "close"])
        ts = pd.to_datetime(raw.index).normalize().astype("datetime64[s]").astype("int64")
        df = pd.DataFrame({"t": ts.to_numpy(), "o": raw["open"].to_numpy(float), "h": raw["high"].to_numpy(float),
                           "l": raw["low"].to_numpy(float), "c": raw["close"].to_numpy(float),
                           "v": raw["volume"].fillna(0).to_numpy("int64"), "oi": 0})
        if self.base_minutes(token, symbol, kind):          # newer days from the 5-min archive
            five = self.load(token, symbol, kind)
            five = five[five["t"] >= (int(df["t"].iloc[-1]) + 86400 if len(df) else 0)]
            if len(five):
                df = pd.concat([df, A.aggregate(five, A.parse_tf("D"))], ignore_index=True)
        df, self.rep[key] = I.clean(df, "NSE", intraday=False)
        self._mem[key] = df
        return df

    def _eq_dir(self, symbol: str) -> Path:
        return self.root / f"NSE_{symbol.replace('-', '_').replace('&', '_')}_EQ"

    def load(self, token: int, symbol: str, kind: str) -> pd.DataFrame:
        key = token
        if key in self._mem:
            return self._mem[key]
        if token == self.NIFTY_TOKEN:
            raw = pd.read_parquet(self.root / "BREEZE_OPTIONS/NIFTY/index_1min.parquet")
            raw["volume"] = 0
            # NSE closing auction (from 2026-08-03): Breeze's index minutes ≥ 15:15 are frozen auction
            # values, not trades. Drop them, as TradingView does (see vault "NIFTY Index Closing Auction").
            d = pd.to_datetime(raw["datetime"])
            raw = raw[~((d >= "2026-08-03") & (d.dt.strftime("%H:%M") >= "15:15"))]
        else:
            files = sorted(self._eq_dir(symbol).glob("*/ohlcv_5min.parquet"))
            if not files:
                raise NoData(f"no local archive for {symbol}")
            raw = pd.concat([pd.read_parquet(f) for f in files], ignore_index=True)
        ts = pd.to_datetime(raw["datetime"]).astype("datetime64[s]").astype("int64")
        df = pd.DataFrame({"t": ts.to_numpy(), "o": raw["open"].to_numpy(float),
                           "h": raw["high"].to_numpy(float), "l": raw["low"].to_numpy(float),
                           "c": raw["close"].to_numpy(float),
                           "v": raw["volume"].to_numpy("int64"), "oi": 0})
        df, self.rep[key] = I.clean(df, "NSE", intraday=True)
        self._mem[key] = df
        return df


# ── the service ───────────────────────────────────────────────────────────────

class HistoryService:
    def __init__(self, instruments, kite: KiteSource | None = None, local: LocalSource | None = None):
        self.inst = instruments
        self.kite = kite or KiteSource()
        self.local = local or LocalSource()
        self.eod = EOD.EodFiles()                # NSE end-of-day files: daily days the archives lack
        self._today_mem: dict = {}            # (token, interval, day) -> (time, df)
        self._file_locks: dict = {}
        self._glock = threading.Lock()

    # disk cache: one parquet per (token, interval) + coverage json (first/last FINAL day)
    def _paths(self, token: int, interval: str):
        d = CACHE / str(token)
        d.mkdir(parents=True, exist_ok=True)
        return d / f"{interval}.parquet", d / f"{interval}.json"

    def _lock_for(self, key):
        with self._glock:
            return self._file_locks.setdefault(key, threading.Lock())

    def _kite_range(self, token: int, interval: str, start: dt.date, end: dt.date,
                    continuous: bool) -> pd.DataFrame:
        """[start, end] from cache + Kite. Final days are cached; today is re-fetched."""
        today = ist_now().date()
        pq, meta = self._paths(token, interval)
        with self._lock_for((token, interval)):
            df = pd.read_parquet(pq) if pq.exists() else pd.DataFrame(columns=COLS)
            cov = json.loads(meta.read_text()) if meta.exists() else {}
            lo = dt.date.fromisoformat(cov["from"]) if cov.get("from") else None
            hi = dt.date.fromisoformat(cov["to"]) if cov.get("to") else None
            final_end = min(end, today - dt.timedelta(days=1))
            parts = []
            if start <= final_end:
                if lo is None:
                    parts.append((start, final_end))
                else:
                    if start < lo:
                        parts.append((start, lo - dt.timedelta(days=1)))
                    if final_end > hi:
                        parts.append((hi + dt.timedelta(days=1), final_end))
            fetched = [self.kite.fetch(token, interval, a, b, continuous) for a, b in parts]
            if fetched:
                df = pd.concat([df] + fetched, ignore_index=True).drop_duplicates("t", keep="last")
                df = df.sort_values("t").reset_index(drop=True)
                end_cut = A.to_chart_time(dt.datetime.combine(today, dt.time(0, 0)))
                df = df[df["t"] < end_cut]                     # cache final days only
                new_lo = min([x for x in [lo, start] if x])
                new_hi = max([x for x in [hi, final_end] if x])
                tmp = pq.with_suffix(".tmp")
                df.to_parquet(tmp, index=False)
                os.replace(tmp, pq)
                meta.write_text(json.dumps({"from": new_lo.isoformat(), "to": new_hi.isoformat()}))
        out = df
        if end >= today:
            key = (token, interval, today)
            hit = self._today_mem.get(key)
            if hit and time.monotonic() - hit[0] < 5:
                live = hit[1]
            else:
                live = self.kite.fetch(token, interval, today, today, continuous)
                self._today_mem[key] = (time.monotonic(), live)
            out = pd.concat([out, live], ignore_index=True)
        a = A.to_chart_time(dt.datetime.combine(start, dt.time(0, 0)))
        b = A.to_chart_time(dt.datetime.combine(end + dt.timedelta(days=1), dt.time(0, 0)))
        return out[(out["t"] >= a) & (out["t"] < b)]

    def _topup_daily(self, daily: pd.DataFrame, inst, before: int | None) -> tuple[pd.DataFrame, str]:
        """Add the NSE trading days after the last daily candle from NSE's end-of-day files (offline only)."""
        if before is not None or inst.exchange != "NSE" or inst.kind not in ("EQ", "INDEX") or not len(daily):
            return daily, ""
        last = dt.datetime.fromtimestamp(int(daily["t"].iloc[-1]), dt.timezone.utc).date()
        try:
            add = self.eod.daily_after(inst.kind, inst.symbol, last)
        except Exception as e:
            log.warning("eod top-up %s: %s", inst.symbol, e)
            return daily, ""
        if not len(add):
            return daily, ""
        out = pd.concat([daily, add], ignore_index=True)
        return out, f"{len(add)} newest day{'s' if len(add) > 1 else ''} from NSE end-of-day files."

    def _kite_cache(self, token: int, interval: str) -> pd.DataFrame | None:
        """The final-day candles saved by _kite_range (no Kite call). None when nothing is saved."""
        pq, _ = self._paths(token, interval)
        if not pq.exists():
            return None
        with self._lock_for((token, interval)):
            try:
                df = pd.read_parquet(pq)
            except Exception as e:
                log.warning("kite cache %s/%s unreadable: %s", token, interval, e)
                return None
        return df if len(df) else None

    def bars(self, token: int, tf_text: str, before: int | None = None, count: int = 600) -> dict:
        """Up to `count` bars of `tf` that start before chart time `before` (None = up to now).

        Returns {bars: [[t,o,h,l,c,v,oi]...], source, complete (no older data), note}.
        """
        tf = A.parse_tf(tf_text)
        inst = self.inst.get(token)
        if inst is None:
            raise NoData(f"Instrument {token} is not in today's Kite instrument list — an expired futures/options contract or a delisted symbol. Pick a current one with symbol search.")
        if tf.kind == "s":
            raise NoData("seconds bars have no history — they are built live from ticks")
        base = A.kite_base(tf)
        exch = inst.exchange
        today = ist_now().date()
        end = today if before is None else (A.chart_time_to_ist(before - 1).date())
        if self.kite.available():
            continuous = inst.kind == "FUT" and tf.kind in ("D", "W", "M")
            bpd = _bars_per_day(tf)
            want_days = int(count / bpd * 7 / 5 * 1.2) + 4
            want_days = min(want_days, 3650 if base[0] == "day" else 2000)
            start = end - dt.timedelta(days=want_days)
            got = pd.DataFrame(columns=COLS)
            for attempt in range(4):              # widen backwards until enough bars
                raw = self._kite_range(token, base[0], start, end, continuous)
                raw, rep = I.clean(raw, exch, intraday=base[0] != "day")
                if before is not None:
                    raw = raw[raw["t"] < before]
                got = A.aggregate(raw, tf, exch) if base[1] != tf_minutes(tf) or tf.kind != "m" else raw
                if len(got) >= count or want_days >= 3650:
                    break
                want_days = min(want_days * 2, 3650)
                start = end - dt.timedelta(days=want_days)
            complete = len(got) < count
            got = got.tail(count)
            return _answer(got, "kite", complete, I.describe(rep))
        # offline fallback 1: candles this terminal saved from Kite earlier (weekends, before the morning login)
        bm = self.local.base_minutes(inst.token, inst.symbol, inst.kind)
        cached = self._kite_cache(token, base[0])
        if cached is not None:
            raw, rep = I.clean(cached, exch, intraday=base[0] != "day")
            if before is not None:
                raw = raw[raw["t"] < before]
            if len(raw):
                extra = ""
                if base[0] == "day":
                    raw, extra = self._topup_daily(raw, inst, before)
                got = A.aggregate(raw, tf, exch) if base[1] != tf_minutes(tf) or tf.kind != "m" else raw
                more = bm is not None or (tf.kind in ("D", "W", "M") and self.local.has_daily(inst.symbol, inst.kind))
                last = A.chart_time_to_ist(int(raw["t"].iloc[-1]))
                when = f"{last:%d-%b-%Y %H:%M}" if base[0] != "day" else f"{last:%d-%b-%Y}"
                note = f"Saved Kite candles — Kite unavailable ({self.kite.error}). Data ends {when}. {extra}".strip()
                note = f"{note} {I.describe(rep)}".strip()
                return _answer(got.tail(count), "kite-cache", len(got) <= count and not more, note)
        # offline fallback 2: options and futures from NSE's end-of-day F&O files (daily candles, ~4 months)
        if bm is None and inst.exchange == "NFO" and inst.kind in ("CE", "PE", "FUT"):
            raw = self.eod.fo_daily(inst.root, inst.expiry, inst.strike, inst.kind)
            if before is not None:
                raw = raw[raw["t"] < before]
            if len(raw) and tf.kind in ("D", "W", "M"):
                got = raw if (tf.kind == "D" and tf.n == 1) else A.aggregate(raw, tf, exch)
                first = A.chart_time_to_ist(int(raw["t"].iloc[0]))
                last = A.chart_time_to_ist(int(raw["t"].iloc[-1]))
                note = (f"NSE end-of-day F&O files — Kite is off ({self.kite.error}; it logs in at 09:00 IST). "
                        f"Daily candles {first:%d-%b-%Y} to {last:%d-%b-%Y}.")
                return _answer(got.tail(count), "nse-eod", True, note)
            if len(raw):
                raise NoData(f"Intraday {inst.symbol} needs Kite ({self.kite.error}; it logs in at 09:00 IST). "
                             f"Daily charts are available from NSE's end-of-day files — pick 1D.")
            if before is None:
                raise NoData(f"No candles for {inst.symbol} yet: Kite is off ({self.kite.error}; it logs in at "
                             f"09:00 IST) and NSE's end-of-day files show no trades in it.")
        # offline fallback 3: the archives
        if tf.kind in ("D", "W", "M") and self.local.has_daily(inst.symbol, inst.kind):
            raw = self.local.daily(inst.token, inst.symbol, inst.kind)
            if before is not None:
                raw = raw[raw["t"] < before]
            raw, extra = self._topup_daily(raw, inst, before)
            got = raw if (tf.kind == "D" and tf.n == 1) else A.aggregate(raw, tf, exch)
            last = A.chart_time_to_ist(int(raw["t"].iloc[-1])) if len(raw) else None
            note = (f"Offline daily archive (NSE bhavcopy, adjusted) — Kite unavailable ({self.kite.error}). "
                    f"Data ends {last:%d-%b-%Y}. {extra}".strip() if last else "Offline daily archive")
            note = f"{note} {I.describe(self.local.rep.get(('D', inst.token), {}))}".strip()
            return _answer(got.tail(count), "local-daily", len(got) <= count, note)
        if bm is None and tf.kind in ("D", "W", "M") and inst.exchange == "NSE" and inst.kind in ("EQ", "INDEX"):
            # no archive at all (e.g. NIFTY BANK): the last few months from NSE's end-of-day files alone
            start = ist_now().date() - dt.timedelta(days=EOD.TOPUP_MAX_DAYS + 1)
            try:
                raw = self.eod.daily_after(inst.kind, inst.symbol, start)
            except Exception as e:
                log.warning("eod-only daily %s: %s", inst.symbol, e)
                raw = pd.DataFrame(columns=COLS)
            if before is not None:
                raw = raw[raw["t"] < before]
            if len(raw):
                got = raw if (tf.kind == "D" and tf.n == 1) else A.aggregate(raw, tf, exch)
                first = A.chart_time_to_ist(int(raw["t"].iloc[0]))
                last = A.chart_time_to_ist(int(raw["t"].iloc[-1]))
                note = (f"NSE end-of-day files only — Kite unavailable ({self.kite.error}) and no archive for "
                        f"{inst.symbol}. {first:%d-%b-%Y} to {last:%d-%b-%Y}.")
                return _answer(got.tail(count), "nse-eod", True, note)
        if bm is None:
            if self.local.has_daily(inst.symbol, inst.kind):
                raise NoData(f"Intraday {inst.symbol} needs Kite ({self.kite.error}). "
                             f"Daily, weekly and monthly charts are available offline back to 2005 — pick 1D.")
            if inst.exchange == "NSE" and inst.kind in ("EQ", "INDEX"):
                raise NoData(f"Intraday {inst.symbol} needs Kite ({self.kite.error}). Daily charts of the last few "
                             f"months are available from NSE's end-of-day files — pick 1D.")
            raise NoData(f"Kite unavailable ({self.kite.error}) and no local archive for {inst.symbol}")
        if tf.kind == "m" and tf.n % bm:
            raise NoData(f"{tf.n}-minute bars need Kite ({self.kite.error}). The offline archive for {inst.symbol} is {bm}-minute bars; pick a multiple of {bm}.")
        raw = self.local.load(inst.token, inst.symbol, inst.kind)
        if before is not None:
            raw = raw[raw["t"] < before]
        if tf.kind == "m" and tf.n == bm:
            got = raw
        elif tf.kind == "m":
            got = A.aggregate(raw.tail(count * (tf.n // bm) + 400), tf, exch)
        else:                                         # D/W/M: daily first, then the NSE days it lacks
            daily, extra = self._topup_daily(A.aggregate(raw, A.parse_tf("D"), exch), inst, before)
            got = daily if (tf.kind == "D" and tf.n == 1) else A.aggregate(daily, tf, exch)
            if extra:
                last = A.chart_time_to_ist(int(daily["t"].iloc[-1]))
                note = f"Offline archive — Kite unavailable ({self.kite.error}). Data ends {last:%d-%b-%Y}. {extra}"
                note = f"{note} {I.describe(self.local.rep.get(inst.token, {}))}".strip()
                return _answer(got.tail(count), self.local.name, len(got) <= count, note)
        complete = len(got) <= count
        last = A.chart_time_to_ist(int(raw["t"].iloc[-1])) if len(raw) else None
        note = (f"Offline archive — Kite unavailable ({self.kite.error}). "
                f"Data ends {last:%d-%b-%Y %H:%M}." if last else "Offline archive")
        note = f"{note} {I.describe(self.local.rep.get(inst.token, {}))}".strip()
        return _answer(got.tail(count), self.local.name, complete, note)


def tf_minutes(tf: A.TF) -> int:
    return tf.n if tf.kind == "m" else -1


def _bars_per_day(tf: A.TF) -> float:
    if tf.kind == "m":
        return max(375 / tf.n, 1 / 1)
    return {"D": 1.0 / tf.n, "W": 0.2 / tf.n, "M": 1 / 21 / tf.n}[tf.kind]


def _answer(df: pd.DataFrame, source: str, complete: bool, note: str) -> dict:
    if df.empty:
        return {"bars": [], "source": source, "complete": True, "note": note or "no data"}
    a = df[["t", "o", "h", "l", "c", "v"]].copy()
    a["oi"] = df["oi"] if "oi" in df else 0
    vals = a.to_numpy()
    bars = [[int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4]), int(r[5]), int(r[6])]
            for r in vals]
    return {"bars": bars, "source": source, "complete": bool(complete), "note": note}
