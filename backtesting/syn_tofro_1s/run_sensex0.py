"""SENSEX 0 DTE — Synthetic To-and-Fro on Breeze 1-second days (real rules via replay_syn) + check vs real ticks."""
import sys, json, time
sys.stdout.reconfigure(encoding="utf-8")
from pathlib import Path
from live_trading_options.cepe_imbalance import replay_syn as RS
ROOT = Path(__file__).resolve().parents[2]
BZ = ROOT / "data" / "quotes_breeze"
REAL = ROOT / "live_trading_options" / "cepe_imbalance" / "data" / "quotes"
# every downloaded SENSEX expiry day (0 DTE) that has been converted to .qrec
DAYS = sorted(p.parent.name for p in BZ.glob("*/SENSEX.qrec")
              if json.load(open(ROOT / "data" / "BREEZE_OPTIONS" / "SENSEX_1S" / p.parent.name / "meta.json"))["dte"] == 0)
# owner 3-Dec: Kotak charges NO brokerage -> statutory charges only (STT, exchange, SEBI, stamp, GST)
import backtesting.options_pivot_intraday.costs as _costs
_costs.BROKERAGE_PER_ORDER = 0.0
_orig = RS.charges
RS.charges = lambda trades, lot, date: _orig(trades, lot, date) - 20.0 * _extra_orders(trades)
def _extra_orders(trades):
    by = {}
    for t in trades:
        by[t["symbol"]] = by.get(t["symbol"], 0) + 1
    return sum(max(0, n - 2) for n in by.values())
rules = sys.argv[1] if len(sys.argv) > 1 else "syn"
params = json.loads(sys.argv[2]) if len(sys.argv) > 2 else None
tag = sys.argv[3] if len(sys.argv) > 3 else rules
out = []
for src, folder, days in (("breeze", BZ, DAYS), ("real", REAL, ["2026-11-19", "2026-11-26"])):
    for d in days:
        t = time.time()
        try:
            r = RS.run_day("SENSEX", d, lots=1, folder=folder, rules=rules, params=params, entry=(sys.argv[4] if len(sys.argv) > 4 else "09:20"), exit_=(sys.argv[5] if len(sys.argv) > 5 else "15:15"))
        except Exception as e:
            r = {"date": d, "error": repr(e)}
        r["src"] = src
        out.append(r)
        print(src, d, {k: r.get(k) for k in ("entry_time", "adjustments", "gross", "charges", "net", "mtm_low", "mtm_high", "error")},
              f"{time.time()-t:.0f}s", flush=True)
res = Path(__file__).parent / "results"; res.mkdir(exist_ok=True)
json.dump(out, open(res / f"sensex0_{tag}.json", "w"), indent=1, default=str)
