"""Indicator maths (static/js/ind/calc.js) checked against an independent pandas implementation
on real RELIANCE 5-minute bars. Needs node on PATH (skipped otherwise)."""
import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT.parent / "data" / "NSE_RELIANCE_EQ" / "2025" / "ohlcv_5min.parquet"
N = 3000

pytestmark = pytest.mark.skipif(shutil.which("node") is None or not DATA.exists(), reason="node or data missing")


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    df = pd.read_parquet(DATA)
    if "datetime" in df.columns:
        df = df.set_index("datetime")
    df = df.sort_index().iloc[:N]
    idx = pd.DatetimeIndex(df.index)
    if idx.tz is not None:
        idx = idx.tz_convert("Asia/Kolkata").tz_localize(None)
    t = (idx.astype("int64") // 10**9).astype(int)            # IST wall clock as epoch (chart time)
    bars = {"t": t.tolist(), "o": df.open.tolist(), "h": df.high.tolist(), "l": df.low.tolist(),
            "c": df.close.tolist(), "v": df.volume.astype(float).tolist()}
    f = tmp_path_factory.mktemp("ind") / "bars.json"
    f.write_text(json.dumps(bars))
    res = subprocess.run(["node", str(ROOT / "static" / "tests" / "run_calc.mjs"), str(f)],
                         capture_output=True, text=True, check=True)
    js = json.loads(res.stdout)
    frame = pd.DataFrame({k: bars[k] for k in "ohlcv"}, index=pd.to_datetime(bars["t"], unit="s"))
    return frame, js


# ── independent reference implementations ─────────────────────────────────────
def seeded(x, n, alpha):
    x = np.asarray(x, float)
    out = np.full(len(x), np.nan)
    valid = np.where(~np.isnan(x))[0]
    if len(valid) < n:
        return out
    s = valid[0]
    out[s + n - 1] = x[s:s + n].mean()
    for i in range(s + n, len(x)):
        out[i] = alpha * x[i] + (1 - alpha) * out[i - 1]
    return out


def ema(x, n): return seeded(x, n, 2 / (n + 1))
def rma(x, n): return seeded(x, n, 1 / n)
def sma(x, n): return pd.Series(x).rolling(n).mean().to_numpy()


def wma(x, n):
    w = np.arange(1, n + 1)
    return pd.Series(x).rolling(n).apply(lambda a: (a * w).sum() / w.sum(), raw=True).to_numpy()


def tr(d):
    pc = d.c.shift()
    t = pd.concat([d.h - d.l, (d.h - pc).abs(), (d.l - pc).abs()], axis=1).max(axis=1)
    t.iloc[0] = d.h.iloc[0] - d.l.iloc[0]
    return t.to_numpy()


def ref_all(d):
    c, h, l, v = d.c.to_numpy(), d.h.to_numpy(), d.l.to_numpy(), d.v.to_numpy()
    hlc3 = (h + l + c) / 3
    r = {}
    r["sma"] = {"ma": sma(c, 9)}
    r["ema"] = {"ma": ema(c, 9)}
    r["wma"] = {"ma": wma(c, 9)}
    # VWAP per day + 1 stdev bands
    day = d.index.normalize()
    pv = pd.Series(hlc3 * v).groupby(day).cumsum(); vv = pd.Series(v).groupby(day).cumsum()
    p2 = pd.Series(hlc3 * hlc3 * v).groupby(day).cumsum()
    pv.index = vv.index = p2.index = range(len(c))
    m = (pv / vv).to_numpy(); sd = np.sqrt(np.maximum(0, (p2 / vv).to_numpy() - m * m))
    r["vwap"] = {"vwap": m, "up": m + sd, "dn": m - sd}
    # RSI + SMA(14) of it
    dlt = np.diff(c, prepend=np.nan)
    ag, al = rma(np.where(np.isnan(dlt), np.nan, np.maximum(dlt, 0)), 14), rma(np.where(np.isnan(dlt), np.nan, np.maximum(-dlt, 0)), 14)
    rsi = np.where(al == 0, 100, np.where(ag == 0, 0, 100 - 100 / (1 + ag / np.where(al == 0, 1, al))))
    rsi = np.where(np.isnan(ag), np.nan, rsi)
    r["rsi"] = {"rsi": rsi, "ma": sma(rsi, 14)}
    mac = ema(c, 12) - ema(c, 26); sig = ema(mac, 9)
    r["macd"] = {"macd": mac, "signal": sig, "hist": mac - sig}
    hh, ll = pd.Series(h).rolling(14).max().to_numpy(), pd.Series(l).rolling(14).min().to_numpy()
    k = 100 * (c - ll) / (hh - ll)
    r["stoch"] = {"k": k, "d": sma(k, 3)}
    ma20 = pd.Series(hlc3).rolling(20)
    md = ma20.apply(lambda a: np.abs(a - a.mean()).mean(), raw=True).to_numpy()
    r["cci"] = {"cci": (hlc3 - ma20.mean().to_numpy()) / (0.015 * md)}
    r["roc"] = {"roc": 100 * (c - np.roll(c, 9)) / np.roll(c, 9)}
    r["roc"]["roc"][:9] = np.nan
    r["willr"] = {"r": -100 * (hh - c) / (hh - ll)}
    bm, bs = sma(c, 20), pd.Series(c).rolling(20).std(ddof=0).to_numpy()
    r["bb"] = {"basis": bm, "upper": bm + 2 * bs, "lower": bm - 2 * bs}
    t_ = tr(d)
    r["atr"] = {"atr": rma(t_, 14)}
    kb, ka = ema(c, 20), rma(t_, 10)
    r["kc"] = {"basis": kb, "upper": kb + 2 * ka, "lower": kb - 2 * ka}
    du, dl_ = pd.Series(h).rolling(20).max().to_numpy(), pd.Series(l).rolling(20).min().to_numpy()
    r["dc"] = {"upper": du, "lower": dl_, "basis": (du + dl_) / 2}
    r["obv"] = {"obv": np.cumsum(np.sign(np.diff(c, prepend=c[0])) * v)}
    es, el_ = ema(v, 5), ema(v, 10)
    r["volosc"] = {"osc": 100 * (es - el_) / el_}
    ch = np.diff(hlc3, prepend=np.nan)
    pos = pd.Series(np.where(np.isnan(ch), np.nan, np.where(ch > 0, hlc3 * v, 0))).rolling(14).sum().to_numpy()
    neg = pd.Series(np.where(np.isnan(ch), np.nan, np.where(ch < 0, hlc3 * v, 0))).rolling(14).sum().to_numpy()
    r["mfi"] = {"mfi": np.where(neg == 0, 100, 100 - 100 / (1 + pos / np.where(neg == 0, 1, neg)))}
    r["mfi"]["mfi"][np.isnan(pos)] = np.nan
    rng = h - l
    mfm = np.where(rng == 0, 0, ((c - l) - (h - c)) / np.where(rng == 0, 1, rng))
    r["ad"] = {"ad": np.cumsum(mfm * v)}
    r["cmf"] = {"cmf": pd.Series(mfm * v).rolling(20).sum().to_numpy() / pd.Series(v).rolling(20).sum().to_numpy()}
    # DMI / ADX
    up, dn = np.diff(h, prepend=np.nan), -np.diff(l, prepend=np.nan)
    pdm = np.where(np.isnan(up), np.nan, np.where((up > dn) & (up > 0), up, 0))
    mdm = np.where(np.isnan(dn), np.nan, np.where((dn > up) & (dn > 0), dn, 0))
    trr = rma(t_, 14)
    plus, minus = 100 * rma(pdm, 14) / trr, 100 * rma(mdm, 14) / trr
    s = plus + minus
    r["adx"] = {"plus": plus, "minus": minus, "adx": rma(100 * np.abs(plus - minus) / np.where(s == 0, 1, s), 14)}
    mid = lambda n: (pd.Series(h).rolling(n).max() + pd.Series(l).rolling(n).min()).to_numpy() / 2
    tk, kj = mid(9), mid(26)
    r["ichimoku"] = {"tenkan": tk, "kijun": kj, "spanA": (tk + kj) / 2, "spanB": mid(52), "lag": c}
    # Supertrend (10, 3), reference script logic
    a = rma(t_, 10); n = len(c); up_l = np.full(n, np.nan); dn_l = np.full(n, np.nan)
    lo_p = hi_p = 0.0; st_p = np.nan; dirs = np.full(n, np.nan); line = np.full(n, np.nan)
    for i in range(n):
        if np.isnan(a[i]):
            continue
        lo, hi = (h[i] + l[i]) / 2 - 3 * a[i], (h[i] + l[i]) / 2 + 3 * a[i]
        lo = lo if (lo > lo_p or c[i - 1] < lo_p) else lo_p
        hi = hi if (hi < hi_p or c[i - 1] > hi_p) else hi_p
        if np.isnan(st_p):
            dr = -1
        elif st_p == hi_p:
            dr = 1 if c[i] > hi else -1
        else:
            dr = -1 if c[i] < lo else 1
        st = lo if dr == 1 else hi
        line[i], dirs[i] = st, dr
        lo_p, hi_p, st_p = lo, hi, st
    r["supertrend"] = {"up": np.where(dirs == 1, line, np.nan), "dn": np.where(dirs == -1, line, np.nan), "dir": dirs}
    return r


def test_indicators_match_reference(run):
    d, js = run
    ref = ref_all(d)
    checked = 0
    for ind, plots in ref.items():
        for pid, want in plots.items():
            got = np.array([np.nan if x is None else x for x in js[ind][pid]], float)
            want = np.asarray(want, float)
            # same warm-up (NaN) pattern, then same values
            assert np.array_equal(np.isnan(got), np.isnan(want)), f"{ind}.{pid}: warm-up differs " \
                f"(js first {np.argmax(~np.isnan(got))}, ref first {np.argmax(~np.isnan(want))})"
            m = ~np.isnan(want)
            np.testing.assert_allclose(got[m], want[m], rtol=1e-7, atol=1e-7, err_msg=f"{ind}.{pid}")
            checked += 1
    assert checked == 42          # every plot of every indicator except PSAR (checked below)


def test_psar_basic_properties(run):
    d, js = run
    sar = np.array([np.nan if x is None else x for x in js["psar"]["sar"]], float)
    h, l = d.h.to_numpy(), d.l.to_numpy()
    assert np.isnan(sar[0]) and not np.isnan(sar[1:]).any()
    # SAR never sits inside the bar it is plotted on except on a flip bar, where it jumps to the extreme
    inside = (sar[1:] > l[1:]) & (sar[1:] < h[1:])
    assert inside.mean() < 0.01
