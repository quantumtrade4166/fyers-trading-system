"""Fill Breeze cache: NIFTY nearest-weekly ATM-150..ATM+150 (CE m=-1..3, PE m=-1..3) 1-min,
for every trading day in [start, end]. Skips contract-days already in the manifest.
    python backtesting/options_open_high_low/fill_data.py 2024-01-01 2026-12-11
"""
import sys
sys.stdout.reconfigure(encoding="utf-8"); sys.stderr.reconfigure(encoding="utf-8")
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]; sys.path.insert(0, str(ROOT))
import pandas as pd
from options.breeze.datasource import BreezeData
from options.breeze.downloader import Contract

start, end = sys.argv[1], sys.argv[2]
cal = pd.to_datetime(pd.read_csv(ROOT / "data/NSE_NIFTY_OPTIONS/expiry_calendar.csv").iloc[:, 0])
extra = pd.date_range("2026-11-24", "2027-01-31", freq="W-TUE")          # beyond calendar: Tuesdays
cal = sorted(set(cal) | set(extra))
idx = pd.read_parquet(ROOT / "data/BREEZE_OPTIONS/NIFTY/index_1min.parquet")
idx = idx[(idx.datetime >= start) & (idx.datetime <= pd.Timestamp(end) + pd.Timedelta(days=1))]
opens = idx.groupby(idx.datetime.dt.normalize()).open.first()

bd = BreezeData(interval="1minute", verbose=False)
dl = bd._dl
todo = []
for day, o in opens.items():
    exp = next(e for e in cal if e >= day)
    atm = int(round(o / 50) * 50)
    for right, ks in (("call", range(atm - 50, atm + 151, 50)), ("put", range(atm - 150, atm + 51, 50))):
        for k in ks:
            c = Contract(str(day.date()), str(exp.date()), k, right, "NIFTY", "NFO")
            if not dl.manifest.done(c.key("1minute")):
                todo.append(c)
print(f"{len(opens)} days, {len(todo)} contract-days to fetch", flush=True)
bd._ensure_client()
n_ok = n_empty = 0
for i, c in enumerate(todo, 1):
    status, raw, err = dl.fetch_contract(c)
    if status == "error":
        print(f"  ERROR {c}: {err}", flush=True)
        if "limit" in str(err).lower():
            break
        continue
    if raw:
        dl.buffer.extend(dl.normalise(raw, c)); n_ok += 1
    else:
        n_empty += 1
    dl.pending.append((c.key("1minute"), status, len(raw), err))
    if i % 150 == 0 or i == len(todo):
        dl.flush()
        print(f"  {i}/{len(todo)} ok={n_ok} empty={n_empty}", flush=True)
dl.flush()
print("done", n_ok, n_empty)
