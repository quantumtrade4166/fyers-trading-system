"""10 lots, Rs 25k stop / 25k target, 09:15:02 entry every day (owner 15-Dec). With and without the 20k/50% lock."""
import sys, json
sys.stdout.reconfigure(encoding="utf-8")
from concurrent.futures import ProcessPoolExecutor
from backtesting.syn_tofro_1s import paper_dip_second as P

V = {"s25t25": dict(P.LIVE, lots=10, mtm_stop=25000, profit_target=25000, lock_start=0, keep_pct=0),
     "s25t50": dict(P.LIVE, lots=10, mtm_stop=25000, profit_target=50000, lock_start=0, keep_pct=0),
     "s50t50": dict(P.LIVE, lots=10, mtm_stop=50000, profit_target=50000, lock_start=0, keep_pct=0)}

def day(d):
    RS = P._setup()
    out = {"date": d, "dte": json.load(open(P.META / d / "meta.json"))["dte"]}
    for k, p in V.items():
        r = P.run(RS, d, p, "09:15:02")
        out[k] = {"net": r["net"], "why": r["exit_reason"], "at": r["exit_at"]}
    return out

if __name__ == "__main__":
    days = sorted(p.parent.name for p in P.BZ.glob("*/NIFTY.qrec") if p.parent.name <= P.LAST_DAY and (P.META / p.parent.name / "meta.json").exists())
    with ProcessPoolExecutor(10) as ex:
        R = list(ex.map(day, days))
    json.dump(R, open(P.Path(__file__).parent / "results" / "flat_10L_stops.json", "w"), indent=1)
    for k in V:
        for dte in (None, 0, 1):
            v = [r[k]["net"] for r in R if dte is None or r["dte"] == dte]
            tg = sum("profit target" in (r[k]["why"] or "") for r in R if dte is None or r["dte"] == dte)
            sl = sum("stop loss" in (r[k]["why"] or "") for r in R if dte is None or r["dte"] == dte)
            print(f"{k:6s} {'ALL' if dte is None else f'DTE{dte}':4s} days {len(v)} win {sum(x>0 for x in v)} total {sum(v):>10,.0f} avg {sum(v)/len(v):>8,.0f} worst {min(v):>9,.0f} best {max(v):>9,.0f}  target hit {tg} stop hit {sl}")
