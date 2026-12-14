"""Owner's rule: sell the CALL that is under Rs 50 and opens at its high on the 09:15 5-min candle.

Per day (nearest weekly expiry): walk CE strikes up from ATM in 50s. The first strike whose
09:15 open < 50 AND whose 5-min candle has open == high (high - open <= 0.05) is the trade
(= the highest-priced call under Rs 50 with O=H). Stop scanning once the open falls below Rs 1.
Stop = candle high, exit 15:15. Entries: (a) 09:20 candle close, (b) break of candle low by 12:00
(no trade if the high is taken first). 1 lot, full charges, 0.5 pt slippage.
    python ce50.py 2026 2025
"""
import sys
sys.stdout.reconfigure(encoding="utf-8"); sys.stderr.reconfigure(encoding="utf-8")
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]; sys.path.insert(0, str(ROOT))
import numpy as np, pandas as pd
import backtesting.options_open_high_low.bt as B
from options.breeze.datasource import BreezeData
from options.breeze.downloader import Contract

OUT = B.OUT
GRID = pd.date_range("2000-01-01 09:15", "2000-01-01 15:29", freq="1min").time
cal = pd.to_datetime(pd.read_csv(ROOT / "data/NSE_NIFTY_OPTIONS/expiry_calendar.csv").iloc[:, 0])
cal = sorted(set(cal) | set(pd.date_range("2026-11-24", "2027-01-31", freq="W-TUE")))
idx = pd.read_parquet(ROOT / "data/BREEZE_OPTIONS/NIFTY/index_1min.parquet")
opens = idx.groupby(idx.datetime.dt.normalize()).open.first()

bd = BreezeData(interval="1minute", verbose=False)
dl = bd._dl
fetched = {}          # key -> DataFrame of raw rows fetched this run
calls = 0


def get_bars(day, exp, k, yf):
    """1-min bars for CE k on day, aligned to GRID; None if no 09:15 print."""
    global calls
    c = Contract(str(day.date()), str(exp.date()), int(k), "call", "NIFTY", "NFO")
    key = c.key("1minute")
    if key in fetched:
        df = fetched[key]
    elif dl.manifest.done(key):
        df = yf.get((str(day.date()), int(k), exp), pd.DataFrame())
    else:
        status, raw, err = dl.fetch_contract(c)
        calls += 1
        if status == "error":
            raise RuntimeError(f"{key}: {err}")
        rows = dl.normalise(raw, c) if raw else []
        dl.buffer.extend(rows)
        dl.pending.append((key, status, len(raw), err))
        df = pd.DataFrame(rows)
        fetched[key] = df
        if calls % 100 == 0:
            dl.flush(); print(f"    fetched {calls}", flush=True)
    if df.empty:
        return None
    df = df.copy(); df["datetime"] = pd.to_datetime(df["datetime"])
    df = df.set_index(df.datetime.dt.time)
    df = df[~df.index.duplicated()].reindex(GRID)
    if np.isnan(df.open.iloc[0]):
        return None
    cl = df.close.ffill()
    out = {a: np.ascontiguousarray(df[a].fillna(cl).values, dtype=np.float64) for a in ("open", "high", "low")}
    out["close"] = np.ascontiguousarray(cl.values, dtype=np.float64)
    return out


LO, HI, TAG = 1.0, 50.0, ""          # price band (LO, HI): open must be > LO and < HI
EXPIRY_ONLY = False                  # --expiry: only days that are the expiry day (DTE 0)
TGTS = [0.0]                         # --targets 0 1.5 2 : R multiples (0 = stop/15:15 only)


def run(year):
    yfile = ROOT / f"data/BREEZE_OPTIONS/NIFTY/{year}/ohlcv_1minute.parquet"
    yd = pd.read_parquet(yfile, columns=["datetime", "expiry", "strike_price", "option_type",
                                         "open", "high", "low", "close", "date"])
    yd = yd[yd.option_type == "CALL"]
    yd["expiry"] = pd.to_datetime(yd.expiry)
    yf = {k: g for k, g in yd.groupby(["date", "strike_price", "expiry"])}
    yf = {(str(k[0])[:10], int(k[1]), k[2]): g for k, g in yf.items()}
    rows, days = [], 0
    for day, so in opens[opens.index.year == year].items():
        exp = next(e for e in cal if e >= day)
        if EXPIRY_ONLY and exp != day:
            continue
        days += 1
        qty = B.lot_size(exp); ds = str(day.date())
        atm = int(round(so / 50) * 50)
        pick = None
        for k in range(atm, atm + 3001, 50):
            b = get_bars(day, exp, k, yf)
            if b is None:
                continue
            o = b["open"][0]
            if o <= LO if LO > 1 else o < 1:
                break
            if o >= HI:
                continue
            h = b["high"][:5].max(); l = b["low"][:5].min()
            if h - o <= 0.05:
                pick = (k, b, o, h, l)
                break
        if pick is None:
            rows.append((ds, (exp - day).days, None, None, None, "no signal", np.nan, np.nan, 0, 0.0, 0.0, 0.0, ""))
            continue
        k, b, o, h, l = pick
        for (mode, name), tg in [(m_, t_) for m_ in ((0, "09:20 close"), (1, "break of low")) for t_ in TGTS]:
            rule = "stop/15:15" if tg == 0 else f"target {tg:g}R"
            ent, xit, ei, xi = B.sim(b["open"], b["high"], b["low"], b["close"], b["high"], b["low"], True,
                                     b["high"], b["low"], -1, 5, mode, -l, 0, h, h, float(tg), False, 0, B.NOX, B.SLIP)
            if ei < 0:
                rows.append((ds, (exp - day).days, k - atm, o, h, name + " - no fill", np.nan, np.nan, 0, 0.0, 0.0, 0.0, rule))
                continue
            pts = ent - xit
            cost = B.C.statutory_costs(ent, xit, qty, ds)["total"]
            why = "stop" if xit >= h else ("15:15" if xi >= B.T_EXIT else "other")
            rows.append((ds, (exp - day).days, k - atm, o, h, name, ent, xit, xi, pts, pts * qty - cost, cost, rule))
    dl.flush()
    t = pd.DataFrame(rows, columns=["date", "dte", "otm_pts", "open", "stop", "entry_mode", "entry", "exit",
                                    "exit_bar", "pts", "net", "cost", "exit_rule"])
    t.to_csv(OUT / f"ce50{TAG}_trades_{year}.csv", index=False)
    print(f"{year}: {days} days, {calls} API calls so far", flush=True)
    return t


if __name__ == "__main__":
    args = sys.argv[1:]
    if "--band" in args:
        i = args.index("--band"); LO, HI = float(args[i + 1]), float(args[i + 2])
        TAG = f"_{int(LO)}_{int(HI)}"; args = args[:i] + args[i + 3:]
    if "--expiry" in args:
        EXPIRY_ONLY = True; TAG += "_expiry"; args.remove("--expiry")
    if "--targets" in args:
        i = args.index("--targets"); j = i + 1
        while j < len(args) and not (args[j].isdigit() and len(args[j]) == 4):   # stop at a year
            j += 1
        TGTS = [float(x) for x in args[i + 1:j]]; TAG += "_tg"; args = args[:i] + args[j:]
    bd._ensure_client()
    try:
        for y in args:
            run(int(y))
    finally:
        dl.flush()
