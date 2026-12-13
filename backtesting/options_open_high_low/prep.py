"""Prepare per-day NIFTY option bars for the Open=High / Open=Low study.

For every trading day: nearest expiry (expiry >= day), ATM from NIFTY spot 09:15 open,
contracts CE/PE at moneyness m in -1..3 (m>0 = OTM, step 50), 1-min bars 09:15-15:29
aligned to a 375-minute grid (missing minutes forward-filled; bars before first trade = NaN).
Output: results/prep_{year}.pkl  -> list of day dicts.
"""
import sys, pickle
sys.stdout.reconfigure(encoding="utf-8"); sys.stderr.reconfigure(encoding="utf-8")
import numpy as np, pandas as pd
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).parent / "results"
MONEY = [-1, 0, 1, 2, 3]
GRID = pd.date_range("2000-01-01 09:15", "2000-01-01 15:29", freq="1min").time


def prep(year):
    d = pd.read_parquet(ROOT / f"data/BREEZE_OPTIONS/NIFTY/{year}/ohlcv_1minute.parquet",
                        columns=["datetime", "expiry", "strike_price", "option_type",
                                 "open", "high", "low", "close", "volume"])
    idx = pd.read_parquet(ROOT / "data/BREEZE_OPTIONS/NIFTY/index_1min.parquet")
    idx = idx[idx.datetime.dt.year == year]
    idx["day"] = idx.datetime.dt.normalize()
    d["day"] = d.datetime.dt.normalize()
    d = d[d.expiry >= d.day]
    cal = pd.to_datetime(pd.read_csv(ROOT / "data/NSE_NIFTY_OPTIONS/expiry_calendar.csv").iloc[:, 0])
    cal = sorted(set(cal) | set(pd.date_range("2026-11-24", "2027-01-31", freq="W-TUE")))
    days = []
    for day, g in d.groupby("day"):
        sp = idx[idx.day == day].set_index(idx[idx.day == day].datetime.dt.time)
        sp = sp[~sp.index.duplicated()].reindex(GRID)
        if sp.open.isna().iloc[0] or sp.close.notna().sum() < 300:
            continue
        exp = next(e for e in cal if e >= day)
        g = g[g.expiry == exp]
        atm = int(round(sp.open.iloc[0] / 50) * 50)
        con = {}
        for typ, sign in (("CALL", 1), ("PUT", -1)):
            for m in MONEY:
                k = atm + sign * 50 * m
                c = g[(g.option_type == typ) & (g.strike_price == k)]
                if len(c) < 200:
                    continue
                c = c.set_index(c.datetime.dt.time)
                c = c[~c.index.duplicated()].reindex(GRID)
                if np.isnan(c.open.iloc[0]):
                    continue                      # need a 09:15 print to judge the opening candle
                cl = c.close.ffill()
                for col in ("open", "high", "low"):
                    c[col] = c[col].fillna(cl)
                c["close"] = cl
                c["volume"] = c.volume.fillna(0)
                con[("CE" if typ == "CALL" else "PE", m)] = dict(
                    strike=k, o=c.open.values, h=c.high.values, l=c.low.values,
                    c=c.close.values, v=c.volume.values)
        if len(con) < 4:
            continue
        days.append(dict(day=day, expiry=exp, dte=(exp - day).days, atm=atm,
                         spot=dict(o=sp.open.ffill().values, h=sp.high.ffill().values,
                                   l=sp.low.ffill().values, c=sp.close.ffill().values),
                         con=con))
    pickle.dump(days, open(OUT / f"prep_{year}.pkl", "wb"))
    n = np.mean([len(x["con"]) for x in days])
    print(f"{year}: {len(days)} days, avg {n:.1f}/10 contracts, "
          f"{days[0]['day'].date()} -> {days[-1]['day'].date()}")


if __name__ == "__main__":
    for y in sys.argv[1:] or [2026, 2025]:
        prep(int(y))
