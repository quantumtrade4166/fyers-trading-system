"""
Public "9:20 short straddle" on NIFTY weekly options — backtest for Instagram content.

Public rules (the widely shared version):
  - 09:20  sell the ATM call + ATM put of the current weekly expiry (1 lot each)
  - Stop loss 25% on EACH leg separately (leg premium rises 25% above its entry -> buy back that leg)
  - Whatever is still open is closed at 15:15
Costs: slippage 0.5 pt per fill + Indian statutory charges + Rs20/order brokerage.

Data: data/NSE_NIFTY_OPTIONS/{year}/ohlcv_1min.parquet (front-week chain, ATM±10)
Window: 2021-06-01 .. 2026-05-20 (≈5 years). December of 2022+ is missing in the source.
"""
import sys
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

from pathlib import Path
import numpy as np
import pandas as pd

ROOT = Path(r"G:\fyers_data_pipeline")
DATA = ROOT / "data" / "NSE_NIFTY_OPTIONS"
OUT = Path(__file__).parent / "results"
OUT.mkdir(exist_ok=True)

START, END = pd.Timestamp("2021-06-01"), pd.Timestamp("2026-05-20 23:59")
ENTRY_T = pd.Timestamp("09:20").time()
EXIT_T = pd.Timestamp("15:15").time()
SL_PCT = 0.25
SLIP = 0.5            # points per fill
LOT = 65              # NIFTY lot size today (qty); used for rupee charges and ₹-per-lot figures
BROKERAGE = 20.0      # Rs per order


def charges_points(sell_prem, buy_prem):
    """Approx statutory + brokerage for one leg round trip, in NIFTY points (per unit)."""
    sell_to, buy_to = sell_prem * LOT, buy_prem * LOT
    stt = 0.001 * sell_to                      # 0.1% on sell premium (current rate, conservative for older years)
    exch = 0.0003503 * (sell_to + buy_to)      # NSE txn charge
    sebi = 10e-7 * (sell_to + buy_to)
    stamp = 0.00003 * buy_to
    brok = 2 * BROKERAGE
    gst = 0.18 * (brok + exch + sebi)
    return (stt + exch + sebi + stamp + brok + gst) / LOT


def load():
    frames = []
    for y in range(START.year, END.year + 1):
        df = pd.read_parquet(DATA / str(y) / "ohlcv_1min.parquet",
                             columns=["datetime", "strike_label", "option_type", "open", "high", "close", "strike_price", "spot"])
        frames.append(df[(df.datetime >= START) & (df.datetime <= END)])
    df = pd.concat(frames, ignore_index=True)
    df["strike_label"] = df["strike_label"].astype(str)
    df["option_type"] = df["option_type"].astype(str)
    df["d"] = df.datetime.dt.normalize()
    return df


def main():
    df = load()
    exp = pd.to_datetime(pd.read_csv(DATA / "expiry_calendar.csv")["expiry_date"]).sort_values().values
    rows, offgrid = [], 0
    for d, day in df.groupby("d", sort=True):
        t = day.datetime.dt.time
        ent = day[(t == ENTRY_T) & (day.strike_label == "ATM")]
        if set(ent.option_type) != {"CALL", "PUT"}:
            continue
        strike = int(ent.strike_price.iloc[0])
        spot0 = float(ent.spot.iloc[0])
        after = day[(t > ENTRY_T) & (t <= EXIT_T) & (day.strike_price == strike)]
        legs = {}
        for ot in ("CALL", "PUT"):
            e = float(ent[ent.option_type == ot].open.iloc[0])
            path = after[after.option_type == ot].sort_values("datetime")
            sl = e * (1 + SL_PCT)
            hit = path[path.high >= sl]
            if len(hit):
                ex, how, ext = max(sl, float(hit.open.iloc[0])), "SL", hit.datetime.iloc[0]  # gap above SL fills at open
            else:
                last = path[path.datetime.dt.time == EXIT_T]
                if not len(last):
                    last = path.tail(1)
                if not len(last) or last.datetime.iloc[0].time() < pd.Timestamp("15:00").time():
                    offgrid += 1   # strike left the ±10 grid: use intrinsic at the 15:15 spot
                    sp = float(day[day.datetime.dt.time <= EXIT_T].spot.iloc[-1])
                    ex = max(0.0, sp - strike) if ot == "CALL" else max(0.0, strike - sp)
                else:
                    ex = float(last.close.iloc[0])
                how, ext = "EOD", None
            pnl = (e - SLIP) - (ex + SLIP) - charges_points(e, ex)
            legs[ot] = dict(entry=e, exit=ex, how=how, pnl=pnl)
        nxt = exp[exp >= np.datetime64(d)]
        dte = int((pd.Timestamp(nxt[0]) - d).days) if len(nxt) else np.nan
        rows.append(dict(date=d.date(), weekday=d.day_name(), dte=dte, strike=strike, spot=spot0,
                         ce_entry=legs["CALL"]["entry"], pe_entry=legs["PUT"]["entry"],
                         ce_exit=legs["CALL"]["exit"], pe_exit=legs["PUT"]["exit"],
                         ce_how=legs["CALL"]["how"], pe_how=legs["PUT"]["how"],
                         premium=legs["CALL"]["entry"] + legs["PUT"]["entry"],
                         pnl_pts=legs["CALL"]["pnl"] + legs["PUT"]["pnl"]))
    r = pd.DataFrame(rows)
    r["date"] = pd.to_datetime(r["date"])
    r["expiry_day"] = r["dte"] == 0
    r["both_sl"] = (r.ce_how == "SL") & (r.pe_how == "SL")
    r["equity_pts"] = r.pnl_pts.cumsum()
    r.to_csv(OUT / "straddle_920_daily.csv", index=False)

    def stats(x):
        wins, losses = x[x > 0], x[x <= 0]
        eq = x.cumsum()
        dd = (eq - eq.cummax()).min()
        return pd.Series(dict(days=len(x), total_pts=x.sum(), avg_pts=x.mean(), win_rate=100 * (x > 0).mean(),
                              avg_win=wins.mean(), avg_loss=losses.mean(),
                              profit_factor=wins.sum() / -losses.sum() if losses.sum() < 0 else np.inf,
                              max_dd_pts=dd, best=x.max(), worst=x.min()))

    overall = stats(r.pnl_pts)
    by_year = r.groupby(r.date.dt.year).pnl_pts.apply(stats).unstack()
    by_wd = r.groupby("weekday").pnl_pts.apply(stats).unstack()
    r["dte_b"] = r.dte.clip(upper=6)
    by_dte = r.groupby("dte_b").pnl_pts.apply(stats).unstack()
    print("OVERALL\n", overall.round(2).to_string())
    print("\nSL hit: CE %.1f%%  PE %.1f%%  both %.1f%%" % (100 * (r.ce_how == "SL").mean(), 100 * (r.pe_how == "SL").mean(), 100 * r.both_sl.mean()))
    print("avg premium collected %.1f pts | off-grid legs %d" % (r.premium.mean(), offgrid))
    print("\nBY YEAR\n", by_year.round(1).to_string())
    print("\nBY WEEKDAY\n", by_wd.round(1).to_string())
    print("\nBY DTE\n", by_dte.round(1).to_string())
    with open(OUT / "straddle_920_summary.txt", "w", encoding="utf-8") as f:
        f.write("OVERALL\n" + overall.round(2).to_string() + "\n\nBY YEAR\n" + by_year.round(1).to_string()
                + "\n\nBY WEEKDAY\n" + by_wd.round(1).to_string() + "\n\nBY DTE\n" + by_dte.round(1).to_string() + "\n")
    print("\nfirst/last day:", r.date.min().date(), r.date.max().date())


if __name__ == "__main__":
    main()
