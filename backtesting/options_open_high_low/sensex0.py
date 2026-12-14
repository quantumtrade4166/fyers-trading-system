"""SENSEX expiry-day (0 DTE) version of the CE-under-Rs50 Open=High sell rule, all trailing versions.

Expiry day only. ATM from SENSEX daily open (strike step 100). Walk CE strikes up from ATM; the first with
09:15 open < Rs 50 and 5-min candle open == high (<= 0.05) is the trade; sell at 09:20 open, stop = candle
high (then each trail version), exit 15:15. 10 lots x 20 = 200 qty, no brokerage, other charges (NSE rates
used as a stand-in for BSE), 0.5 pt slippage. Missing contract-days fetched from Breeze (BFO / BSESEN).
    set SHARED_BREEZE_TOKEN=...   (never log in: account shared with another job)
    python sensex0.py 2025 2026
"""
import sys
sys.stdout.reconfigure(encoding="utf-8"); sys.stderr.reconfigure(encoding="utf-8")
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]; sys.path.insert(0, str(ROOT))
import numpy as np, pandas as pd
import backtesting.options_open_high_low.trail as TR
from options.breeze.datasource import BreezeData
from options.breeze.downloader import Contract

OUT = TR.OUT
QTY = 20 * 10
BZ = ROOT / "data/BREEZE_OPTIONS/BSESEN"
bd = BreezeData(interval="1minute", stock_code="BSESEN", verbose=False)
dl = bd._dl
calls = 0
MAXP, TAG = 50.0, ""


def spot_daily(start, end):
    p = BZ / "sensex_spot_daily_oh.csv"
    if p.exists():
        s = pd.read_csv(p, parse_dates=["date"]).set_index("date").open
        if s.index.min() <= pd.Timestamp(start) + pd.Timedelta(days=10) and \
                s.index.max() >= pd.Timestamp(end) - pd.Timedelta(days=5):
            return s
    r = dl.client.get_historical_data_v2(interval="1day", from_date=f"{start}T07:00:00.000Z",
                                         to_date=f"{end}T07:00:00.000Z", stock_code="BSESEN",
                                         exchange_code="BSE", product_type="cash")
    d = pd.DataFrame(r.get("Success") or [])
    if d.empty:
        raise RuntimeError(f"no SENSEX daily spot: {r.get('Error')}")
    d["date"] = pd.to_datetime(d.datetime).dt.normalize()
    d = d[["date", "open"]].astype({"open": float}).drop_duplicates("date").sort_values("date")
    d.to_csv(p, index=False)
    return d.set_index("date").open


def expiries(tdays):
    cal = pd.to_datetime(pd.read_csv(BZ / "sensex_expiry_calendar.csv").expiry_date)
    out = set(cal)
    last = cal.max()
    for th in pd.date_range(last + pd.Timedelta(days=1), tdays.max(), freq="W-THU"):
        d = th
        while d not in tdays and d > last:      # holiday -> previous trading day
            d -= pd.Timedelta(days=1)
        out.add(d)
    first = cal.min()
    for fr in pd.date_range(tdays.min(), first - pd.Timedelta(days=1), freq="W-FRI"):   # pre-calendar: Friday weeklies
        d = fr
        while d not in tdays and d > tdays.min():
            d -= pd.Timedelta(days=1)
        out.add(d)
    return sorted(e for e in out if e in tdays)


_frames = {}


def cached(year):
    if year not in _frames:
        p = BZ / str(year) / "ohlcv_1minute.parquet"
        if p.exists():
            d = pd.read_parquet(p)
            d = d[d.option_type == "CALL"]
            d["expiry"] = pd.to_datetime(d.expiry); d["day"] = pd.to_datetime(d.datetime).dt.normalize()
            _frames[year] = {k: g for k, g in d.groupby(["day", "strike_price", "expiry"])}
        else:
            _frames[year] = {}
    return _frames[year]


def get(day, exp, k):
    global calls
    g = cached(day.year).get((day, k, exp))
    if g is not None:
        return g
    c = Contract(str(day.date()), str(exp.date()), int(k), "call", "BSESEN", "BFO")
    if dl.manifest.done(c.key("1minute")):
        return None
    for attempt in range(8):
        status, raw, err = dl.fetch_contract(c); calls += 1
        if status != "error":
            break
        if "user" in str(err).lower() or "session" in str(err).lower():
            print(f"  [breeze] {err} -> re-reading token", flush=True)
            TR.time.sleep(30); dl.client = TR._client(); continue
        if "Expecting value" in str(err):          # Breeze returns non-JSON for contracts it doesn't have
            return None
        raise RuntimeError(f"{c}: {err}")
    else:
        raise RuntimeError(f"{c}: {err}")
    rows = dl.normalise(raw, c) if raw else []
    dl.buffer.extend(rows); dl.pending.append((c.key("1minute"), status, len(raw), err))
    if calls % 100 == 0:
        dl.flush(); _frames.clear(); print(f"    fetched {calls}", flush=True)
    if not rows:
        return None
    g = pd.DataFrame(rows); g["datetime"] = pd.to_datetime(g["datetime"])
    return g


def run(years):
    dl.client = TR._client()
    spot = spot_daily(f"{min(years)}-01-01", str(pd.Timestamp.today().date()))
    tdays = spot.index
    exps = [e for e in expiries(tdays) if e.year in years]
    rows, nosig = [], 0
    for day in exps:
        atm = int(round(spot[day] / 100) * 100); pick = None
        for k in range(atm, atm + 6001, 100):
            g = get(day, day, k)
            if g is None:
                continue
            b = TR.bars(g)
            if b is None:
                continue
            o0 = b["open"][0]
            if o0 < 1:
                break
            if o0 >= MAXP:
                continue
            h = b["high"][:5].max()
            if h - o0 <= 0.05:
                pick = (k, b, h); break
        if pick is None:
            nosig += 1; continue
        k, b, h = pick; ds = str(day.date())
        for name, rule in TR.VERSIONS.items():
            ent, xit, xi, why = TR.simulate(b, h, rule)
            c = TR.C.statutory_costs(ent, xit, QTY, ds)
            cost = c["total"] - c["brokerage"] * (1 + TR.C.GST_RATE)
            rows.append((name, ds, k - atm, round(ent, 2), round(xit, 2), xi, why, (ent - xit) * QTY - cost))
    dl.flush()
    t = pd.DataFrame(rows, columns=["version", "date", "otm_pts", "entry", "exit", "exit_bar", "why", "pnl"])
    YT = "" if years == [2025, 2026] else "_" + "_".join(map(str, years))
    t.to_csv(OUT / f"sensex0{TAG}{YT}_trades.csv", index=False)
    out = []
    for name in TR.VERSIONS:
        x = t[t.version == name].sort_values("date")
        eq = x.pnl.cumsum(); dd = (eq - eq.cummax()).min()
        w, l = x.pnl[x.pnl > 0].sum(), -x.pnl[x.pnl < 0].sum()
        out.append(dict(version=name, trades=len(x), win=round((x.pnl > 0).mean() * 100),
                        **{f"y{y}": round(x[x.date.str[:4] == str(y)].pnl.sum()) for y in years},
                        total=round(x.pnl.sum()), maxdd=round(dd), pf=round(w / l, 2) if l else np.inf,
                        worst=round(x.pnl.min())))
    s = pd.DataFrame(out); s.to_csv(OUT / f"sensex0{TAG}{YT}_summary.csv", index=False)
    print(s.to_string(index=False))
    print(f"expiry days {len(exps)}, no signal {nosig}, Breeze calls {calls}, "
          f"first {exps[0].date()} last {exps[-1].date()}, median OTM {t.otm_pts.median() if len(t) else '-'}, "
          f"median entry {t[t.version == 'No trail (stop at candle high)'].entry.median() if len(t) else '-'}")


if __name__ == "__main__":
    a = sys.argv[1:]
    if "--max" in a:
        i = a.index("--max"); MAXP = float(a[i + 1]); TAG = f"_max{int(MAXP)}"; a = a[:i] + a[i + 2:]
    run([int(y) for y in a])
