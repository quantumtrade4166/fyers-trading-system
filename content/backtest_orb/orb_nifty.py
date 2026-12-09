"""
Public "Opening Range Breakout" on NIFTY, traded with weekly ATM options — buyer vs seller, 4 stop styles.

Rules (common public version):
  - Opening range = NIFTY high/low 09:15-09:29 (first 15 min)
  - Signal: first 5-min candle (09:30 onward) that CLOSES above range high (UP) or below range low (DOWN)
  - Entry at the next minute's open, last entry 13:00, one trade per day
  - BUYER: UP -> buy ATM CE, DOWN -> buy ATM PE
  - SELLER: UP -> sell ATM PE, DOWN -> sell ATM CE
  - Exit: stop, else 15:15
Stops tested:
  full  : NIFTY back through the opposite side of the range
  mid   : NIFTY back through the middle of the range
  prem30: option premium moves 30% against you (buyer -30%, seller +30%)
  each also with "skip wide days" (range > 0.6% of NIFTY, ~ the widest 10% of days)
Costs: 0.5 pt slippage per fill + statutory charges + Rs20/order (same as the 9:20 straddle reel).
Index (range/signal/stops): Breeze true 1-min NIFTY candles data/BREEZE_OPTIONS/NIFTY/index_1min.parquet
Options: data/NSE_NIFTY_OPTIONS/{year}/ohlcv_1min.parquet, 2021-06-01 .. 2026-05-20, front-week chain.
"""
import sys
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

from pathlib import Path
import numpy as np
import pandas as pd

ROOT = Path(r"G:\fyers_data_pipeline")
DATA = ROOT / "data" / "NSE_NIFTY_OPTIONS"
OUT = Path(__file__).parent / "results"
OUT.mkdir(exist_ok=True)

START, END = pd.Timestamp("2021-06-01"), pd.Timestamp("2026-05-20 23:59")
T = lambda s: pd.Timestamp(s).time()
OR_END, LAST_ENTRY, EXIT_T = T("09:29"), T("13:00"), T("15:15")
SLIP, LOT, BROKERAGE = 0.5, 65, 20.0
PREM_SL = 0.30
WIDE = 0.006


def charges_points(sell_prem, buy_prem):
    sell_to, buy_to = sell_prem * LOT, buy_prem * LOT
    stt = 0.001 * sell_to
    exch = 0.0003503 * (sell_to + buy_to)
    sebi = 10e-7 * (sell_to + buy_to)
    stamp = 0.00003 * buy_to
    brok = 2 * BROKERAGE
    gst = 0.18 * (brok + exch + sebi)
    return (stt + exch + sebi + stamp + brok + gst) / LOT


def load():
    frames = []
    for y in range(START.year, END.year + 1):
        df = pd.read_parquet(DATA / str(y) / "ohlcv_1min.parquet",
                             columns=["datetime", "strike_label", "option_type", "open", "high", "low", "close", "strike_price", "spot"])
        frames.append(df[(df.datetime >= START) & (df.datetime <= END)])
    df = pd.concat(frames, ignore_index=True)
    df["strike_label"] = df["strike_label"].astype(str)
    df["option_type"] = df["option_type"].astype(str)
    df["d"] = df.datetime.dt.normalize()
    return df


def simulate(side, stop, direction, e, path, ix, hi, lo, strike, ot):
    """side 'buy'/'sell'; path = option 1-min rows after entry (sorted); spot = per-minute spot series after entry."""
    mid = (hi + lo) / 2
    sgn = 1 if side == "buy" else -1
    for _, row in path.iterrows():
        tm = row.datetime
        if tm.time() > EXIT_T:
            break
        b = ix.loc[tm] if tm in ix.index else None
        if stop == "prem30":
            if side == "buy" and row.low <= e * (1 - PREM_SL):
                return min(e * (1 - PREM_SL), row.open), "SL", tm
            if side == "sell" and row.high >= e * (1 + PREM_SL):
                return max(e * (1 + PREM_SL), row.open), "SL", tm
        else:
            lvl = (lo if direction == "UP" else hi) if stop == "full" else mid
            if b is not None and ((direction == "UP" and b.low <= lvl) or (direction == "DOWN" and b.high >= lvl)):
                return float(row.close), "SL", tm
        if tm.time() == EXIT_T:
            return float(row.close), "EOD", tm
    # no 15:15 bar for this strike (fell off the ±10 grid) -> intrinsic at the last spot <= 15:15
    sp = float(ix[ix.index.time <= EXIT_T].close.iloc[-1])
    return (max(0.0, sp - strike) if ot == "CALL" else max(0.0, strike - sp)), "OFFGRID", None


def main():
    df = load()
    IX = pd.read_parquet(ROOT / "data" / "BREEZE_OPTIONS" / "NIFTY" / "index_1min.parquet").set_index("datetime").sort_index()
    IX = IX[~IX.index.duplicated(keep="last")]
    IXD = {d: g for d, g in IX.groupby(IX.index.normalize())}
    exp = pd.to_datetime(pd.read_csv(DATA / "expiry_calendar.csv")["expiry_date"]).sort_values().values
    rows = []
    for d, day in df.groupby("d", sort=True):
        t = day.datetime.dt.time
        ix = IXD.get(d)
        if ix is None:
            continue
        op = ix[ix.index.time <= OR_END]
        if len(op) < 10:
            continue
        hi, lo, o = float(op.high.max()), float(op.low.min()), float(op.open.iloc[0])
        spot = ix.close
        # 5-min candle closes from 09:30 bar onward: close = spot at minute :34, :39 ...
        sig_dir, sig_t = None, None
        for c_t, c in spot[(spot.index.time > OR_END)].items():
            if c_t.minute % 5 != 4:
                continue
            entry_t = c_t + pd.Timedelta(minutes=1)
            if entry_t.time() > LAST_ENTRY:
                break
            if c > hi:
                sig_dir, sig_t = "UP", entry_t; break
            if c < lo:
                sig_dir, sig_t = "DOWN", entry_t; break
        nxt = exp[exp >= np.datetime64(d)]
        dte = int((pd.Timestamp(nxt[0]) - d).days) if len(nxt) else np.nan
        base = dict(date=d.date(), dte=dte, or_hi=hi, or_lo=lo, or_pts=hi - lo, or_pct=(hi - lo) / o, direction=sig_dir,
                    entry_time=sig_t.time() if sig_t is not None else None)
        if sig_dir is None:
            rows.append(base); continue
        ent = day[(day.datetime == sig_t) & (day.strike_label == "ATM")]
        if set(ent.option_type) != {"CALL", "PUT"}:
            rows.append(base); continue
        strike = int(ent.strike_price.iloc[0])
        sp_after = ix[ix.index >= sig_t]
        for side in ("buy", "sell"):
            ot = ("CALL" if sig_dir == "UP" else "PUT") if side == "buy" else ("PUT" if sig_dir == "UP" else "CALL")
            e = float(ent[ent.option_type == ot].open.iloc[0])
            path = day[(day.datetime >= sig_t) & (day.strike_price == strike) & (day.option_type == ot)].sort_values("datetime")
            for stop in ("full", "mid", "prem30"):
                ex, how, ext = simulate(side, stop, sig_dir, e, path, sp_after, hi, lo, strike, ot)
                if side == "buy":
                    pnl = (ex - SLIP) - (e + SLIP) - charges_points(ex, e)
                else:
                    pnl = (e - SLIP) - (ex + SLIP) - charges_points(e, ex)
                base[f"{side}_{stop}"] = pnl
                base[f"{side}_{stop}_how"] = how
            base[f"{side}_entry"] = e
        base["strike"] = strike
        rows.append(base)

    r = pd.DataFrame(rows)
    r["date"] = pd.to_datetime(r["date"])
    r.to_csv(OUT / "orb_daily.csv", index=False)

    def stats(x):
        x = x.dropna()
        wins, losses = x[x > 0], x[x <= 0]
        eq = x.cumsum()
        return pd.Series(dict(trades=len(x), total_pts=x.sum(), rs_per_lot=x.sum() * LOT, avg_pts=x.mean(),
                              win_rate=100 * (x > 0).mean(), avg_win=wins.mean(), avg_loss=losses.mean(),
                              pf=wins.sum() / -losses.sum() if losses.sum() < 0 else np.inf,
                              max_dd_pts=(eq - eq.cummax()).min(), worst=x.min()))

    traded = r[r.direction.notna() & r.get("buy_full").notna()]
    narrow = traded[traded.or_pct <= WIDE]
    out = {}
    for side in ("buy", "sell"):
        for stop in ("full", "mid", "prem30"):
            out[f"{side} {stop}"] = stats(traded[f"{side}_{stop}"])
            out[f"{side} {stop} +skipwide"] = stats(narrow[f"{side}_{stop}"])
    tab = pd.DataFrame(out).T
    yr = {k: traded.groupby(traded.date.dt.year)[k].sum() * LOT for k in
          ["buy_full", "buy_mid", "buy_prem30", "sell_full", "sell_mid", "sell_prem30"]}
    yr = pd.DataFrame(yr)
    txt = ("days %d | signal days %d (UP %d / DOWN %d) | no-signal %d | wide days skipped %d\n"
           % (len(r), len(traded), (traded.direction == "UP").sum(), (traded.direction == "DOWN").sum(),
              r.direction.isna().sum(), len(traded) - len(narrow)))
    txt += "OR pts median %.0f | avg buyer premium %.1f | avg seller premium %.1f\n\n" % (
        r.or_pts.median(), traded.buy_entry.mean(), traded.sell_entry.mean())
    txt += tab.round(1).to_string() + "\n\nRs per lot by year\n" + yr.round(0).to_string() + "\n"
    txt += "\nexit types\n" + "\n".join(f"{c}: {traded[c].value_counts().to_dict()}" for c in traded.columns if c.endswith("_how"))
    print(txt)
    (OUT / "orb_summary.txt").write_text(txt, encoding="utf-8")
    print("\nfirst/last:", r.date.min().date(), r.date.max().date())


if __name__ == "__main__":
    main()
