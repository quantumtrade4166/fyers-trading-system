"""NIFTY 1-second option + index history for the Synthetic / Premium to-and-fro backtest.

Days    : every trading day 0 or 1 session before the weekly expiry (+ every Friday for NIFTY).
Index   : --index NIFTY (Tue expiry, step 50) or --index SENSEX (BSE, Thu expiry, step 100, reach 500/2000).
Expiry  : the front weekly (next expiry on/after the day).
Strikes : CE  from day-low - 150  to day-high + 600   (step 50)
          PE  from day-low - 600  to day-high + 150
          = every strike the books can sell (6 strikes x 100 gap + Start OTM) wherever the day went.
Index   : NIFTY cash 1-second for the day (entry-gap check, day range).

Storage (one folder per day, so nothing ever rewrites a giant year file):
    data/BREEZE_OPTIONS/NIFTY_1S/{date}/index_1s.parquet
    data/BREEZE_OPTIONS/NIFTY_1S/{date}/options_1s.parquet   (written when the day is complete)
    data/BREEZE_OPTIONS/NIFTY_1S/{date}/parts/*.parquet      (per contract while the day is in progress)
Resumable: a finished day / contract is skipped. Newest day first.

    .venv\\Scripts\\python.exe -m options.breeze.download_1s_tofro --start 2026-09-01 --end 2026-12-01
    .venv\\Scripts\\python.exe -m options.breeze.download_1s_tofro --plan      # days + contract count, no option calls
"""
import sys
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

import argparse
import json
import math
import time
from datetime import datetime, timedelta
from pathlib import Path

import os
import threading

import pandas as pd
from breeze_connect import BreezeConnect

from options.breeze.config import DATA_DIR
from options.breeze.downloader import Contract, Downloader, Manifest, load_expiry_calendar
from options.breeze.throttle import Throttle
from options.breeze.session import get_client

# per index: option code/exchange, index code/exchange, strike step, CE/PE reach (ITM, OTM points), Fridays?
CFG = {
    "NIFTY":  dict(code="NIFTY", exch="NFO", icode="NIFTY", iexch="NSE", step=50,
                   itm=150, otm=600, fridays=True, out="NIFTY_1S"),
    "SENSEX": dict(code="BSESEN", exch="BFO", icode="BSESEN", iexch="BSE", step=100,
                   itm=500, otm=2000, fridays=False, out="SENSEX_1S"),
}
X = CFG["NIFTY"]                         # set in main()
OUT = DATA_DIR / X["out"]
STEP = X["step"]
EXTRA_EXPIRIES = ["2026-12-01",          # NIFTY calendar csv ends 2026-11-23
                  "2026-05-26"]          # missing from the csv (28-May holiday week)


# ── anti-hang (the Breeze SDK has no request timeout: a VPS run once sat 11 h on one read) ──
CALL_TIMEOUT_S = 60          # one request longer than this is abandoned and retried
STALL_EXIT_S = 900           # no completed request for 15 min -> exit; run_breeze_1s.bat restarts + resumes
_last_ok = time.time()
_orig_hist = BreezeConnect.get_historical_data_v2


def _guarded(self, *a, **k):
    global _last_ok
    box = {}

    def run():
        try:
            box["r"] = _orig_hist(self, *a, **k)
        except Exception as e:
            box["e"] = e

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(CALL_TIMEOUT_S)
    if t.is_alive():
        log(f"  [timeout] Breeze call > {CALL_TIMEOUT_S}s abandoned, retrying")
        raise TimeoutError(f"breeze request timed out after {CALL_TIMEOUT_S}s")
    if "e" in box:
        raise box["e"]
    _last_ok = time.time()
    return box["r"]


BreezeConnect.get_historical_data_v2 = _guarded


def _stall_watchdog():
    while True:
        time.sleep(30)
        if time.time() - _last_ok > STALL_EXIT_S:
            log(f"  [stall] no completed Breeze call for {STALL_EXIT_S // 60} min -- exiting for a restart")
            os._exit(3)


def log(msg: str) -> None:
    print(f"{datetime.now():%Y-%m-%d %H:%M:%S}  {msg}", flush=True)


class Fetcher:
    def __init__(self):
        args = argparse.Namespace(interval="1second", stock_code=X["code"], exchange_code=X["exch"],
                                  adaptive=True, workers=1, per_minute=None, ignore_daily_cap=True,
                                  flush_every=50_000, dry_run=False, start="2000-01-01",
                                  end="2100-01-01", expiries=1, strikes=0)
        d = Downloader.__new__(Downloader)
        d.args, d.interval, d.stock_code, d.exchange_code = args, "1second", X["code"], X["exch"]
        d.strike_step = STEP
        d.manifest = Manifest()
        d.throttle = Throttle(verbose=False, ignore_daily_cap=True)
        d.client = get_client()
        self.d = d

    def relogin(self):
        log("  re-login to Breeze")
        self.d.client = get_client()

    # -- index (cash), windowed under the 1000-candle cap --
    def index_day(self, day: str, interval: str) -> pd.DataFrame:
        base = pd.Timestamp(day).to_pydatetime()
        o, c = base.replace(hour=9, minute=15), base.replace(hour=15, minute=30)
        n = 23 if interval == "1second" else 1
        step = (c - o).total_seconds() / n
        rows = []
        for i in range(n):
            a, b = o + timedelta(seconds=step * i), o + timedelta(seconds=step * (i + 1))
            for attempt in range(4):
                self.d.throttle.acquire()
                try:
                    r = self.d.client.get_historical_data_v2(
                        interval=interval, from_date=a.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
                        to_date=b.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
                        stock_code=X["icode"], exchange_code=X["iexch"], product_type="cash")
                except Exception as exc:
                    log(f"  index error {exc!r}; retry")
                    time.sleep(5 * (attempt + 1))
                    continue
                if r.get("Status") == 200:
                    rows += r.get("Success") or []
                    break
                err = str(r.get("Error"))
                if "no data" in err.lower():
                    break
                if any(w in err.lower() for w in ("session", "token", "invalid user")):   # 3-Dec: a 2nd login on
                    # the same account (another job) replaces the token -> "Invalid User Details"
                    self.relogin()
                    continue
                log(f"  index API error {err}; retry")
                time.sleep(5 * (attempt + 1))
            else:
                raise RuntimeError(f"index fetch failed {day} {a}")
        if not rows:
            return pd.DataFrame()
        df = pd.DataFrame(rows)
        df["datetime"] = pd.to_datetime(df["datetime"])
        for k in ("open", "high", "low", "close"):
            df[k] = pd.to_numeric(df[k], errors="coerce")
        return (df[["datetime", "open", "high", "low", "close"]]
                .drop_duplicates("datetime").sort_values("datetime").reset_index(drop=True))

    def option_day(self, c: Contract) -> pd.DataFrame:
        for attempt in range(3):
            status, raw, err = self.d.fetch_contract(c)
            if status != "error":
                return pd.DataFrame(self.d.normalise(raw, c)) if raw else pd.DataFrame()
            if any(w in err.lower() for w in ("session", "token", "expired", "auth", "invalid user")):
                self.relogin()
                continue
            log(f"  option error {err[:120]}; retry {attempt + 1}")
            time.sleep(30)
        raise RuntimeError(f"option fetch failed {c}")


def plan_days(f: Fetcher, start: str, end: str) -> list[tuple[str, str, int]]:
    """(day, expiry, dte) for every target day. Trading days = days the index has 1-min data."""
    # shared by every job of this index (history is split across jobs / accounts): re-read before each
    # write, merge, write via a temp file + replace so two jobs never leave half a file
    cache = OUT / "_trading_days.json"

    def _read():
        try:
            return json.loads(cache.read_text()) if cache.exists() else {}
        except (ValueError, OSError):
            return {}
    known = _read()
    days = []
    for d in pd.bdate_range(start, end):
        ds = str(d.date())
        if ds not in known:
            known[ds] = not f.index_day(ds, "1minute").empty
            cache.parent.mkdir(parents=True, exist_ok=True)
            merged = {**_read(), **known}
            tmp = cache.with_name(f"_trading_days.{os.getpid()}.tmp")
            tmp.write_text(json.dumps(merged, indent=0))
            os.replace(tmp, cache)
        if known[ds]:
            days.append(ds)
    if X["code"] == "NIFTY":
        exps = sorted({str(pd.Timestamp(x).date()) for x in load_expiry_calendar("NIFTY")} | set(EXTRA_EXPIRIES))
    else:
        # History (owner 3-Dec): BSE moved the weekly Friday -> Tuesday -> Thursday, so use the expiry
        # calendar discovered from Breeze (options.breeze.sensex_calendar) up to its last date; after it,
        # weekly = Thursday, a Thursday holiday moves it to the trading day before.
        try:
            cal = [str(x) for x in load_expiry_calendar("BSESEN")]
        except RuntimeError:
            cal = []
        exps = [e for e in cal if start <= e]
        cal_end = cal[-1] if cal else ""
        for th in pd.date_range(max(start, cal_end) if cal_end else start,
                                pd.Timestamp(end) + pd.Timedelta(days=7), freq="W-THU"):
            if cal_end and str(th.date()) <= cal_end:
                continue
            if th > pd.Timestamp(end):          # past our known days: keep the Thursday itself
                exps.append(str(th.date()))
                continue
            wk = [d for d in days if pd.Timestamp(d) <= th and pd.Timestamp(d) > th - pd.Timedelta(days=7)]
            exps.append(wk[-1] if wk else str(th.date()))
    out = []
    for ds in days:
        exp = next((e for e in exps if e >= ds), None)
        if exp is None or exp > end:        # expiry past our known days: DTE can't be counted
            continue
        dte = sum(1 for x in days if ds < x <= exp)
        if exp not in days and exp <= end:
            log(f"  WARNING expiry {exp} is not a trading day (day {ds})")
        if dte <= 1 or (X["fridays"] and pd.Timestamp(ds).weekday() == 4):
            out.append((ds, exp, dte))
    return out


def strikes_for(lo: float, hi: float):
    fl = lambda x: int(math.floor(x / STEP) * STEP)
    cl = lambda x: int(math.ceil(x / STEP) * STEP)
    ce = list(range(fl(lo - X["itm"]), cl(hi + X["otm"]) + 1, STEP))
    pe = list(range(fl(lo - X["otm"]), cl(hi + X["itm"]) + 1, STEP))
    return ce, pe


def run_day(f: Fetcher, day: str, exp: str, dte: int) -> None:
    folder = OUT / day
    final = folder / "options_1s.parquet"
    if final.exists():
        log(f"{day} done already")
        return
    folder.mkdir(parents=True, exist_ok=True)
    idx_path = folder / "index_1s.parquet"
    if idx_path.exists():
        idx = pd.read_parquet(idx_path)
    else:
        idx = f.index_day(day, "1second")
        if idx.empty:
            raise RuntimeError(f"no 1-second index for {day}")
        idx.to_parquet(idx_path, index=False)
    lo, hi = float(idx["low"].min()), float(idx["high"].max())
    ce, pe = strikes_for(lo, hi)
    todo = [("call", k) for k in ce] + [("put", k) for k in pe]
    log(f"{day} exp {exp} dte {dte}  index {lo:.0f}-{hi:.0f}  {len(ce)} CE + {len(pe)} PE")
    parts = folder / "parts"
    parts.mkdir(exist_ok=True)
    t0 = time.time()
    for i, (right, k) in enumerate(todo, 1):
        p = parts / f"{k}{'CE' if right == 'call' else 'PE'}.parquet"
        if p.exists():
            continue
        c = Contract(trade_date=day, expiry_date=exp, strike_price=k, right=right,
                     stock_code=X["code"], exchange_code=X["exch"])
        df = f.option_day(c)
        if df.empty:
            df = pd.DataFrame({"datetime": pd.Series(dtype="datetime64[ns]")})
        tmp = p.with_suffix(".tmp")
        df.to_parquet(tmp, index=False)
        tmp.replace(p)
        if i % 10 == 0:
            log(f"  {day} {i}/{len(todo)}  {time.time() - t0:.0f}s")
    frames = [pd.read_parquet(x) for x in sorted(parts.glob("*.parquet"))]
    frames = [x for x in frames if len(x)]
    if not frames:
        log(f"{day} NO DATA in any contract for expiry {exp} -- wrong expiry? day skipped, folder left for a look")
        return
    allo = pd.concat(frames, ignore_index=True).sort_values(["datetime", "strike_price", "option_type"])
    tmp = final.with_suffix(".tmp")
    allo.to_parquet(tmp, index=False)
    tmp.replace(final)
    for x in parts.glob("*.parquet"):
        x.unlink()
    parts.rmdir()
    (folder / "meta.json").write_text(json.dumps(
        {"day": day, "expiry": exp, "dte": dte, "index_low": lo, "index_high": hi,
         "ce": [ce[0], ce[-1]], "pe": [pe[0], pe[-1]], "rows": len(allo),
         "contracts_with_data": len(frames), "contracts_asked": len(todo),
         "minutes": round((time.time() - t0) / 60, 1)}, indent=1))
    log(f"{day} COMPLETE  {len(allo):,} rows, {len(frames)}/{len(todo)} contracts traded, "
        f"{(time.time() - t0) / 60:.1f} min")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2026-09-01")
    ap.add_argument("--end", default="2026-12-01")
    ap.add_argument("--plan", action="store_true")
    ap.add_argument("--index", default="NIFTY", choices=sorted(CFG))
    a = ap.parse_args()
    threading.Thread(target=_stall_watchdog, daemon=True).start()
    global X, OUT, STEP
    X = CFG[a.index]
    OUT, STEP = DATA_DIR / X["out"], X["step"]
    log(f"index {a.index}  -> {OUT}")
    f = Fetcher()
    days = plan_days(f, a.start, a.end)
    log(f"{len(days)} target days: " + ", ".join(f"{d}({'Fri' if pd.Timestamp(d).weekday() == 4 else ''}"
                                                 f"dte{t})" for d, _, t in days))
    if a.plan:
        return 0
    # Priority window (owner 6-Dec: NIFTY 0/1 DTE Jan-2026 -> closing-auction start first):
    # config/breeze_1s_priority.json {"NIFTY": {"start": "2026-01-01", "end": "2026-08-02", "max_dte": 1}}
    pr = {}
    try:
        pr = json.loads((Path(__file__).resolve().parents[2] / "config" / "breeze_1s_priority.json").read_text()).get(a.index, {})
    except (OSError, ValueError):
        pass
    def _first(x):
        d, _, t = x
        return bool(pr) and pr.get("start", "") <= d <= pr.get("end", "9999") and t <= pr.get("max_dte", 9)
    order = sorted([x for x in days if _first(x)], reverse=True) + sorted([x for x in days if not _first(x)], reverse=True)
    if pr:
        log(f"priority first: {sum(map(_first, days))} days {pr}")
    for d, e, t in order:
        run_day(f, d, e, t)
    log("ALL DONE")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
