"""Summarise results/paper_dip_entry.json (see paper_dip_entry.py)."""
import sys, json
sys.stdout.reconfigure(encoding="utf-8")
from pathlib import Path

R = [r for r in json.load(open(Path(__file__).parent / "results" / "paper_dip_entry.json")) if "error" not in r]


def stats(vals):
    if not vals:
        return "n=0"
    w = sum(v > 0 for v in vals)
    return (f"n={len(vals):2d} win {w}/{len(vals)} ({100*w/len(vals):.0f}%)  total {sum(vals):>10,.0f}  avg {sum(vals)/len(vals):>8,.0f}"
            f"  worst {min(vals):>9,.0f}  best {max(vals):>9,.0f}")


def lv(r, th):
    x = r.get("live", {}).get(str(th))
    return x["net"] if x else None


for dte in (None, 0, 1):
    S = [r for r in R if dte is None or r["dte"] == dte]
    print(f"\n===== {'ALL DAYS' if dte is None else f'DTE {dte}'}  ({len(S)} days) =====")
    print("Paper book (10 lots, no stop)    ", stats([r["paper"]["net"] for r in S]))
    print("Live always-on 09:15 (5 lots)    ", stats([r["base"]["net"] for r in S]))
    for th in (20000, 30000, 40000, 50000):
        hit = [r for r in S if lv(r, th) is not None]
        rec = sum(r["paper"]["net"] > -th for r in hit)
        print(f"Live after paper -{th//1000}k (5 lots)    ", stats([lv(r, th) for r in hit]),
              f"| paper closed better than -{th//1000}k on {rec}/{len(hit)}")
    print("-- sizing, 15 lots max, every day counted (0 = no trade) --")
    A = [3 * (lv(r, 30000) or 0) for r in S]
    B = [3 * (lv(r, 40000) or 0) for r in S]
    C = [(lv(r, 30000) or 0) + (lv(r, 40000) or 0) + (lv(r, 50000) or 0) for r in S]
    D = [3 * r["base"]["net"] for r in S]
    for name, v in (("Full 15 at -30k", A), ("Full 15 at -40k", B), ("Tiers 5/5/5 at -30/-40/-50k", C), ("Always-on 15 at 09:15", D)):
        t = [x for x in v if x]
        print(f"{name:30s} trades {len(t):2d}  total {sum(v):>10,.0f}  worst day {min(v):>9,.0f}  best {max(v):>9,.0f}")

print("\n===== per day =====")
for r in R:
    h = r["paper"]["hits"]
    print(r["date"], "dte", r["dte"], f"paper {r['paper']['net']:>9,.0f} low {r['paper']['mtm_low']:>9,.0f}@{r['paper']['mtm_low_at']}",
          f"base {r['base']['net']:>8,.0f}", " ".join(f"-{th//1000}k@{(r['live'].get(str(th)) or {}).get('trigger_at','-')[:5]}:{lv(r, th) if lv(r, th) is not None else '-'}"
                                                     for th in (20000, 30000, 40000, 50000)))
