"""Summarise results/paper_dip_second.json."""
import sys, json, os
sys.stdout.reconfigure(encoding="utf-8")
from pathlib import Path

R = [r for r in json.load(open(Path(__file__).parent / "results" / f"paper_dip_second{os.environ.get('DIP_TAG', '')}.json")) if "error" not in r]


def line(name, vals, n2=None, s2=None):
    w = sum(v > 0 for v in vals)
    extra = f"  | 2nd trades {n2:2d}, 2nd total {sum(s2):>9,.0f}, 2nd wins {sum(x > 0 for x in s2)}/{n2}" if n2 is not None else ""
    print(f"{name:34s} days {len(vals)} win {w} total {sum(vals):>10,.0f} worst {min(vals):>9,.0f} best {max(vals):>9,.0f}{extra}")


for dte in (None, 0, 1):
    S = [r for r in R if dte is None or r["dte"] == dte]
    print(f"\n===== {'ALL' if dte is None else f'DTE {dte}'} ({len(S)} days) =====")
    mo = [r["morning"]["net"] for r in S]
    print(f"morning exited early in profit on {sum(r['morning']['early_exit'] and r['morning']['net'] > 0 for r in S)} days")
    line("Morning only (now)", mo)
    for th in (20000, 30000, 40000, 50000):
        for var in ("std", "wide"):
            sec = [((r["second"].get(str(th)) or {}).get(var) or {}).get("net") for r in S]
            s2 = [x for x in sec if x is not None]
            line(f"+ 2nd at paper -{th//1000}k, {'stop 25k' if var == 'std' else 'stop profit+50k'}",
                 [m + (x or 0) for m, x in zip(mo, sec)], len(s2), s2)

print("\n===== days with a 2nd entry (trigger -30k) =====")
for r in R:
    s = r["second"].get("30000")
    if s:
        print(r["date"], "dte", r["dte"], f"morning {r['morning']['net']:>8,.0f} out {r['morning']['exit_at']}",
              f"2nd in {s['trigger_at']} std {s['std']['net']:>8,.0f} ({s['std']['exit_reason'][:22]})",
              f"wide {s['wide']['net']:>8,.0f} ({s['wide']['exit_reason'][:22]}) stop {s['wide']['stop']:,}")
