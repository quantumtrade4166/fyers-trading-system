"""Equity curve: sell CE < Rs50 with O=H (5-min), 1 lot, after charges, Jan-2025 -> Dec-2026."""
import sys
sys.stdout.reconfigure(encoding="utf-8")
from pathlib import Path
import pandas as pd, matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt, matplotlib.dates as mdates
R = Path(__file__).parent / "results"
t = pd.concat([pd.read_csv(R / f"ce50_trades_{y}.csv") for y in (2025, 2026)])
days = pd.to_datetime(sorted(t.date.unique()))
plt.rcParams.update({"font.family": "Segoe UI", "font.size": 10})
fig, ax = plt.subplots(figsize=(13, 6))
series = [("09:20 close", "all days", "#257de0", "-"), ("break of low", "all days", "#f47230", "-"),
          ("09:20 close", "expiry days only", "#257de0", ":"), ("break of low", "expiry days only", "#f47230", ":")]
for mode, sub, col, ls in series:
    x = t[t.entry_mode == mode]
    if sub != "all days":
        x = x[x.dte == 0]
    eq = x.groupby(pd.to_datetime(x.date)).net.sum().reindex(days, fill_value=0).cumsum()
    ax.plot(eq.index, eq.values, color=col, ls=ls, lw=2, label=f"{mode} · {sub}  (₹{eq.iloc[-1]:,.0f})")
ax.axhline(0, color="#666666", lw=0.8)
ax.axvline(pd.Timestamp("2026-01-01"), color="#bbbbbb", lw=0.8)
ax.grid(color="#e6e6e6", lw=0.6); ax.spines[["top", "right"]].set_visible(False)
ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %y"))
ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"₹{v/1e3:,.0f}k"))
ax.legend(frameon=False, loc="lower left")
ax.set_title("Sell the call under ₹50 that opens at its high (5-min) — 1 lot, stop at candle high, exit 15:15, after charges\n"
             "NIFTY weekly, 1-Jan-2025 → 11-Dec-2026", loc="left", color="#191919")
fig.tight_layout(); p = R / "ce50_equity.png"; fig.savefig(p, dpi=130); print(p)
