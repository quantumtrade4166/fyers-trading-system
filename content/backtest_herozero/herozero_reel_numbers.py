"""Numbers for the Hero-Zero SELLER reel (12:30, sell Rs20 CE + Rs20 PE, 100% stop on each leg, exit 15:29).
10 lots, no brokerage (all statutory charges + slippage included). Reads herozero_sell_sl_legs.parquet.
Writes results/herozero_reel_numbers.json + results/herozero_reel_daily.csv"""
import sys
sys.stdout.reconfigure(encoding="utf-8")
import os, json
import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.join(HERE, "results")
LOTS = 10
R = pd.read_parquet(os.path.join(RES, "herozero_sell_sl_legs.parquet"))
sel = R[(R.entry == "12:30") & (R.budget == 20)]


def daily(stop):
    s = sel[sel.stop == stop]; g = s.groupby("date"); ok = g.ot.nunique() == 2
    return (LOTS * g.pnl0.sum()[ok]).sort_index()


x, nostop = daily("SL100"), daily("NONE")
legs = sel[(sel.stop == "NONE") & sel.date.isin(x.index)]
v = x.values; w, l = v[v > 0], v[v <= 0]; pw = len(w) / len(v)
eq = np.cumsum(v); dd = eq - np.maximum.accumulate(np.maximum(eq, 0))
per_yr = len(v) / ((x.index[-1] - x.index[0]).days / 365.25)
J = dict(d0=str(x.index[0].date()), d1=str(x.index[-1].date()), trades=len(v), lots=LOTS, total=v.sum(),
         win=100 * pw, avg_win=w.mean(), avg_loss=l.mean(), expectancy=v.mean(),
         exp_ratio=(pw * w.mean()) / ((1 - pw) * -l.mean()), sharpe=v.mean() / v.std(ddof=1) * np.sqrt(per_yr),
         max_dd=dd.min(), worst=v.min(), worst_nostop=nostop.min(), total_nostop=nostop.sum(),
         buyer_lost_pct=100 * (legs.exit_px < legs.prem).mean(), went_zero_pct=100 * (legs.exit_px < 0.5).mean(),
         years={str(k): float(val) for k, val in x.groupby(x.index.year).sum().items()})
json.dump(J, open(os.path.join(RES, "herozero_reel_numbers.json"), "w"), indent=1, default=float)
pd.DataFrame({"pnl": x, "pnl_nostop": nostop.reindex(x.index)}).to_csv(os.path.join(RES, "herozero_reel_daily.csv"))
for k, val in J.items():
    print(f"{k:16s} {val if isinstance(val, (str, dict)) else round(val, 2)}")
