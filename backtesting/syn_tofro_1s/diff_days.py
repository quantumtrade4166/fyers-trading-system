"""Run one day on Breeze-1s and on real ticks with the same settings; dump both adjustment lists."""
import sys, json
sys.stdout.reconfigure(encoding="utf-8")
from pathlib import Path
from live_trading_options.cepe_imbalance import replay_syn as RS
ROOT = Path(__file__).resolve().parents[2]
SRC = {"breeze": ROOT / "data" / "quotes_breeze", "real": ROOT / "live_trading_options" / "cepe_imbalance" / "data" / "quotes"}
rules, params, date = sys.argv[1], json.loads(sys.argv[2]), sys.argv[3]
for name, folder in SRC.items():
    tl = []
    r = RS.run_day("SENSEX", date, lots=1, folder=folder, rules=rules, params=params, timeline=tl)
    ev = [e for e in tl[-1]["events"] if e.get("event") == "adjust"]
    json.dump({"summary": {k: v for k, v in r.items() if k != "path"}, "events": ev, "trades": tl[-1]["trades"], "frames": tl[:-1]},
              open(Path(__file__).parent / "results" / f"diff_{date}_{name}.json", "w"), default=str)
    print("==", name, r["adjustments"], r["gross"])
    for e in ev:
        print(e.get("time"), e.get("action"))
