"""
charts_terminal/eod.py — NSE's official end-of-day files, used when Kite is not logged in
(weekends, holidays, before the morning login).

Source: NSE archives (public, one zip per trading day):
  F&O   content/fo/BhavCopy_NSE_FO_0_0_0_<YYYYMMDD>_F_0000.csv.zip   every NSE future and option
  Cash  content/cm/BhavCopy_NSE_CM_0_0_0_<YYYYMMDD>_F_0000.csv.zip   every NSE equity
Both carry the day's open/high/low/close, previous close, volume and (F&O) open interest.
They are turned into Kite-shaped quote dicts so the chain and the F&O board render them exactly like
Kite quotes, but the answer is labelled "NSE end-of-day close <date>" — never passed off as live.

Units match Kite: OI in shares (as NSE gives it); F&O volume = contracts × lot (NSE gives contracts).
BSE contracts (SENSEX, BANKEX) are not in these files.
"""
from __future__ import annotations

import datetime as dt
import io
import logging
import threading
import time
import urllib.request
import zipfile

import pandas as pd

from .config import DATA, ist_now

log = logging.getLogger("charts.eod")

DIR = DATA / "eod"
URL = "https://nsearchives.nseindia.com/content/{seg}/BhavCopy_NSE_{SEG}_0_0_0_{d:%Y%m%d}_F_0000.csv.zip"
LOOKBACK_DAYS = 10                  # longest run of closed days to look past (Diwali + weekend)
MISS_RETRY_S = 1800                 # a day NSE has not published yet is asked again after 30 min
NUM = ["OpnPric", "HghPric", "LwPric", "ClsPric", "LastPric", "PrvsClsgPric", "UndrlygPric",
       "SttlmPric", "OpnIntrst", "ChngInOpnIntrst", "TtlTradgVol", "StrkPric", "NewBrdLotQty"]


def parse(raw: bytes) -> pd.DataFrame:
    """Zip (or plain CSV) bytes -> frame with numeric columns."""
    if raw[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            raw = z.read(z.namelist()[0])
    df = pd.read_csv(io.BytesIO(raw), dtype=str, keep_default_na=False)
    for c in NUM:
        if c in df:
            df[c] = pd.to_numeric(df[c].replace("", None), errors="coerce")
    return df


def kite_quote(r, fo: bool) -> dict:
    """One bhavcopy row -> the subset of a Kite quote the terminal reads (ohlc.close = previous close)."""
    vol = r["TtlTradgVol"]
    if fo and pd.notna(vol) and pd.notna(r["NewBrdLotQty"]):
        vol = vol * r["NewBrdLotQty"]                       # NSE: contracts; Kite: shares
    num = lambda v: None if pd.isna(v) else float(v)
    q = {"last_price": num(r["ClsPric"]),
         "ohlc": {"open": num(r["OpnPric"]), "high": num(r["HghPric"]), "low": num(r["LwPric"]),
                  "close": num(r["PrvsClsgPric"])},
         "volume": None if pd.isna(vol) else int(vol)}
    if fo:
        q["oi"] = None if pd.isna(r["OpnIntrst"]) else int(r["OpnIntrst"])
        chg = r["ChngInOpnIntrst"]
        q["prev_oi"] = None if q["oi"] is None or pd.isna(chg) else int(r["OpnIntrst"] - chg)
    return q


class EodFiles:
    """The newest published F&O + cash files (downloaded once, kept on disk)."""

    def __init__(self, fetch=None):
        self._fetch = fetch or self._download
        self._lock = threading.Lock()
        self._miss: dict = {}                                # (seg, date) -> monotonic of the 404
        self._mem: dict = {}                                 # (seg, date) -> frame
        DIR.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _download(seg: str, d: dt.date) -> bytes | None:
        req = urllib.request.Request(URL.format(seg=seg, SEG=seg.upper(), d=d),
                                     headers={"User-Agent": "Mozilla/5.0", "Accept": "*/*"})
        try:
            with urllib.request.urlopen(req, timeout=25) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (403, 404):
                return None
            raise

    def _day(self, seg: str, d: dt.date) -> pd.DataFrame | None:
        key = (seg, d)
        if key in self._mem:
            return self._mem[key]
        f = DIR / f"{seg}_{d:%Y%m%d}.csv.zip"
        if f.exists():
            df = parse(f.read_bytes())
        else:
            if key in self._miss and time.monotonic() - self._miss[key] < MISS_RETRY_S:
                return None
            raw = self._fetch(seg, d)
            if not raw:
                self._miss[key] = time.monotonic()
                return None
            df = parse(raw)
            f.write_bytes(raw)
            for old in sorted(DIR.glob(f"{seg}_*.csv.zip"))[:-5]:
                old.unlink(missing_ok=True)
        self._mem = {k: v for k, v in self._mem.items() if k[0] != seg}
        self._mem[key] = df
        return df

    def latest(self, seg: str) -> tuple[dt.date, pd.DataFrame] | None:
        """(trade date, frame) of the newest file NSE has published, looking back LOOKBACK_DAYS."""
        with self._lock:
            today = ist_now().date()
            for back in range(LOOKBACK_DAYS + 1):
                d = today - dt.timedelta(days=back)
                if d.weekday() >= 5:
                    continue
                try:
                    df = self._day(seg, d)
                except Exception as e:
                    log.warning("NSE %s bhavcopy %s: %s", seg, d, e)
                    return None
                if df is not None and len(df):
                    return d, df
        return None

    # ── lookups ──────────────────────────────────────────────────────────────
    def fo_quotes(self, root: str):
        """{(expiry, strike or None, 'CE'/'PE'/'FUT'): kite-like quote}, spot close, date — or None."""
        got = self.latest("fo")
        if not got:
            return None
        d, df = got
        sub = df[df["TckrSymb"] == root.upper()]
        out = {}
        for _, r in sub.iterrows():
            typ = r["OptnTp"] if r["OptnTp"] in ("CE", "PE") else "FUT"
            out[(r["XpryDt"], None if typ == "FUT" else float(r["StrkPric"]), typ)] = kite_quote(r, True)
        spot = sub["UndrlygPric"].dropna()
        return {"quotes": out, "spot": float(spot.iloc[0]) if len(spot) else None, "date": d}

    def equity_quotes(self) -> tuple[dt.date, dict] | None:
        got = self.latest("cm")
        if not got:
            return None
        d, df = got
        eq = df[df["SctySrs"].isin(["EQ", "BE"])]
        return d, {r["TckrSymb"]: kite_quote(r, False) for _, r in eq.iterrows()}

    def future_quotes(self) -> tuple[dt.date, dict] | None:
        """{(symbol, expiry): kite-like quote} for every future."""
        got = self.latest("fo")
        if not got:
            return None
        d, df = got
        fut = df[df["FinInstrmTp"].isin(["STF", "IDF"])]
        return d, {(r["TckrSymb"], r["XpryDt"]): kite_quote(r, True) for _, r in fut.iterrows()}


def label(d: dt.date) -> str:
    return f"NSE end-of-day close {d:%d-%b-%Y}"
