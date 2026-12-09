import sys; sys.stdout.reconfigure(encoding="utf-8")
import numpy as np, pandas as pd, matplotlib
matplotlib.use("Agg"); import matplotlib.pyplot as plt
x = pd.read_csv("results/orb_sell_final_trades.csv"); w = x.rs[x.rs > 0].values
q = np.percentile(w, [10, 25, 50, 75, 90])
print(len(w), "mean", w.mean().round(0), "median", q[2].round(0), "pcts", q.round(0), "max", w.max().round(0))
for lo, hi in [(0,1000),(1000,2000),(2000,3000),(3000,4000),(4000,6000),(6000,1e9)]:
    print(f"{lo:>5.0f}-{hi:<6.0f} {100*((w>lo)&(w<=hi)).mean():5.1f}%  of winners")
fig, ax = plt.subplots(figsize=(10, 5.6), dpi=150)
bins = np.arange(0, 9001, 500); n, b = np.histogram(w, bins=bins); pct = 100 * n / len(w)
ax.bar(b[:-1] + 250, pct, width=470, color="#257de0")
for xi, p in zip(b[:-1] + 250, pct):
    if p >= 1: ax.text(xi, p + 0.3, f"{p:.0f}%", ha="center", fontsize=8, color="#666666")
ax.set_ylim(0, pct.max() * 1.12)
ax.text(0.99, 0.95, f"Average win +₹{w.mean():,.0f}  ·  Median +₹{q[2]:,.0f}\nHalf of all wins: +₹{q[1]:,.0f} to +₹{q[3]:,.0f}\nBiggest win +₹{w.max():,.0f}",
        transform=ax.transAxes, ha="right", va="top", fontsize=9, color="#191919", linespacing=1.6)
for s in ["top", "right"]: ax.spines[s].set_visible(False)
for s in ["left", "bottom"]: ax.spines[s].set_color("#cccccc")
ax.tick_params(colors="#666666", labelsize=9); ax.grid(axis="y", color="#eeeeee"); ax.set_axisbelow(True)
ax.set_xticks(np.arange(0, 9001, 1000)); ax.set_xticklabels(["0"] + [f"+₹{v//1000}k" for v in range(1000, 9001, 1000)])
ax.set_ylabel("% of winning trades", color="#666666"); ax.set_xlabel("Profit per winning trade, 1 lot (₹)", color="#666666")
ax.set_title(f"NIFTY ORB option selling: winning trades only ({len(w)} of {len(x)} trades)", loc="left", fontsize=12, color="#191919")
fig.tight_layout(); fig.savefig("results/orb_sell_winners_distribution.png", facecolor="white")
