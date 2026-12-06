"""Volume profile maths (static/js/vp/calc.js): a hand-worked case and every daily session of real
RELIANCE 5-minute bars against an independent Python implementation. Needs node (skipped otherwise)."""
import json
import math
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT.parent / "data" / "NSE_RELIANCE_EQ" / "2025" / "ohlcv_5min.parquet"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node missing")


def node(payload, tmp_path):
    f = tmp_path / "in.json"
    f.write_text(json.dumps(payload))
    r = subprocess.run(["node", str(ROOT / "static" / "tests" / "run_vp.mjs"), str(f)], capture_output=True, text=True, check=True)
    return json.loads(r.stdout)


def test_hand_case(tmp_path):
    # rows 100-101, 101-102, ... 109-110
    bars = {"o": [101, 106, 103], "h": [110, 104.5, 104], "l": [100, 104.5, 102], "c": [105, 104, 103], "v": [1000, 500, 200]}
    r = node({"case": 1, "grid": {"lo": 100, "hi": 110, "mode": "rows", "size": 10}, "bars": bars, "pct": 0.7}, tmp_path)
    assert r["grid"] == {"lo": 100, "step": 1, "n": 10}
    assert r["up"] == pytest.approx([100, 100, 200, 200, 100, 100, 100, 100, 100, 100])
    assert r["dn"] == pytest.approx([0, 0, 0, 0, 500, 0, 0, 0, 0, 0])
    # POC row 4 (600); then 200 below, 200 below, then a 100/100 tie adds both -> rows 1..5 hold 1200 >= 1190
    assert r["va"]["poc"] == 4 and r["va"]["lo"] == 1 and r["va"]["hi"] == 5
    assert r["va"]["acc"] == pytest.approx(1200)


def ref_profile(o, h, l, c, v, lo, step, n):
    up, dn = np.zeros(n), np.zeros(n)
    for k in range(len(v)):
        if v[k] <= 0:
            continue
        tgt = up if c[k] >= o[k] else dn
        row = lambda p: min(n - 1, max(0, math.floor((p - lo) / step)))
        if h[k] <= l[k] or row(l[k]) == row(h[k]):
            tgt[row(c[k] if h[k] <= l[k] else l[k])] += v[k]
            continue
        edges = lo + np.arange(n + 1) * step
        ov = np.clip(np.minimum(edges[1:], h[k]) - np.maximum(edges[:-1], l[k]), 0, None)
        tgt += v[k] * ov / (h[k] - l[k])
    return up, dn


def ref_va(tot, pct):
    poc = int(np.argmax(tot))
    ties = np.flatnonzero(tot == tot[poc])
    poc = int(ties[np.argmin(np.abs(ties - (len(tot) - 1) / 2))])
    lo = hi = poc
    acc, target = tot[poc], pct * tot.sum()
    while acc < target and (lo > 0 or hi < len(tot) - 1):
        a = tot[hi + 1] if hi < len(tot) - 1 else -1
        b = tot[lo - 1] if lo > 0 else -1
        if a > b:
            hi += 1; acc += a
        elif b > a:
            lo -= 1; acc += b
        else:
            hi += 1; acc += a
            if lo > 0:
                lo -= 1; acc += b
    return poc, lo, hi


@pytest.mark.skipif(not DATA.exists(), reason="data missing")
def test_sessions_match_reference(tmp_path):
    df = pd.read_parquet(DATA)
    if "datetime" in df.columns:
        df = df.set_index("datetime")
    df = df.sort_index().iloc[:3000]
    idx = pd.DatetimeIndex(df.index)
    if idx.tz is not None:
        idx = idx.tz_convert("Asia/Kolkata").tz_localize(None)
    t = (idx.astype("int64") // 10**9).astype(int).tolist()
    B = {"t": t, "o": df.open.tolist(), "h": df.high.tolist(), "l": df.low.tolist(), "c": df.close.tolist(), "v": df.volume.astype(float).tolist()}
    out = node(B, tmp_path)
    days = pd.Series(range(len(t))).groupby(idx.normalize()).agg(["min", "max"])
    assert len(out) == 2 * len(days)
    o, h, l, c, v = (np.array(B[k]) for k in "ohlcv")
    for s in out:
        i0, i1 = s["i0"], s["i1"]
        lo_p, hi_p = l[i0:i1 + 1].min(), h[i0:i1 + 1].max()
        if s["mode"] == "rows":
            assert s["n"] == 24 and s["lo"] == pytest.approx(lo_p) and s["step"] == pytest.approx((hi_p - lo_p) / 24)
        else:                                     # 10 ticks of 0.1 = 1.0 per row, rows aligned to multiples of 1.0
            assert s["step"] == pytest.approx(1.0) and s["lo"] == pytest.approx(math.floor(lo_p + 1e-9))
            assert s["lo"] + s["n"] * s["step"] > hi_p >= s["lo"] + (s["n"] - 1) * s["step"] - 1e-9
        up, dn = ref_profile(o[i0:i1 + 1], h[i0:i1 + 1], l[i0:i1 + 1], c[i0:i1 + 1], v[i0:i1 + 1], s["lo"], s["step"], s["n"])
        np.testing.assert_allclose(s["up"], up, rtol=1e-9, atol=1e-6)
        np.testing.assert_allclose(s["dn"], dn, rtol=1e-9, atol=1e-6)
        assert sum(s["up"]) + sum(s["dn"]) == pytest.approx(v[i0:i1 + 1].sum())       # no volume lost
        poc, lo, hi = ref_va(up + dn, 0.7)
        assert s["poc"] == pytest.approx(s["lo"] + (poc + 0.5) * s["step"])
        assert s["val"] == pytest.approx(s["lo"] + lo * s["step"])
        assert s["vah"] == pytest.approx(s["lo"] + (hi + 1) * s["step"])
        assert (up + dn)[lo:hi + 1].sum() >= 0.7 * (up + dn).sum() - 1e-6
