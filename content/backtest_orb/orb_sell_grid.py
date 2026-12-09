"""
ORB option SELLING — small grid of sensible tweaks, chosen on 2021-2023 (in-sample), checked on 2024-2026 (out-of-sample).
Signal: first 5-min close beyond the opening range -> sell ATM option on the opposite side (UP: sell PE, DOWN: sell CE).
Grid: range 15/30 min x premium stop 30/40/50% x last entry 11:00/13:00 x skip expiry day x skip wide days.
Costs as orb_nifty.py. Rs per lot uses lot 65.
"""
import sys
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")
import itertools
from pathlib import Path
import numpy as np
import pandas as pd
from orb_nifty import load, charges_points, ROOT, DATA, OUT, SLIP, LOT, EXIT_T

T = lambda s: pd.Timestamp(s).time()
STOPS = (0.30, 0.40, 0.50)


def main():
    df = load()
    IX = pd.read_parquet(ROOT / "data" / "BREEZE_OPTIONS" / "NIFTY" / "index_1min.parquet").set_index("datetime").sort_index()
    IX = IX[~IX.index.duplicated(keep="last")]
    IXD = {d: g for d, g in IX.groupby(IX.index.normalize())}
    exp = pd.to_datetime(pd.read_csv(DATA / "expiry_calendar.csv")["expiry_date"]).sort_values().values
    rows = []
    for d, day in df.groupby("d", sort=True):
        ix = IXD.get(d)
        if ix is None:
            continue
        nxt = exp[exp >= np.datetime64(d)]
        dte = int((pd.Timestamp(nxt[0]) - d).days) if len(nxt) else np.nan
        for orm, or_end in ((15, T("09:29")), (30, T("09:44"))):
            op = ix[ix.index.time <= or_end]
            if len(op) < orm - 3:
                continue
            hi, lo, o = float(op.high.max()), float(op.low.min()), float(op.open.iloc[0])
            sig, st = None, None
            for c_t, c in ix.close[ix.index.time > or_end].items():
                if c_t.minute % 5 != 4:
                    continue
                et = c_t + pd.Timedelta(minutes=1)
                if et.time() > T("13:00"):
                    break
                if c > hi: sig, st = "UP", et; break
                if c < lo: sig, st = "DOWN", et; break
            if sig is None:
                continue
            ent = day[(day.datetime == st) & (day.strike_label == "ATM")]
            ot = "PUT" if sig == "UP" else "CALL"
            e_row = ent[ent.option_type == ot]
            if not len(e_row):
                continue
            strike = int(e_row.strike_price.iloc[0]); e = float(e_row.open.iloc[0])
            p = day[(day.datetime >= st) & (day.strike_price == strike) & (day.option_type == ot)].sort_values("datetime")
            p = p[p.datetime.dt.time <= EXIT_T]
            if len(p) and p.datetime.iloc[-1].time() == EXIT_T:
                eod = float(p.close.iloc[-1])
            else:
                sp = float(ix[ix.index.time <= EXIT_T].close.iloc[-1])
                eod = max(0.0, sp - strike) if ot == "CALL" else max(0.0, strike - sp)
            hv, ov = p.high.values, p.open.values
            row = dict(date=d, dte=dte, orm=orm, or_pct=(hi - lo) / o, entry=st.time(), prem=e)
            for s in STOPS:
                lvl = e * (1 + s)
                k = np.argmax(hv >= lvl) if (hv >= lvl).any() else -1
                ex = max(lvl, ov[k]) if k >= 0 else eod
                row[f"s{int(s*100)}"] = (e - SLIP) - (ex + SLIP) - charges_points(e, ex)
            rows.append(row)
    r = pd.DataFrame(rows); r["date"] = pd.to_datetime(r.date); r["yr"] = r.date.dt.year
    r.to_csv(OUT / "orb_sell_grid_daily.csv", index=False)

    res = []
    for orm, s, cut, skip_exp, skip_wide in itertools.product((15, 30), STOPS, ("11:00", "13:00"), (False, True), (False, True)):
        x = r[(r.orm == orm) & (r.entry <= T(cut))]
        if skip_exp: x = x[x.dte != 0]
        if skip_wide: x = x[x.or_pct <= 0.006]
        col = f"s{int(s*100)}"
        y = x.groupby("yr")[col].sum() * LOT
        ins, oos = x[x.yr <= 2023][col], x[x.yr >= 2024][col]
        eq = x[col].cumsum()
        res.append(dict(rng=orm, stop=int(s * 100), cut=cut, skip_exp=skip_exp, skip_wide=skip_wide, trades=len(x),
                        total=x[col].sum() * LOT, is_rs=ins.sum() * LOT, oos_rs=oos.sum() * LOT,
                        is_years_up=int((y[y.index <= 2023] > 0).sum()), oos_years_up=int((y[y.index >= 2024] > 0).sum()),
                        all_years_up=int((y > 0).sum()), max_dd=(eq - eq.cummax()).min() * LOT,
                        **{str(k): v for k, v in y.round(0).items()}))
    g = pd.DataFrame(res)
    g.to_csv(OUT / "orb_sell_grid.csv", index=False)
    pd.set_option("display.width", 250)
    print("ALL 48, sorted by in-sample (2021-23) result only:")
    print(g.sort_values(["is_years_up", "is_rs"], ascending=False).round(0).to_string(index=False))
    print("\nversions green in all 6 years:", (g.all_years_up == 6).sum(), "of", len(g))


if __name__ == "__main__":
    main()
