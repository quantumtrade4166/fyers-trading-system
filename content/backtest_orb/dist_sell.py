"""Per-trade P&L distribution of the chosen ORB SELL version (30-min range, 30% stop, entries to 11:00, skip wide), Jun-2021 .. 8-Sep-2026."""
import sys; sys.stdout.reconfigure(encoding="utf-8")
import numpy as np, pandas as pd, matplotlib
matplotlib.use("Agg"); import matplotlib.pyplot as plt
from datetime import time
g = pd.read_csv("results/orb_sell_grid_daily.csv", parse_dates=["date"])
g = g[(g.orm == 30) & (pd.to_datetime(g.entry, format="%H:%M:%S").dt.time <= time(11)) & (g.or_pct <= 0.006)]
a = pd.DataFrame({"date": g.date, "rs": g.s30 * 65})
e = pd.read_csv("results/orb_extend_2026_daily.csv", parse_dates=["date"]); e = e[e.pnl_rs.notna()]
x = pd.concat([a, pd.DataFrame({"date": e.date, "rs": e.pnl_rs})]).sort_values("date").reset_index(drop=True)
x.to_csv("results/orb_sell_final_trades.csv", index=False)
r = x.rs.values; W, L = r[r > 0], r[r <= 0]
q = np.percentile(r, [5, 25, 50, 75, 95])
print(f"trades {len(r)}  total {r.sum():,.0f}  mean {r.mean():.0f}  win {100*len(W)/len(r):.1f}%")
print(f"avg win {W.mean():.0f}  avg loss {L.mean():.0f}  payoff {W.mean()/-L.mean():.2f}  PF {W.sum()/-L.sum():.2f}")
print("pct 5/25/50/75/95:", q.round(0)); print("best", r.max().round(0), "worst", r.min().round(0))
for lo, hi in [(-1e9,-2000),(-2000,-1000),(-1000,0),(0,1000),(1000,2000),(2000,4000),(4000,1e9)]:
    print(f"  {lo:>8.0f}..{hi:<8.0f} {100*((r>lo)&(r<=hi)).mean():5.1f}%")
s = pd.Series(r); streak = (s <= 0).astype(int); ls = (streak.groupby((streak != streak.shift()).cumsum()).cumsum()).max()
print("longest losing streak", ls)
print("by year:", x.groupby(x.date.dt.year).rs.sum().round(0).to_dict())

fig, ax = plt.subplots(figsize=(10, 5.6), dpi=150)
bins = np.arange(-4000, 10001, 500)
c = np.clip(r, bins[0], bins[-1] - 1)
n, b = np.histogram(c, bins=bins); pct = 100 * n / len(r)
cols = ["#ec4647" if b0 < 0 else "#257de0" for b0 in b[:-1]]
ax.bar(b[:-1] + 250, pct, width=500 - 30, color=cols, edgecolor="none")
ax.axvline(0, color="#666666", lw=1)
ax.axvline(r.mean(), color="#191919", lw=1, ls="--"); ax.text(r.mean() + 80, pct.max() * 0.97, f"average +₹{r.mean():.0f}", color="#191919", fontsize=9)
for s_ in ["top", "right"]: ax.spines[s_].set_visible(False)
for s_ in ["left", "bottom"]: ax.spines[s_].set_color("#cccccc")
ax.tick_params(colors="#666666", labelsize=9); ax.grid(axis="y", color="#eeeeee"); ax.set_axisbelow(True)
ax.set_xticks(np.arange(-4000, 10001, 2000)); ax.set_xticklabels([("−₹%dk" % (-v//1000) if v < 0 else "+₹%dk" % (v//1000)) if v else "0" for v in np.arange(-4000, 10001, 2000)])
ax.set_ylabel("% of trades", color="#666666"); ax.set_xlabel("P&L per trade, 1 lot (₹)", color="#666666")
ax.set_title(f"NIFTY ORB option selling: what one trade looks like ({len(r)} trades, Jun 2021 – Sep 2026)", loc="left", fontsize=12, color="#191919")
ax.text(0.99, 0.95, f"Losing trades {100*len(L)/len(r):.0f}%  ·  avg −₹{-L.mean():,.0f}\nWinning trades {100*len(W)/len(r):.0f}%  ·  avg +₹{W.mean():,.0f}\nWorst −₹{-r.min():,.0f}  ·  Best +₹{r.max():,.0f}\nEnds clipped at −₹4k / +₹10k",
        transform=ax.transAxes, ha="right", va="top", fontsize=9, color="#191919", linespacing=1.6)
fig.tight_layout(); fig.savefig("results/orb_sell_distribution.png", facecolor="white")
