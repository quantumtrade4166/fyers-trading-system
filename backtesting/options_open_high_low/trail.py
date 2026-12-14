"""Trailing-stop versions for the expiry-day rule:
NIFTY expiry day, sell the highest-priced CALL with 09:15 open < Rs 50 whose 5-min candle has open == high,
at the 09:20 open (candle close). Initial stop = candle high. Exit 15:15. 10 lots, NO brokerage (all other
statutory charges), 0.5 pt slippage per market fill. Cache only (no Breeze calls).

Per minute: check the stop at the level known BEFORE the bar, then update the trail with that bar.
    python trail.py 2025 2026          -> calls: results/trail_trades.csv, trail_summary.csv
    python trail.py --put 2025 2026    -> puts (scan strikes DOWN from ATM): trail_pe_*.csv
Missing contract-days are fetched from Breeze (cached for next time).
"""
import sys
sys.stdout.reconfigure(encoding="utf-8"); sys.stderr.reconfigure(encoding="utf-8")
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]; sys.path.insert(0, str(ROOT))
import numpy as np, pandas as pd
from backtesting.options_pivot_intraday import costs as C
from backtesting.options_st_directional.config import lot_size

C.STT_SCHEDULE.append(("2026-04-01", 0.0015))
OUT = Path(__file__).parent / "results"
LOTS, SLIP, T_IN, T_EXIT = 10, 0.5, 5, 360
I13, I14 = 225, 285                  # 13:00, 14:00 bar index
GRID = pd.date_range("2000-01-01 09:15", "2000-01-01 15:29", freq="1min").time
cal = pd.to_datetime(pd.read_csv(ROOT / "data/NSE_NIFTY_OPTIONS/expiry_calendar.csv").iloc[:, 0])
cal = sorted(set(cal) | set(pd.date_range("2026-11-24", "2027-01-31", freq="W-TUE")))
idx = pd.read_parquet(ROOT / "data/BREEZE_OPTIONS/NIFTY/index_1min.parquet")
opens = idx.groupby(idx.datetime.dt.normalize()).open.first()

# name -> dict of rules
VERSIONS = {
    "No trail (stop at candle high)":        {},
    "Candle trail 5-min":                    {"candle": 5},
    "Candle trail 15-min":                   {"candle": 15},
    "Stop to cost after 30% fall":           {"be": 0.30},
    "Stop to cost after 50% fall":           {"be": 0.50},
    "% trail 30% above lowest":              {"pct": 0.30},
    "% trail 50% above lowest":              {"pct": 0.50},
    "% trail 100% above lowest":             {"pct": 1.00},
    "Points trail lowest + 3":               {"pts": 3},
    "Points trail lowest + 5":               {"pts": 5},
    "After 13:00 stop to cost":              {"tcost": I13},
    "After 14:00 stop to cost":              {"tcost": I14},
    "After 13:00 trail lowest + 3":          {"tpts": (I13, 3)},
    "VWAP exit (5-min close above VWAP)":    {"vwap": True},
    "Cost after 50% fall + 14:00 cost":      {"be": 0.50, "tcost": I14},
    "% trail 50% + after 14:00 lowest + 3":  {"pct": 0.50, "tpts": (I14, 3)},
}


RIGHT, TAG = "call", ""
DTE = 0                                  # trading days to expiry (0 = expiry day, 1 = last day before it)
_dl = None
calls = 0


import os, time
SHARED_TOKEN = os.getenv("SHARED_BREEZE_TOKEN")   # read another job's session file; never log in ourselves


def _client():
    """Breeze client. With SHARED_BREEZE_TOKEN set, re-use that token file and NEVER log in
    (a 2nd login on the same account kicks the other job out). Waits for a usable token."""
    import options.breeze.session as S
    if not SHARED_TOKEN:
        return S.get_client()
    S.SESSION_PATH = Path(SHARED_TOKEN)
    for i in range(20):
        try:
            return S.get_client(auto_login=False)
        except Exception as exc:
            print(f"  [breeze] shared token not usable yet ({str(exc)[:60]}), waiting 30s", flush=True)
            time.sleep(30)
    raise RuntimeError("shared Breeze token never became usable")


def fetch(day, exp, k):
    """Fetch one contract-day from Breeze (cache miss). Returns a DataFrame like load_year rows."""
    global _dl, calls
    from options.breeze.datasource import BreezeData
    from options.breeze.downloader import Contract
    if _dl is None:
        bd = BreezeData(interval="1minute", verbose=False); _dl = bd._dl; _dl.client = _client()
    c = Contract(str(day.date()), str(exp.date()), int(k), RIGHT, "NIFTY", "NFO")
    if _dl.manifest.done(c.key("1minute")):
        return None                                   # known empty
    for attempt in range(8):
        status, raw, err = _dl.fetch_contract(c); calls += 1
        if status != "error":
            break
        if "user" in str(err).lower() or "session" in str(err).lower():
            print(f"  [breeze] {err} -> re-reading token, retry", flush=True)
            time.sleep(30); _dl.client = _client(); continue
        if "Expecting value" in str(err):          # Breeze returns non-JSON for contracts it doesn't have
            return None
        raise RuntimeError(f"{c}: {err}")
    else:
        raise RuntimeError(f"{c}: {err}")
    rows = _dl.normalise(raw, c) if raw else []
    _dl.buffer.extend(rows); _dl.pending.append((c.key("1minute"), status, len(raw), err))
    if not rows:
        return None
    g = pd.DataFrame(rows); g["datetime"] = pd.to_datetime(g["datetime"])
    return g


def load_year(year):
    d = pd.read_parquet(ROOT / f"data/BREEZE_OPTIONS/NIFTY/{year}/ohlcv_1minute.parquet",
                        columns=["datetime", "expiry", "strike_price", "option_type",
                                 "open", "high", "low", "close", "volume"])
    d = d[d.option_type == RIGHT.upper()]
    d["expiry"] = pd.to_datetime(d.expiry); d["day"] = d.datetime.dt.normalize()
    return {k: g for k, g in d.groupby(["day", "strike_price", "expiry"])}


def bars(g):
    g = g.set_index(g.datetime.dt.time)
    g = g[~g.index.duplicated()].reindex(GRID)
    if np.isnan(g.open.iloc[0]):
        return None
    cl = g.close.ffill()
    b = {a: g[a].fillna(cl).values.astype(float) for a in ("open", "high", "low")}
    b["close"] = cl.values.astype(float); b["vol"] = g.volume.fillna(0).values.astype(float)
    return b


def vwap_flags(b):
    tp = (b["high"] + b["low"] + b["close"]) / 3
    cv, vv = np.cumsum(tp * b["vol"]), np.cumsum(b["vol"])
    vw = np.where(vv > 0, cv / np.maximum(vv, 1), tp)
    f = np.zeros(len(tp), bool)
    for j in range(4, len(tp) - 1, 5):          # 5-min block closes at j; exit at next bar open
        if b["close"][j] > vw[j]:
            f[j + 1] = True
    return f


def simulate(b, h, rule):
    o, hi, lo, cl = b["open"], b["high"], b["low"], b["close"]
    ent = o[T_IN] - SLIP
    stop, low_since = h, 1e9
    vw = vwap_flags(b) if rule.get("vwap") else None
    for j in range(T_IN, T_EXIT):
        if vw is not None and j > T_IN and vw[j]:
            return ent, o[j] + SLIP, j, "VWAP"
        if hi[j] >= stop:
            return ent, max(stop, o[j]) + SLIP, j, "stop" if stop >= h else "trail"
        low_since = min(low_since, lo[j])
        new = stop
        if "candle" in rule:
            n = rule["candle"]
            if (j + 1) % n == 0 and j + 1 - n >= T_IN:         # a full block after entry just closed
                new = min(new, hi[j + 1 - n:j + 1].max())
        if "be" in rule and low_since <= ent * (1 - rule["be"]):
            new = min(new, ent)
        if "pct" in rule:
            new = min(new, low_since * (1 + rule["pct"]))
        if "pts" in rule:
            new = min(new, low_since + rule["pts"])
        if "tcost" in rule and j + 1 >= rule["tcost"]:
            new = min(new, ent)
        if "tpts" in rule and j + 1 >= rule["tpts"][0]:
            new = min(new, low_since + rule["tpts"][1])
        stop = new
    return ent, o[T_EXIT] + SLIP, T_EXIT, "15:15"


def run(years):
    rows, miss = [], 0
    for year in years:
        yf = load_year(year)
        for day, so in opens[opens.index.year == year].items():
            exp = next(e for e in cal if e >= day)
            tdays = opens.index
            if exp not in tdays or tdays.get_loc(exp) - tdays.get_loc(day) != DTE:
                continue
            atm = int(round(so / 50) * 50); pick = None
            step = 50 if RIGHT == "call" else -50
            for k in range(atm, atm + 60 * step + step, step):
                g = yf.get((day, k, exp))
                if g is None:
                    g = fetch(day, exp, k)
                    if g is None:
                        miss += 1
                        continue
                b = bars(g)
                if b is None:
                    continue
                o0 = b["open"][0]
                if o0 < 1:
                    break
                if o0 >= 50:
                    continue
                h = b["high"][:5].max()
                if h - o0 <= 0.05:
                    pick = (k, b, h); break
            if pick is None:
                continue
            k, b, h = pick
            qty = lot_size(exp) * LOTS; ds = str(day.date())
            for name, rule in VERSIONS.items():
                ent, xit, xi, why = simulate(b, h, rule)
                c = C.statutory_costs(ent, xit, qty, ds)
                cost = c["total"] - c["brokerage"] - c["brokerage"] * C.GST_RATE
                rows.append((name, ds, k - atm, round(ent, 2), round(xit, 2), xi, why,
                             (ent - xit) * qty - cost))
    t = pd.DataFrame(rows, columns=["version", "date", "otm_pts", "entry", "exit", "exit_bar", "why", "pnl"])
    if _dl is not None:
        _dl.flush()
    t.to_csv(OUT / f"trail{TAG}_trades.csv", index=False)
    out = []
    for name in VERSIONS:
        x = t[t.version == name].sort_values("date")
        eq = x.pnl.cumsum(); dd = (eq - eq.cummax()).min()
        w, l = x.pnl[x.pnl > 0].sum(), -x.pnl[x.pnl < 0].sum()
        out.append(dict(version=name, trades=len(x), win=round((x.pnl > 0).mean() * 100),
                        y2025=round(x[x.date < "2026"].pnl.sum()), y2026=round(x[x.date >= "2026"].pnl.sum()),
                        total=round(x.pnl.sum()), maxdd=round(dd), ret_dd=round(x.pnl.sum() / -dd, 2) if dd < 0 else np.inf,
                        pf=round(w / l, 2), worst=round(x.pnl.min())))
    s = pd.DataFrame(out); s.to_csv(OUT / f"trail{TAG}_summary.csv", index=False)
    print(s.to_string(index=False)); print("missing strike-days skipped:", miss, "| Breeze calls:", calls)


if __name__ == "__main__":
    a = sys.argv[1:]
    if "--put" in a:
        RIGHT, TAG = "put", "_pe"; a.remove("--put")
    if "--dte" in a:
        i = a.index("--dte"); DTE = int(a[i + 1]); TAG += f"_dte{DTE}"; a = a[:i] + a[i + 2:]
    run([int(y) for y in a])
