"""
SELL the Hero-Zero options (cheap OTM NIFTY options on expiry day) with stop-losses.
Same selection as herozero_grid.py: strike chosen on the close of the minute before entry
(nearest-to-ATM OTM option with premium <= budget), sold at the entry minute's open.
Stop-loss on premium: NONE, 50% (premium reaches 1.5x), 100% (premium reaches 2x).
  Stop is checked on each 1-min bar's HIGH; fill = max(stop level, bar open) + slippage.
Otherwise held to 15:29 close; if < Rs 0.50 it is left to expire (no buy-back order).
Costs: slippage 0.05 + 1% per fill, statutory charges; brokerage reported both ways (Rs 0 and Rs 20/order).
BOTH = CE and PE sold together, each leg with its own stop. 1 lot = 65.
"""
import sys
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")
import os
import numpy as np
import pandas as pd

ROOT = r"G:\fyers_data_pipeline"
DATA = os.path.join(ROOT, "data", "NSE_NIFTY_OPTIONS")
OUT = os.path.join(ROOT, "content", "backtest_herozero", "results")
LOT = 65
T = lambda s: pd.Timestamp(s).time()
EXIT_T = T("15:29")
ENTRIES = ["12:30", "13:00", "13:30", "14:00", "14:30"]
BUDGETS = [5, 10, 20]
STOPS = {"NONE": None, "SL50": 1.5, "SL100": 2.0}


def slip(p):
    return 0.05 + 0.01 * p


def costs(sell_p, buy_p, expired, brok):
    s = sell_p * LOT
    c = 0.001 * s + 0.0003503 * s + 1e-6 * s + brok
    g = brok + 0.0003503 * s + 1e-6 * s
    if not expired:
        b = buy_p * LOT
        c += 0.0003503 * b + 1e-6 * b + 0.00003 * b + brok
        g += brok + 0.0003503 * b + 1e-6 * b
    return c + 0.18 * g


exp = pd.to_datetime(pd.read_csv(os.path.join(DATA, "expiry_calendar.csv"))["expiry_date"]).dt.normalize()
EXP = set(exp)
frames = []
for y in range(2021, 2027):
    df = pd.read_parquet(os.path.join(DATA, str(y), "ohlcv_1min.parquet"),
                         columns=["datetime", "option_type", "strike_price", "open", "high", "low", "close", "spot"])
    df["d"] = df.datetime.dt.normalize()
    frames.append(df[df.d.isin(EXP)])
D = pd.concat(frames, ignore_index=True).drop_duplicates(["datetime", "option_type", "strike_price"])
D["option_type"] = D.option_type.astype(str).map({"CALL": "CE", "PUT": "PE"})

rows = []
for d, day in D.groupby("d", sort=True):
    spot = day.groupby("datetime").spot.first().sort_index()
    if len(spot) < 300:
        continue
    by_k = {k: g.sort_values("datetime").set_index("datetime") for k, g in day.groupby(["option_type", "strike_price"])}
    for et in ENTRIES:
        e_ts = d + pd.Timedelta(et + ":00")
        sel_ts = e_ts - pd.Timedelta(minutes=1)
        snap = day[day.datetime == sel_ts]
        if snap.empty or sel_ts not in spot.index:
            continue
        s_now = float(spot.loc[sel_ts])
        for bud in BUDGETS:
            for ot in ("CE", "PE"):
                sn = snap[snap.option_type == ot]
                otm = sn[sn.strike_price > s_now] if ot == "CE" else sn[sn.strike_price < s_now]
                c = otm[otm.close <= bud]
                if c.empty:
                    continue
                k = int(c.iloc[(c.strike_price - s_now).abs().argsort()[:1]].strike_price.iloc[0])
                bars = by_k.get((ot, k))
                if bars is None or e_ts not in bars.index:
                    continue
                path = bars.loc[e_ts:]
                path = path[path.index.time <= EXIT_T]
                e_raw = float(bars.loc[e_ts].open)
                if e_raw <= 0.05:
                    continue
                last = float(path.close.iloc[-1])
                if path.index[-1].time() < EXIT_T:
                    s_end = float(spot[spot.index.time <= EXIT_T].iloc[-1])
                    last = max(0.0, s_end - k) if ot == "CE" else max(0.0, k - s_end)
                s_in = e_raw - slip(e_raw)
                for sname, mult in STOPS.items():
                    how, xp = "HOLD", last
                    if mult is not None:
                        lvl = e_raw * mult
                        hit = path[path.high >= lvl]
                        if len(hit):
                            xp, how = max(lvl, float(hit.open.iloc[0])), "SL"
                    expired = how == "HOLD" and xp < 0.5
                    buy = 0.0 if expired else xp + slip(xp)
                    gross = (s_in - buy) * LOT
                    rows.append((d, et, bud, ot, sname, e_raw, xp, how,
                                 gross - costs(s_in, buy, expired, 0.0), gross - costs(s_in, buy, expired, 20.0)))

R = pd.DataFrame(rows, columns=["date", "entry", "budget", "ot", "stop", "prem", "exit_px", "how", "pnl0", "pnl20"])
R.to_parquet(os.path.join(OUT, "herozero_sell_sl_legs.parquet"), index=False)


def series(sub, side, col):
    if side in ("CE", "PE"):
        return sub[sub.ot == side].groupby("date")[col].sum()
    g = sub.groupby("date")
    return g[col].sum()[g.ot.nunique() == 2]


out = []
for (et, bud, st), sub in R.groupby(["entry", "budget", "stop"]):
    for side in ("CE", "PE", "BOTH"):
        x = series(sub, side, "pnl0").sort_index()
        x20 = series(sub, side, "pnl20")
        v = x.values; eq = np.cumsum(v); yr = x.groupby(x.index.year).sum()
        legs = sub if side == "BOTH" else sub[sub.ot == side]
        out.append(dict(entry=et, budget=bud, side=side, stop=st, n=len(v), total=v.sum(), total_brok=x20.sum(),
                        win=100 * (v > 0).mean(), avg_win=v[v > 0].mean(), avg_loss=v[v <= 0].mean(),
                        worst=v.min(), maxdd=(eq - np.maximum.accumulate(np.maximum(eq, 0))).min(),
                        sl_hit=100 * (legs.how == "SL").mean(),
                        IS=x[x.index.year <= 2023].sum(), OOS=x[x.index.year >= 2024].sum(),
                        yrs_pos=f"{(yr > 0).sum()}/{len(yr)}", **{f"y{k % 100}": round(val) for k, val in yr.items()}))
G = pd.DataFrame(out)
G.to_csv(os.path.join(OUT, "herozero_sell_sl_grid.csv"), index=False)
pd.set_option("display.width", 280)
print("versions:", len(G))
for st in STOPS:
    g = G[G.stop == st]
    print(f"{st:6s} positive {(g.total > 0).sum()}/{len(g)} | both halves {((g.IS > 0) & (g.OOS > 0)).sum()} | 6/6 years {(g.yrs_pos == '6/6').sum()}"
          f" | median total {g.total.median():,.0f} | median worst day {g.worst.median():,.0f}")
cols = ["entry", "budget", "side", "stop", "total", "total_brok", "win", "avg_win", "avg_loss", "worst", "maxdd", "sl_hit", "IS", "OOS", "yrs_pos",
        "y21", "y22", "y23", "y24", "y25", "y26"]
print("\nTOP 20 (no brokerage):\n", G.sort_values("total", ascending=False)[cols].head(20).round(0).to_string(index=False))
print("\nSide by side, 14:00 entries:\n", G[G.entry == "14:00"].sort_values(["budget", "side", "stop"])[cols].round(0).to_string(index=False))
