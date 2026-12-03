"""SENSEX 2-Dec-2026 Premium: real live MTM vs backtests with the live settings (before charges)."""
import sys, json, datetime as dt
sys.stdout.reconfigure(encoding="utf-8")
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates

S = sys.argv[1]
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
ts = lambda t: dt.datetime.fromtimestamp(t, IST).replace(tzinfo=None)

live = [json.loads(l) for l in open(f"{S}/live_hist.jsonl", encoding="utf-8")]
live = [x for x in live if ts(x["t"]).strftime("%H:%M:%S") >= "14:44:50" and ts(x["t"]).strftime("%H:%M:%S") <= "15:20:30"]

def tl(name):
    f = json.load(open(f"{S}/{name}", encoding="utf-8"))["frames"]
    return [ts(x["t"]) for x in f], [x["mtm"] for x in f]

plt.rcParams["font.family"] = "Inter" if "Inter" in {f.name for f in matplotlib.font_manager.fontManager.ttflist} else "DejaVu Sans"
fig, ax = plt.subplots(figsize=(13, 6.5), dpi=130)
lx, ly = [ts(x["t"]) for x in live], [x["mtm"] for x in live]
ax.plot(lx, ly, color="#d62728", lw=1.8, label=f"LIVE actual (7 lots; fault exit 14:52, re-entered OTM 1 14:53) → ₹{ly[-1]:,.0f}")
ax2x, ax2y = tl("b_tl.json")
ax.plot(ax2x, ax2y, color="#ff9f1c", lw=1.4, ls="--", label=f"Backtest: same + OTM 2→1 at 14:51:45 (no fault) → ₹{ax2y[-1]:,.0f}")
ax1x, ax1y = tl("a_tl.json")
ax.plot(ax1x, ax1y, color="#1f77b4", lw=1.6, label=f"Backtest: settings at 14:45 untouched (OTM 2) → ₹{ax1y[-1]:,.0f}")
ax.axhline(0, color="grey", lw=0.8)
for t, txt in [("14:51:45", "OTM 2→1 change"), ("14:52:48", "fault → all legs bought back"), ("14:53:04", "manual re-entry")]:
    x = dt.datetime.combine(lx[0].date(), dt.time.fromisoformat(t))
    ax.axvline(x, color="#999", lw=0.7, ls=":")
    ax.text(x, ax.get_ylim()[1] * 0.92, " " + txt, fontsize=8, color="#555", rotation=90, va="top")
ax.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"₹{v:,.0f}"))
ax.set_title("SENSEX Premium · Wed 2-Dec-2026 (expiry 3-Dec) · 7 lots × 3 strikes, 200 grid · entry 14:45, exit 15:20 · MTM before charges")
ax.legend(loc="lower left", fontsize=9)
ax.grid(alpha=0.25)
fig.tight_layout()
out = "G:/fyers_data_pipeline/backtesting/sensex_1202_live_vs_backtest.png"
fig.savefig(out)
print(out, "live last", ly[-1], "min", min(ly), "max", max(ly))
