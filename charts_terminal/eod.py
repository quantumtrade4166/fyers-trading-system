"""
charts_terminal/eod.py — NSE's official end-of-day files, used when Kite is not logged in
(weekends, holidays, before the morning login).

Source: NSE archives (public, one zip per trading day):
  F&O   content/fo/BhavCopy_NSE_FO_0_0_0_<YYYYMMDD>_F_0000.csv.zip   every NSE future and option
  Cash  content/cm/BhavCopy_NSE_CM_0_0_0_<YYYYMMDD>_F_0000.csv.zip   every NSE equity
  Index content/indices/ind_close_all_<DDMMYYYY>.csv                   every NSE index (daily OHLC)
Both carry the day's open/high/low/close, previous close, volume and (F&O) open interest.
They are turned into Kite-shaped quote dicts so the chain and the F&O board render them exactly like
Kite quotes, but the answer is labelled "NSE end-of-day close <date>" — never passed off as live.

The daily charts also use the cash + index files to add the days the offline archives do not have yet
(daily_after), so an offline daily chart always reaches the last trading day.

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
IND_URL = "https://nsearchives.nseindia.com/content/indices/ind_close_all_{d:%d%m%Y}.csv"
TOPUP_MAX_DAYS = 130                # daily top-up looks back at most this far (older gaps stay gaps)
KEEP = {"fo": 5, "cm": 160, "ind": 160}
SLIM = DIR / "fo_slim"              # one small parquet per F&O day: prices of every contract (offline option charts)
SLIM_DAYS = TOPUP_MAX_DAYS          # how far back the slim F&O days reach
BACKFILL_PAUSE_S = 1.5              # between NSE downloads while filling the slim days
# Kite index names that differ from NSE's index file (anything else matches by upper-case name)
IND_ALIAS = {"NIFTY FIN SERVICE": "NIFTY FINANCIAL SERVICES", "NIFTY MID SELECT": "NIFTY MIDCAP SELECT",
             "NIFTY SMLCAP 100": "NIFTY SMALLCAP 100", "NIFTY SMLCAP 50": "NIFTY SMALLCAP 50",
             "NIFTY SMLCAP 250": "NIFTY SMALLCAP 250", "NIFTY MIDCAP 150": "NIFTY MIDCAP 150",
             "NIFTY PVT BANK": "NIFTY PRIVATE BANK", "NIFTY CONSR DURBL": "NIFTY CONSUMER DURABLES",
             "NIFTY OIL AND GAS": "NIFTY OIL & GAS", "NIFTY HEALTHCARE": "NIFTY HEALTHCARE INDEX"}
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
        SLIM.mkdir(parents=True, exist_ok=True)
        self._fo_memo: dict = {}                             # contract -> (days seen, frame)

    @staticmethod
    def _download(seg: str, d: dt.date) -> bytes | None:
        url = IND_URL.format(d=d) if seg == "ind" else URL.format(seg=seg, SEG=seg.upper(), d=d)
        req = urllib.request.Request(url,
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
        f = DIR / f"{seg}_{d:%Y%m%d}.csv{'' if seg == 'ind' else '.zip'}"
        if f.exists():
            df = parse(f.read_bytes())
        else:
            if key in self._miss and (self._miss[key] is None or time.monotonic() - self._miss[key] < MISS_RETRY_S):
                return None
            raw = self._fetch(seg, d)
            if not raw:                                       # a past day NSE never published = holiday
                self._miss[key] = None if d < ist_now().date() - dt.timedelta(days=3) else time.monotonic()
                return None
            df = parse(raw)
            f.write_bytes(raw)
            for old in sorted(DIR.glob(f"{seg}_*.csv*"))[:-KEEP.get(seg, 5)]:
                old.unlink(missing_ok=True)
        if seg == "fo" and not _slim_path(d).exists():
            try:
                _write_slim(d, df)
            except Exception as e:
                log.warning("slim F&O file %s: %s", d, e)
        if seg == "fo":                                        # big: keep only the newest in memory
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


    # ── daily candles for the offline charts ──────────────────────────────────
    def _bars_of_day(self, seg: str, d: dt.date) -> dict | None:
        key = ("bars", seg, d)
        if key in self._mem:
            return self._mem[key]
        df = self._day(seg, d)
        if df is None:
            return None
        out = {}
        if seg == "cm":
            for r in df[df["SctySrs"].isin(["EQ", "BE"])].itertuples(index=False):
                out[r.TckrSymb] = (r.OpnPric, r.HghPric, r.LwPric, r.ClsPric, r.TtlTradgVol)
        else:
            num = lambda v: pd.to_numeric(df[v], errors="coerce")
            o, h, l, c = num("Open Index Value"), num("High Index Value"), num("Low Index Value"), num("Closing Index Value")
            for i, n in enumerate(df["Index Name"]):
                out[str(n).strip().upper()] = (o.iloc[i], h.iloc[i], l.iloc[i], c.iloc[i], 0)
        self._mem[key] = out
        return out

    def daily_after(self, kind: str, symbol: str, last: dt.date) -> pd.DataFrame:
        """Daily candles [t,o,h,l,c,v,oi] for NSE trading days after `last` (EQ from the cash file, INDEX from
        the index file). Chart time = the date at 00:00 (as the other daily sources). Empty when none."""
        seg = "cm" if kind == "EQ" else "ind" if kind == "INDEX" else None
        if seg is None:
            return pd.DataFrame(columns=["t", "o", "h", "l", "c", "v", "oi"])
        name = symbol.upper() if seg == "cm" else IND_ALIAS.get(symbol.upper(), symbol.upper())
        today = ist_now().date()
        d = max(last + dt.timedelta(days=1), today - dt.timedelta(days=TOPUP_MAX_DAYS))
        rows = []
        with self._lock:
            while d <= today:
                if d.weekday() < 5:
                    try:
                        day = self._bars_of_day(seg, d)
                    except Exception as e:
                        log.warning("NSE %s file %s: %s", seg, d, e)
                        day = None
                    r = day.get(name) if day else None
                    if r and all(pd.notna(x) and x > 0 for x in r[:4]):
                        t = int(dt.datetime(d.year, d.month, d.day, tzinfo=dt.timezone.utc).timestamp())
                        rows.append([t, float(r[0]), float(r[1]), float(r[2]), float(r[3]),
                                     int(r[4]) if pd.notna(r[4]) else 0, 0])
                d += dt.timedelta(days=1)
        return pd.DataFrame(rows, columns=["t", "o", "h", "l", "c", "v", "oi"])

    # ── daily candles of F&O contracts (options, futures) from the slim F&O days ──────────────────────
    def fo_daily(self, root: str, expiry: str, strike, kind: str) -> pd.DataFrame:
        """Daily candles [t,o,h,l,c,v,oi] of one NSE F&O contract over the slim days kept (about 4 months).
        Days the contract did not trade are left out. Empty when none."""
        files = sorted(SLIM.glob("*.parquet"))
        key = (root.upper(), expiry, None if kind == "FUT" else float(strike), kind)
        memo = self._fo_memo.get(key)
        if memo and memo[0] == len(files) and (not files or memo[1] == files[-1].name):
            return memo[2]
        rows = []
        for f in files:
            try:
                df = pd.read_parquet(f, filters=[("sym", "==", key[0])])
            except Exception as e:
                log.warning("slim F&O %s: %s", f.name, e)
                continue
            df = df[(df["exp"] == expiry) & (df["typ"] == kind)]
            if kind != "FUT":
                df = df[(df["k"] - key[2]).abs() < 1e-6]
            if not len(df):
                continue
            r = df.iloc[0]
            if not all(pd.notna(r[x]) and r[x] > 0 for x in ("o", "h", "l", "c")):
                continue                                       # listed but not traded that day
            d = dt.datetime.strptime(f.stem, "%Y%m%d")
            t = int(dt.datetime(d.year, d.month, d.day, tzinfo=dt.timezone.utc).timestamp())
            rows.append([t, float(r["o"]), float(r["h"]), float(r["l"]), float(r["c"]),
                         int(r["v"]) if pd.notna(r["v"]) else 0, int(r["oi"]) if pd.notna(r["oi"]) else 0])
        out = pd.DataFrame(rows, columns=["t", "o", "h", "l", "c", "v", "oi"])
        if len(self._fo_memo) > 300:
            self._fo_memo.clear()
        self._fo_memo[key] = (len(files), files[-1].name if files else "", out)
        return out

    def slim_span(self) -> tuple[dt.date, dt.date, int] | None:
        files = sorted(SLIM.glob("*.parquet"))
        if not files:
            return None
        p = lambda f: dt.datetime.strptime(f.stem, "%Y%m%d").date()
        return p(files[0]), p(files[-1]), len(files)

    def backfill_fo(self, stop=None):
        """Fill the slim F&O days back SLIM_DAYS (one NSE download every BACKFILL_PAUSE_S; days NSE never
        published are holidays) and drop slim days older than that."""
        today = ist_now().date()
        oldest = today - dt.timedelta(days=SLIM_DAYS)
        for f in SLIM.glob("*.parquet"):
            try:
                if dt.datetime.strptime(f.stem, "%Y%m%d").date() < oldest:
                    f.unlink(missing_ok=True)
            except ValueError:
                pass
        n = 0
        d = today
        while d >= oldest:
            if stop is not None and stop.is_set():
                return n
            if d.weekday() < 5 and not _slim_path(d).exists() and ("fo", d) not in self._miss:
                zf = DIR / f"fo_{d:%Y%m%d}.csv.zip"
                try:
                    raw = zf.read_bytes() if zf.exists() else self._fetch("fo", d)   # no lock while downloading
                    if raw:
                        _write_slim(d, parse(raw))
                        n += 0 if zf.exists() else 1
                    else:
                        self._miss[("fo", d)] = None if d < today - dt.timedelta(days=3) else time.monotonic()
                except Exception as e:
                    log.warning("slim F&O backfill %s: %s", d, e)
                if not zf.exists():
                    time.sleep(BACKFILL_PAUSE_S)
            d -= dt.timedelta(days=1)
        log.info("slim F&O days: %d downloaded, span %s", n, self.slim_span())
        return n

    def prewarm(self):
        """Fetch the recent cash + index files once (background thread at start-up)."""
        try:
            self.daily_after("EQ", "RELIANCE", ist_now().date() - dt.timedelta(days=TOPUP_MAX_DAYS))
            self.daily_after("INDEX", "NIFTY 50", ist_now().date() - dt.timedelta(days=TOPUP_MAX_DAYS))
        except Exception as e:
            log.warning("eod prewarm: %s", e)


def _slim_path(d: dt.date):
    return SLIM / f"{d:%Y%m%d}.parquet"


def _write_slim(d: dt.date, df: pd.DataFrame):
    """The prices of every contract of one F&O day, sorted by underlying (small row groups: a chart reads
    only its underlying's rows)."""
    typ = df["OptnTp"].where(df["OptnTp"].isin(["CE", "PE"]), "FUT")
    keep = df["FinInstrmTp"].isin(["STO", "IDO", "STF", "IDF"]) if "FinInstrmTp" in df else slice(None)
    out = pd.DataFrame({
        "sym": df["TckrSymb"].str.upper(), "exp": df["XpryDt"].str[:10],
        "k": df["StrkPric"].where(typ != "FUT"), "typ": typ,
        "o": df["OpnPric"], "h": df["HghPric"], "l": df["LwPric"], "c": df["ClsPric"],
        "v": df["TtlTradgVol"], "oi": df["OpnIntrst"]})[keep]
    out = out.sort_values(["sym", "exp", "typ", "k"]).reset_index(drop=True)
    tmp = _slim_path(d).with_suffix(".tmp")
    out.to_parquet(tmp, index=False, row_group_size=4000)
    tmp.replace(_slim_path(d))


def label(d: dt.date) -> str:
    return f"NSE end-of-day close {d:%d-%b-%Y}"
