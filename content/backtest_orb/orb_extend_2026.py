"""
Extend the chosen ORB SELL version past the local options file (ends 2026-05-20) using Breeze 1-min option bars.
Version: 30-min range (09:15-09:44), first 5-min close beyond it, entries until 11:00, skip wide days (>0.6%),
sell ATM option on the opposite side, stop = premium +30%, else exit 15:15. Same costs as orb_nifty.py.
Window: 2026-05-21 .. 2026-09-08 (keeps data >= 3 months old).
Usage: orb_extend_2026.py [--dry]
"""
import sys
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")
sys.path.insert(0, r"G:\fyers_data_pipeline")
import os
os.chdir(r"G:\fyers_data_pipeline")
from pathlib import Path
import numpy as np
import pandas as pd
from options.breeze.datasource import BreezeData
from content.backtest_orb.orb_nifty import charges_points, SLIP, LOT

T = lambda s: pd.Timestamp(s).time()
OR_END, CUT, EXIT_T, STOP, WIDE = T("09:44"), T("11:00"), T("15:15"), 0.30, 0.006
A, B = pd.Timestamp("2026-05-21"), pd.Timestamp("2026-09-08 23:59")
OUT = Path(r"G:\fyers_data_pipeline\content\backtest_orb\results")
DRY = "--dry" in sys.argv

IX = pd.read_parquet("data/BREEZE_OPTIONS/NIFTY/index_1min.parquet").set_index("datetime").sort_index()
IX = IX[~IX.index.duplicated(keep="last")]
IX = IX[(IX.index >= A) & (IX.index <= B)]
exp = pd.to_datetime(pd.read_csv("data/NSE_NIFTY_OPTIONS/expiry_calendar.csv")["expiry_date"]).sort_values().values
bd = BreezeData(interval="1minute", dry_run=DRY, verbose=True)

rows = []
for d, ix in IX.groupby(IX.index.normalize()):
    op = ix[ix.index.time <= OR_END]
    if len(op) < 25:
        continue
    hi, lo, o = float(op.high.max()), float(op.low.min()), float(op.open.iloc[0])
    wide = (hi - lo) / o > WIDE
    sig, st, c_at = None, None, None
    for c_t, c in ix.close[ix.index.time > OR_END].items():
        if c_t.minute % 5 != 4:
            continue
        et = c_t + pd.Timedelta(minutes=1)
        if et.time() > CUT:
            break
        if c > hi: sig, st = "UP", et; break
        if c < lo: sig, st = "DOWN", et; break
    row = dict(date=d.date(), or_pts=hi - lo, wide=wide, direction=sig)
    if sig is None or wide:
        rows.append(row); continue
    spot_e = float(ix.loc[st].open) if st in ix.index else float(ix.close[ix.index <= st].iloc[-1])
    strike = int(round(spot_e / 50) * 50)
    expiry = pd.Timestamp(exp[exp >= np.datetime64(d)][0])
    right = "put" if sig == "UP" else "call"
    p = bd.bars(expiry=expiry, strike=strike, right=right, trade_date=d)
    if DRY:
        continue
    if p.empty or not (p.datetime == st).any():
        row.update(strike=strike, note="no bar at entry"); rows.append(row); continue
    p = p[(p.datetime >= st) & (p.datetime.dt.time <= EXIT_T)].sort_values("datetime")
    e = float(p.open.iloc[0]); lvl = e * (1 + STOP)
    hitm = p[p.high >= lvl]
    if len(hitm):
        ex, how = max(lvl, float(hitm.open.iloc[0])), "SL"
    elif p.datetime.iloc[-1].time() == EXIT_T:
        ex, how = float(p.close.iloc[-1]), "EOD"
    else:
        sp = float(ix[ix.index.time <= EXIT_T].close.iloc[-1])
        ex, how = (max(0.0, sp - strike) if right == "call" else max(0.0, strike - sp)), "INTRINSIC"
    pnl = (e - SLIP) - (ex + SLIP) - charges_points(e, ex)
    row.update(strike=strike, expiry=expiry.date(), right=right, entry=st.time(), prem=e, exit=ex, how=how,
               pnl_pts=pnl, pnl_rs=pnl * LOT)
    rows.append(row)

if DRY:
    print("dry run: contract-days needed", bd.misses, "cached", bd.hits); sys.exit(0)
r = pd.DataFrame(rows)
r.to_csv(OUT / "orb_extend_2026_daily.csv", index=False)
t = r[r.pnl_rs.notna()] if "pnl_rs" in r else r.iloc[0:0]
print(r.drop(columns=[c for c in ["or_pts"] if c in r]).tail(12).round(1).to_string())
print(f"\ndays {len(r)} | wide skipped {int(r.wide.sum())} | no signal by 11:00 {int((r.direction.isna() & ~r.wide).sum())} "
      f"| trades {len(t)} | missing bars {int(r.get('note', pd.Series(dtype=str)).notna().sum())}")
print("Jun-Sep (21 May-8 Sep) Rs per lot: %.0f | win rate %.0f%% | by month:" % (t.pnl_rs.sum(), 100 * (t.pnl_rs > 0).mean()))
print((t.groupby(pd.to_datetime(t.date).dt.to_period("M")).pnl_rs.sum()).round(0).to_string())
bd.cost_report()
