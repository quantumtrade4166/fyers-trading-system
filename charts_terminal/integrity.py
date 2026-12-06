"""
charts_terminal/integrity.py — checks every batch of history candles before a chart sees it.

Rules (each one counted, and the count shown in the chart's source note when non-zero):
  * rows with a missing or non-positive price are dropped
  * duplicate timestamps: the last row wins; rows are put in time order
  * intraday bars outside the exchange session (e.g. the 15:30 index minute some vendors add,
    pre-open auction prints) are dropped — the chart's live ticks follow the same rule
  * high/low that do not contain open/close are widened to contain them (open and close are
    real trades, so the true high/low must include them)
  * negative volume is set to 0
  * bars stamped in the future are dropped
Nothing is invented: gaps stay gaps, no candle is ever added.
"""
from __future__ import annotations

import time

import numpy as np
import pandas as pd

from .config import IST_OFFSET, SESSION_CLOSE, SESSION_OPEN

LABELS = {
    "bad_price": "with a missing or non-positive price dropped",
    "duplicate": "duplicate timestamps merged",
    "off_session": "outside market hours dropped",
    "envelope": "with high/low widened to include open/close",
    "neg_volume": "with negative volume set to 0",
    "future": "stamped in the future dropped",
}


def session_s(exchange: str) -> tuple[int, int]:
    ex = exchange if exchange in SESSION_OPEN else "NSE"
    o, c = SESSION_OPEN[ex], SESSION_CLOSE[ex]
    return o[0] * 3600 + o[1] * 60, c[0] * 3600 + c[1] * 60


def clean(df: pd.DataFrame, exchange: str = "NSE", intraday: bool = True, now_ct: int | None = None):
    """df columns t,o,h,l,c,v[,oi] (t = chart seconds). Returns (clean df, {rule: count})."""
    rep: dict[str, int] = {}
    if df is None or df.empty:
        return df, rep
    n0 = len(df)
    px = df[["o", "h", "l", "c"]].to_numpy(float)
    ok = np.isfinite(px).all(axis=1) & (px > 0).all(axis=1)
    if not ok.all():
        rep["bad_price"] = int((~ok).sum())
        df = df[ok]
    if not df["t"].is_monotonic_increasing or df["t"].duplicated().any():
        d = int(df["t"].duplicated(keep="last").sum())
        if d:
            rep["duplicate"] = d
        df = df.drop_duplicates("t", keep="last").sort_values("t", kind="stable")
    now_ct = now_ct if now_ct is not None else int(time.time()) + IST_OFFSET
    fut = df["t"].to_numpy() > now_ct + 60
    if fut.any():
        rep["future"] = int(fut.sum())
        df = df[~fut]
    if intraday and len(df):
        op, cl = session_s(exchange)
        tod = df["t"].to_numpy() % 86400
        off = (tod < op) | (tod >= cl)
        if off.any():
            rep["off_session"] = int(off.sum())
            df = df[~off]
    if len(df):
        o, h, l, c = (df[k].to_numpy(float) for k in "ohlc")
        hi, lo = np.maximum.reduce([o, h, c]), np.minimum.reduce([o, l, c])
        bad = (hi != h) | (lo != l)
        if bad.any():
            rep["envelope"] = int(bad.sum())
            df = df.assign(h=hi, l=lo)
        if "v" in df and (df["v"].to_numpy() < 0).any():
            rep["neg_volume"] = int((df["v"].to_numpy() < 0).sum())
            df = df.assign(v=np.maximum(df["v"].to_numpy(), 0))
    if len(df) != n0 or rep:
        df = df.reset_index(drop=True)
    return df, rep


def describe(rep: dict) -> str:
    """'Data checks: 1 bar outside market hours dropped; 2 bars with high/low widened …'"""
    if not rep:
        return ""
    parts = [f"{n} bar{'s' if n != 1 else ''} {LABELS[k]}" for k, n in rep.items() if n]
    return "Data checks: " + "; ".join(parts) + "."


def merge(a: dict, b: dict) -> dict:
    out = dict(a)
    for k, v in b.items():
        out[k] = out.get(k, 0) + v
    return out
