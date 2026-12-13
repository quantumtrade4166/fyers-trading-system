import sys, pickle
sys.stdout.reconfigure(encoding="utf-8")
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import numpy as np, pandas as pd
import backtesting.options_open_high_low.bt as B
pd.set_option('display.width', 250)
OUT = B.OUT
tr = pd.read_pickle(OUT / "trades_2026.pkl")
tr["half"] = np.where(tr.date < "2026-07-01", "H1", "H2")
c = tr[(tr.fam == "C") & (tr["T"] == 5) & (tr["mode"] == 0)]
# by half / bought type, across all m/tol/var, per exit
print("C (5-min, close entry): net Rs by half x bought type, summed over m/tol/var, per exit")
print(c.pivot_table(index="exit", columns=["half", "typ"], values="net", aggfunc="sum").round(0))
print("\nsignal days per half:", c.groupby("half").date.nunique().to_dict())

# baseline: buy every day at 09:20 same m/type, same exits, own-candle stop (5-min candle low)
days = pickle.load(open(OUT / "prep_2026.pkl", "rb"))
rows = []
for d in days:
    ds = str(d["day"].date()); qty = B.lot_size(d["expiry"])
    for (typ, m), Y in d["con"].items():
        for a in ("o", "h", "l", "c"):
            Y[a] = np.ascontiguousarray(Y[a], dtype=np.float64)
        ix = B.ind_exits(Y)
        yl_ = Y["l"][:5].min()
        for ex in B.EXITS:
            tgtR, be, tb, ind = B.EXSPEC[ex]
            xs = ix[(ind, 1)] if ind else B.NOX
            ent, xit, ei, xi = B.sim(Y["o"], Y["h"], Y["l"], Y["c"], Y["h"], Y["l"], True, Y["h"], Y["l"],
                                     1, 5, 0, 0.0, 0, yl_, yl_, tgtR, be, tb, xs, B.SLIP)
            pts = xit - ent
            cost = B.C.statutory_costs(xit, ent, qty, ds)["total"]
            rows.append((ds, typ, m, ex, pts, pts * qty - cost))
bl = pd.DataFrame(rows, columns=["date", "typ", "m", "exit", "pts", "net"])
bl["half"] = np.where(bl.date < "2026-07-01", "H1", "H2")
print("\nBASELINE buy every day 09:20 (own 5-min low stop): avg Rs/trade by exit x half x type")
print(bl.pivot_table(index="exit", columns=["half", "typ"], values="net", aggfunc="mean").round(0))
cs = c[c["var"] == "own"]
print("\nC own-stop: avg Rs/trade (same stop type as baseline)")
print(cs.pivot_table(index="exit", columns=["half", "typ"], values="net", aggfunc="mean").round(0))
# conditional comparison: on C signal days, vs baseline on same contract/day
k = cs[["date", "typ", "m", "exit", "net"]].merge(bl, on=["date", "typ", "m", "exit"], suffixes=("_c", "_bl"))
print("\nsame day+contract: C own vs baseline avg", k.net_c.mean().round(0), k.net_bl.mean().round(0))
print("baseline avg on NON-signal days:", bl.merge(cs[["date","typ","m"]].drop_duplicates(), how="left", indicator=True).query("_merge=='left_only'").net.mean().round(0))
