import sys, json
from pathlib import Path
sys.stdout.reconfigure(encoding="utf-8")
pre = sys.argv[1]
R = Path(__file__).parent / "results"
rows = []
for f in sorted(R.glob(f"{pre}_*.json")):
    d = [r for r in json.load(open(f)) if not r.get("error")]
    err = sum(1 for r in json.load(open(f)) if r.get("error"))
    n = [r["net"] for r in d]
    if not n: continue
    rows.append((f.stem[len(pre)+1:], sum(n)/1e3, sum(x > 0 for x in n), len(n), min(n)/1e3, max(n)/1e3, min(r.get("mtm_low") or 0 for r in d)/1e3, err))
rows.sort(key=lambda r: -r[1])
print(f"{'setup':24} {'total k':>8} {'win':>6} {'worst':>7} {'best':>7} {'worst intra':>11} err")
for r in rows:
    print(f"{r[0]:24} {r[1]:8.1f} {r[2]:3}/{r[3]:<2} {r[4]:7.1f} {r[5]:7.1f} {r[6]:11.1f} {r[7]}")
