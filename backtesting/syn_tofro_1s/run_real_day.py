"""Premium 14:45 grid on a REAL recorded day (cepe_imbalance/data/quotes). python -m backtesting.syn_tofro_1s.run_real_day NIFTY 2026-12-07 [entry] [exit]"""
import sys, json
sys.stdout.reconfigure(encoding="utf-8")
from pathlib import Path
from live_trading_options.cepe_imbalance import replay_syn as RS
import backtesting.options_pivot_intraday.costs as _costs
_costs.BROKERAGE_PER_ORDER = 0.0
_orig = RS.charges
def _extra(trades):
    by = {}
    for t in trades: by[t["symbol"]] = by.get(t["symbol"], 0) + 1
    return sum(max(0, n - 2) for n in by.values())
RS.charges = lambda trades, lot, date: _orig(trades, lot, date) - 20.0 * _extra(trades)
ROOT = Path(__file__).resolve().parents[2]
REAL = ROOT / "live_trading_options" / "cepe_imbalance" / "data" / "quotes"
idx, day = sys.argv[1], sys.argv[2]
entry = sys.argv[3] if len(sys.argv) > 3 else "14:45"; exit_ = sys.argv[4] if len(sys.argv) > 4 else "15:29"
P = {"buffer": 0, "strikes": 3, "entry_gap": 80, "exit_leg_below": 0.5, "lots": 10, "exit_time": exit_ + ":00"}
out = []
for g in (50, 100):
    for n in (0, 1, 2):
        r = RS.run_day(idx, day, lots=1, folder=REAL, rules="syn2", params={**P, "step": g, "strike_gap": g, "start_otm": n}, entry=entry, exit_=exit_)
        out.append({"gap": g, "otm": n, **{k: r.get(k) for k in ("entry_time", "adjustments", "gross", "charges", "net", "mtm_low", "mtm_low_at", "mtm_high", "errors", "last_error")}})
        print(out[-1], flush=True)
json.dump(out, open(Path(__file__).parent / "results" / f"real_{idx.lower()}_{day}_{entry.replace(':','')}.json", "w"), indent=1, default=str)
