"""
Final reel numbers: ORB BUYER vs SELLER on identical rules, Jun-2021 .. 8-Sep-2026.
Rules: 30-min range (09:15-09:44), first 5-min close beyond it, entries until 11:00, skip wide days (>0.6%).
  BUYER : UP -> buy ATM CE, DOWN -> buy ATM PE; stop = premium -30%
  SELLER: UP -> sell ATM PE, DOWN -> sell ATM CE; stop = premium +30%
  Exit 15:15. Costs: 0.5 pt slippage/fill + statutory + Rs20/order. 1 lot = 65.
Options: local file to 2026-05-20, Breeze 1-min after (cached). Index: Breeze true 1-min candles.
Also: THETA PROOF — on days NIFTY ends near where it was at 10:00, how much does the ATM option lose by 15:15?
"""
import sys
sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, r"G:\fyers_data_pipeline")
import os
os.chdir(r"G:\fyers_data_pipeline")
import json
import numpy as np
import pandas as pd
from content.backtest_orb.orb_nifty import load, charges_points, SLIP, LOT
from options.breeze.datasource import BreezeData

T = lambda s: pd.Timestamp(s).time()
OR_END, CUT, EXIT_T, STOP, WIDE = T("09:44"), T("11:00"), T("15:15"), 0.30, 0.006
SPLIT, END = pd.Timestamp("2026-05-21"), pd.Timestamp("2026-09-08 23:59")
OUT = r"G:\fyers_data_pipeline\content\backtest_orb\results"

IX = pd.read_parquet("data/BREEZE_OPTIONS/NIFTY/index_1min.parquet").set_index("datetime").sort_index()
IX = IX[~IX.index.duplicated(keep="last")]
IXD = {d: g for d, g in IX.groupby(IX.index.normalize())}
exp = pd.to_datetime(pd.read_csv("data/NSE_NIFTY_OPTIONS/expiry_calendar.csv")["expiry_date"]).sort_values().values
bd = BreezeData(interval="1minute", verbose=False)


def signal(ix):
    op = ix[ix.index.time <= OR_END]
    if len(op) < 25:
        return None
    hi, lo, o = float(op.high.max()), float(op.low.min()), float(op.open.iloc[0])
    if (hi - lo) / o > WIDE:
        return "WIDE"
    for c_t, c in ix.close[ix.index.time > OR_END].items():
        if c_t.minute % 5 != 4:
            continue
        et = c_t + pd.Timedelta(minutes=1)
        if et.time() > CUT:
            return None
        if c > hi: return ("UP", et)
        if c < lo: return ("DOWN", et)
    return None


def exit_of(p, e, side, ix, strike, ot):
    p = p[p.datetime.dt.time <= EXIT_T]
    if side == "buy":
        lvl = e * (1 - STOP); h = p[p.low <= lvl]
        if len(h): return min(lvl, float(h.open.iloc[0])), "SL"
    else:
        lvl = e * (1 + STOP); h = p[p.high >= lvl]
        if len(h): return max(lvl, float(h.open.iloc[0])), "SL"
    if len(p) and p.datetime.iloc[-1].time() == EXIT_T:
        return float(p.close.iloc[-1]), "EOD"
    sp = float(ix[ix.index.time <= EXIT_T].close.iloc[-1])
    return (max(0.0, sp - strike) if ot == "CALL" else max(0.0, strike - sp)), "INTRINSIC"


def pnl(side, e, ex):
    return ((ex - SLIP) - (e + SLIP) - charges_points(ex, e)) if side == "buy" else ((e - SLIP) - (ex + SLIP) - charges_points(e, ex))


rows, theta = [], []
df = load()
for d, day in df.groupby("d", sort=True):
    ix = IXD.get(d)
    if ix is None:
        continue
    # theta proof: ATM CE+PE at 10:00, same strikes at 15:15, NIFTY within +-0.15% of its 10:00 level
    a = day[(day.datetime.dt.time == T("10:00")) & (day.strike_label == "ATM")]
    if set(a.option_type) == {"CALL", "PUT"} and T("10:00") in set(ix.index.time):
        k = int(a.strike_price.iloc[0]); s0 = float(ix.close[ix.index.time == T("10:00")].iloc[0])
        b = day[(day.datetime.dt.time == EXIT_T) & (day.strike_price == k)]
        s1 = ix.close[ix.index.time <= EXIT_T]
        if set(b.option_type) == {"CALL", "PUT"} and len(s1):
            s1 = float(s1.iloc[-1])
            nxt = exp[exp >= np.datetime64(d)]
            theta.append(dict(date=d, dte=int((pd.Timestamp(nxt[0]) - d).days) if len(nxt) else np.nan, move=(s1 - s0) / s0,
                              p0=float(a.close.mean()), p1=float(b.close.mean())))
    sg = signal(ix)
    if sg is None or sg == "WIDE":
        continue
    sig, st = sg
    ent = day[(day.datetime == st) & (day.strike_label == "ATM")]
    if set(ent.option_type) != {"CALL", "PUT"}:
        continue
    strike = int(ent.strike_price.iloc[0])
    r = dict(date=d, direction=sig, strike=strike)
    for side in ("buy", "sell"):
        ot = ("CALL" if sig == "UP" else "PUT") if side == "buy" else ("PUT" if sig == "UP" else "CALL")
        e = float(ent[ent.option_type == ot].open.iloc[0])
        p = day[(day.datetime >= st) & (day.strike_price == strike) & (day.option_type == ot)].sort_values("datetime")
        ex, how = exit_of(p, e, side, ix, strike, ot)
        r[f"{side}_prem"], r[f"{side}_how"], r[f"{side}_rs"] = e, how, pnl(side, e, ex) * LOT
    rows.append(r)

# Breeze period (after the local options file ends)
for d, ix in IXD.items():
    if d < SPLIT or d > END:
        continue
    sg = signal(ix)
    if sg is None or sg == "WIDE":
        continue
    sig, st = sg
    spot_e = float(ix.loc[st].open) if st in ix.index else float(ix.close[ix.index <= st].iloc[-1])
    strike = int(round(spot_e / 50) * 50)
    expiry = pd.Timestamp(exp[exp >= np.datetime64(d)][0])
    r = dict(date=d, direction=sig, strike=strike)
    ok = True
    for side in ("buy", "sell"):
        ot = ("CALL" if sig == "UP" else "PUT") if side == "buy" else ("PUT" if sig == "UP" else "CALL")
        p = bd.bars(expiry=expiry, strike=strike, right=ot.lower(), trade_date=d)
        if p.empty or not (p.datetime == st).any():
            ok = False; break
        p = p[p.datetime >= st].sort_values("datetime")
        e = float(p.open.iloc[0]); ex, how = exit_of(p, e, side, ix, strike, ot)
        r[f"{side}_prem"], r[f"{side}_how"], r[f"{side}_rs"] = e, how, pnl(side, e, ex) * LOT
    if ok:
        rows.append(r)

t = pd.DataFrame(rows).sort_values("date").reset_index(drop=True)
t.to_csv(os.path.join(OUT, "orb_final_trades.csv"), index=False)


def stats(x):
    x = np.asarray(x); w, l = x[x > 0], x[x <= 0]; eq = np.cumsum(x)
    pw = len(w) / len(x)
    return dict(trades=len(x), total=x.sum(), win=100 * pw, avg_win=w.mean(), avg_loss=l.mean(),
                payoff=w.mean() / -l.mean(), expectancy=x.mean(), exp_ratio=x.mean() / -l.mean(),
                pf=w.sum() / -l.sum(), breakeven_win=100 / (1 + w.mean() / -l.mean()),
                max_dd=(eq - np.maximum.accumulate(np.maximum(eq, 0))).min(), worst=x.min(), best=x.max())


res = {s: stats(t[f"{s}_rs"]) for s in ("buy", "sell")}
yrs = {s: t.groupby(t.date.dt.year)[f"{s}_rs"].sum().round(0).to_dict() for s in ("buy", "sell")}
th = pd.DataFrame(theta)
flat = th[th.move.abs() <= 0.0015]
th_s = dict(days=len(th), flat_days=len(flat), p0=flat.p0.mean(), p1=flat.p1.mean(),
            drop_pct=100 * (1 - flat.p1 / flat.p0).mean(), drop_rs=((flat.p0 - flat.p1) * LOT).mean(),
            by_dte={int(k): round(100 * (1 - g.p1 / g.p0).mean(), 1) for k, g in flat.groupby(flat.dte.clip(upper=4))})
print(pd.DataFrame(res).round(2).to_string())
print("by year", json.dumps({s: {str(k): v for k, v in yrs[s].items()} for s in yrs}))
print("period", t.date.min().date(), t.date.max().date())
print("THETA", {k: (round(v, 1) if isinstance(v, float) else v) for k, v in th_s.items()})
json.dump(dict(stats=res, years={s: {str(k): v for k, v in yrs[s].items()} for s in yrs}, theta=th_s,
               d0=str(t.date.min().date()), d1=str(t.date.max().date()),
               avg_prem=dict(buy=t.buy_prem.mean(), sell=t.sell_prem.mean())),
          open(os.path.join(OUT, "orb_final_numbers.json"), "w"), indent=1, default=float)
