"""
HERO-ZERO backtest: buy cheap NIFTY options on EXPIRY DAY afternoon, hold for a big move.
Data: data/NSE_NIFTY_OPTIONS/{year}/ohlcv_1min.parquet (front-week, ATM+-10 strikes), expiry days only.

Grid (every combination):
  entry   : 12:30, 13:00, 13:30, 14:00, 14:30, 15:00
  budget  : pick the OTM strike nearest to ATM whose premium <= budget (Rs 2 / 5 / 10 / 20) ; also "ATM"
  side    : CE, PE, BOTH (CE+PE), TREND (CE if NIFTY above day's open else PE), FADE (opposite of TREND)
  exit    : HOLD (sell 15:29 close, or let expire if < Rs 0.50), or TARGET 3x / 5x / 10x (else hold)
No look-ahead: strike chosen on the close of the minute BEFORE entry; entry at the entry minute's open.
Costs per fill: slippage 0.05 + 1% of price; statutory charges; Rs 20 brokerage per order.
Expired-worthless options have no sell order (no exit charges). 1 lot = 65 qty.
In-sample 2021-2023, out-of-sample 2024-2026 (to 2026-05-20).
"""
import sys
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")
import os
from itertools import product
import numpy as np
import pandas as pd

ROOT = r"G:\fyers_data_pipeline"
DATA = os.path.join(ROOT, "data", "NSE_NIFTY_OPTIONS")
OUT = os.path.join(ROOT, "content", "backtest_herozero", "results")
os.makedirs(OUT, exist_ok=True)
LOT, BROK = 65, 20.0
T = lambda s: pd.Timestamp(s).time()
EXIT_T = T("15:29")

ENTRIES = ["12:30", "13:00", "13:30", "14:00", "14:30", "15:00"]
BUDGETS = [2, 5, 10, 20, "ATM"]
SIDES = ["CE", "PE", "BOTH", "TREND", "FADE"]
EXITS = ["HOLD", 3, 5, 10]


def slip(p):
    return 0.05 + 0.01 * p


def leg_cost_rs(buy_p, sell_p, expired):
    """Rupee costs for one lot round trip (buy fill at buy_p, sell fill at sell_p unless expired)."""
    b = buy_p * LOT
    c = 0.0003503 * b + 1e-6 * b + 0.00003 * b + BROK
    gst_base = BROK + 0.0003503 * b + 1e-6 * b
    if not expired:
        s = sell_p * LOT
        c += 0.001 * s + 0.0003503 * s + 1e-6 * s + BROK
        gst_base += BROK + 0.0003503 * s + 1e-6 * s
    return c + 0.18 * gst_base


exp = pd.to_datetime(pd.read_csv(os.path.join(DATA, "expiry_calendar.csv"))["expiry_date"]).dt.normalize()
EXP = set(exp)

frames = []
for y in range(2021, 2027):
    df = pd.read_parquet(os.path.join(DATA, str(y), "ohlcv_1min.parquet"),
                         columns=["datetime", "option_type", "strike_price", "open", "high", "low", "close", "spot"])
    df["d"] = df.datetime.dt.normalize()
    frames.append(df[df.d.isin(EXP)])
D = pd.concat(frames, ignore_index=True)
D["option_type"] = D.option_type.astype(str).map({"CALL": "CE", "PUT": "PE"})
D["t"] = D.datetime.dt.time
print("expiry days in data:", D.d.nunique(), D.d.min().date(), "->", D.d.max().date())

rows = []
for d, day in D.groupby("d", sort=True):
    spot = day.groupby("datetime").spot.first().sort_index()
    if len(spot) < 300:
        continue
    day_open = float(spot.iloc[0])
    by_k = {}
    for k, g in day.groupby(["option_type", "strike_price"]):
        g = g.sort_values("datetime").set_index("datetime")
        by_k[k] = g[~g.index.duplicated(keep="last")]
    spot = spot[~spot.index.duplicated(keep="last")]
    for et in ENTRIES:
        e_ts = d + pd.Timedelta(et + ":00")
        sel_ts = e_ts - pd.Timedelta(minutes=1)
        snap = day[day.datetime == sel_ts]
        if snap.empty or e_ts not in spot.index:
            continue
        s_now = float(spot.loc[sel_ts]) if sel_ts in spot.index else float(spot.loc[e_ts])
        trend = "CE" if s_now >= day_open else "PE"
        for bud in BUDGETS:
            pick = {}
            for ot in ("CE", "PE"):
                sn = snap[snap.option_type == ot]
                otm = sn[sn.strike_price > s_now] if ot == "CE" else sn[sn.strike_price < s_now]
                if bud == "ATM":
                    c = sn.iloc[(sn.strike_price - s_now).abs().argsort()[:1]]
                else:
                    c = otm[otm.close <= bud]
                    c = c.iloc[(c.strike_price - s_now).abs().argsort()[:1]]
                if len(c):
                    pick[ot] = int(c.strike_price.iloc[0])
            for ot, k in pick.items():
                bars = by_k.get((ot, k))
                if bars is None or e_ts not in bars.index:
                    continue
                path = bars.loc[e_ts:][lambda x: x.index.time <= EXIT_T]
                e_raw = float(bars.loc[e_ts].open)
                if e_raw <= 0:
                    continue
                e = e_raw + slip(e_raw)
                last = float(path.close.iloc[-1])
                if path.index[-1].time() < EXIT_T:  # strike left the ATM+-10 window: use intrinsic
                    s_end = float(spot[spot.index.time <= EXIT_T].iloc[-1])
                    last = max(0.0, s_end - k) if ot == "CE" else max(0.0, k - s_end)
                for ex in EXITS:
                    how = "HOLD"
                    xp = last
                    if ex != "HOLD":
                        tgt = e_raw * ex
                        hit = path[path.high >= tgt]
                        if len(hit):
                            xp, how = max(tgt, float(hit.open.iloc[0])), "TGT"
                    expired = how == "HOLD" and xp < 0.5
                    sell = 0.0 if expired else max(0.0, xp - slip(xp))
                    pnl = (sell - e) * LOT - leg_cost_rs(e, sell, expired)
                    rows.append((d, et, str(bud), ot, k, ex if ex == "HOLD" else f"{ex}x", trend, e_raw, xp, how, pnl))

R = pd.DataFrame(rows, columns=["date", "entry", "budget", "ot", "strike", "exit", "trend", "prem", "exit_px", "how", "pnl"])
R.to_parquet(os.path.join(OUT, "herozero_legs.parquet"), index=False)
print("legs:", len(R))


def trades_for(sub, side):
    if side in ("CE", "PE"):
        return sub[sub.ot == side].groupby("date").pnl.sum()
    if side == "BOTH":
        g = sub.groupby("date")
        return g.pnl.sum()[g.ot.nunique() == 2]
    want = sub.trend if side == "TREND" else sub.trend.map({"CE": "PE", "PE": "CE"})
    return sub[sub.ot == want].groupby("date").pnl.sum()


def stats(x):
    x = x.sort_index(); v = x.values
    if len(v) == 0:
        return None
    w, l = v[v > 0], v[v <= 0]; eq = np.cumsum(v)
    yr = x.groupby(x.index.year).sum()
    return dict(trades=len(v), total=v.sum(), win=100 * len(w) / len(v),
                avg_win=w.mean() if len(w) else 0, avg_loss=l.mean() if len(l) else 0, best=v.max(),
                pf=w.sum() / -l.sum() if l.sum() < 0 else np.inf,
                max_dd=(eq - np.maximum.accumulate(np.maximum(eq, 0))).min(),
                is_total=x[x.index.year <= 2023].sum(), oos_total=x[x.index.year >= 2024].sum(),
                yrs_pos=int((yr > 0).sum()), yrs=len(yr),
                top3_share=100 * np.sort(v)[-3:].sum() / v.sum() if v.sum() > 0 else np.nan,
                **{f"y{k}": round(val) for k, val in yr.items()})


out = []
for (et, bud, ex), sub in R.groupby(["entry", "budget", "exit"]):
    for side in SIDES:
        s = stats(trades_for(sub, side))
        if s:
            out.append(dict(entry=et, budget=bud, side=side, exit=ex, **s))
G = pd.DataFrame(out).sort_values("total", ascending=False)
G.to_csv(os.path.join(OUT, "herozero_grid.csv"), index=False)
pd.set_option("display.width", 250)
cols = ["entry", "budget", "side", "exit", "trades", "total", "win", "avg_win", "avg_loss", "best", "pf", "max_dd",
        "is_total", "oos_total", "yrs_pos", "top3_share"]
print(f"\nversions: {len(G)} | positive overall: {(G.total > 0).sum()} | positive IS AND OOS: {((G.is_total > 0) & (G.oos_total > 0)).sum()}")
print("\nTOP 25 by total:\n", G[cols].head(25).round(1).to_string(index=False))
print("\nBOTTOM 10:\n", G[cols].tail(10).round(1).to_string(index=False))
print("\nTypical hero-zero (Rs 5 budget, HOLD) by entry & side, total Rs:\n",
      G[(G.budget == "5") & (G.exit == "HOLD")].pivot(index="entry", columns="side", values="total").round(0).to_string())
