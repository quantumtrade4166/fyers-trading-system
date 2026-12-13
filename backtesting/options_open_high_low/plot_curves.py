"""Equity curves of every variant, one panel per family. Grey = each variant,
blue = best variant, black = median variant curve (per-day median across variants)."""
import sys
sys.stdout.reconfigure(encoding="utf-8")
from pathlib import Path
import numpy as np, pandas as pd, matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt, matplotlib.dates as mdates
OUT = Path(__file__).parent / "results"
YEAR = sys.argv[1] if len(sys.argv) > 1 else "2026"
K = ["fam", "m", "T", "tol", "mode", "var", "exit"]
NAMES = {"A": "A  option O=H → SELL it", "B": "B  option O=L → BUY it",
         "C": "C  option O=H → BUY opposite", "D": "D  option O=L → SELL opposite",
         "E1": "E1  spot O=H → SELL CE", "E2": "E2  spot O=H → BUY PE",
         "F1": "F1  spot O=L → SELL PE", "F2": "F2  spot O=L → BUY CE"}
tr = pd.read_pickle(OUT / f"trades_{YEAR}.pkl")
dates = pd.to_datetime(sorted(tr.date.unique()))
tr["cfg"] = tr[K].astype(str).agg("|".join, axis=1)
daily = tr.groupby(["cfg", "date"]).net.sum().unstack(fill_value=0)
daily.columns = pd.to_datetime(daily.columns)
eq = daily.reindex(columns=dates, fill_value=0).cumsum(axis=1)
fam = eq.index.str.split("|").str[0]
plt.rcParams.update({"font.family": "Segoe UI", "font.size": 9})
fig, axs = plt.subplots(2, 4, figsize=(20, 9), sharex=True, sharey=True)
for ax, f in zip(axs.flat, NAMES):
    e = eq[fam == f]
    for row in e.values:
        ax.plot(dates, row, color="#9c9c9c", lw=0.4, alpha=0.12)
    best = e.iloc[:, -1].idxmax()
    ax.plot(dates, e.median().values, color="#191919", lw=2, label="median variant")
    ax.plot(dates, e.loc[best].values, color="#257de0", lw=2, label="best variant")
    ax.axhline(0, color="#666666", lw=0.8)
    pos = (e.iloc[:, -1] > 0).mean() * 100
    ax.set_title(f"{NAMES[f]}\n{len(e)} variants · {pos:.0f}% end positive · best ₹{e.iloc[:, -1].max()/1e3:,.1f}k · median ₹{e.iloc[:, -1].median()/1e3:,.1f}k",
                 fontsize=9.5, loc="left", color="#191919")
    ax.grid(color="#e6e6e6", lw=0.6); ax.spines[["top", "right"]].set_visible(False)
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b"))
    ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"₹{v/1e3:,.0f}k"))
axs[0, 0].legend(loc="lower left", frameon=False)
fig.suptitle(f"Open=High / Open=Low on NIFTY options — equity curve of all {len(eq):,} variants, 1 lot, after charges  "
             f"({dates[0]:%d-%b} → {dates[-1]:%d-%b-%Y}, {len(dates)} days)", x=0.01, ha="left", fontsize=13, color="#191919")
fig.tight_layout(rect=(0, 0, 1, 0.95))
p = OUT / f"equity_all_variants_{YEAR}.png"; fig.savefig(p, dpi=130); print(p, len(eq))
