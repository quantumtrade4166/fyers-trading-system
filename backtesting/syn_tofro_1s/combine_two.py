"""Owner 8-Dec: morning book 09:15:02 (25k stop / 25k target, closed 14:44:30 if neither hit) + afternoon book 14:45 (same, closed 15:29)."""
import json, sys
sys.stdout.reconfigure(encoding="utf-8")
from pathlib import Path
R = Path(__file__).parent / "results"
detail = sys.argv[1] if len(sys.argv) > 1 else "g100_otm0"
def why(r):
    if r["net"] + r["charges"] >= 24000: return "target"
    if r["net"] + r["charges"] <= -24000: return "stop"
    return "time"
for g in (100, 50):
    for n in (0, 1, 2):
        am = {r["date"]: r for r in json.load(open(R / f"nifty1_two_am_g{g}_otm{n}.json")) if not r.get("error")}
        pm = {r["date"]: r for r in json.load(open(R / f"nifty1_two_pm_g{g}_otm{n}.json")) if not r.get("error")}
        for lab, f in (("before auction", lambda d: d < "2026-08-03"), ("after auction", lambda d: d >= "2026-08-03")):
            days = sorted(d for d in am if d in pm and f(d))
            tot = [am[d]["net"] + pm[d]["net"] for d in days]
            print(f"g{g} otm{n} {lab:15} {len(days)}d  AM {sum(am[d]['net'] for d in days)/1e3:7.1f}k  PM {sum(pm[d]['net'] for d in days)/1e3:7.1f}k"
                  f"  TOTAL {sum(tot)/1e3:7.1f}k  win {sum(x > 0 for x in tot)}/{len(days)}  worst {min(tot)/1e3:6.1f}k  best {max(tot)/1e3:6.1f}k")
        if f"g{g}_otm{n}" == detail:
            for d in sorted(am):
                if d in pm:
                    a, p = am[d], pm[d]
                    print(f"   {d}  AM {a['net']/1e3:6.1f}k ({why(a)})  PM {p['net']/1e3:6.1f}k ({why(p)})  day {(a['net']+p['net'])/1e3:6.1f}k")
