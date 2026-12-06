"""
charts_terminal/aggregate.py — the timeframe engine.

Chart time `t` is IST wall-clock seconds (UTC epoch + 19,800), so `t % 86400` is the IST time
of day and `t - t % 86400` is IST midnight.

Rules (identical to static/js/core/tf.js — the browser extends live bars with the same rule):
  * intraday bars are anchored to the exchange session open (NSE 09:15): a 45-min bar is
    09:15-10:00, 10:00-10:45 ...; bars never cross midnight.
  * every timeframe is built from a Kite base interval that divides it exactly and shares the
    anchor (45m <- 15m, 2h/3h/4h <- 60m, 2m <- 1m, W/M <- day), so no bar is approximated.
  * weekly bars start Monday; monthly bars start on the 1st.
"""
from __future__ import annotations

import calendar
import datetime as dt
import re

import numpy as np
import pandas as pd

from .config import SESSION_OPEN

DAY = 86_400
_TF_RE = re.compile(r"^(\d+)?([SHDWM]?)$", re.I)

# The timeframes shown in the picker. Custom ones ("7", "20S", "6H", "2D") are also accepted.
STANDARD = ["1S", "5S", "15S", "30S", "1", "2", "3", "5", "10", "15", "30", "45",
            "60", "120", "180", "240", "D", "W", "M"]

# Kite interval name -> minutes, largest first
KITE_BASES = [("60minute", 60), ("30minute", 30), ("15minute", 15), ("10minute", 10),
              ("5minute", 5), ("3minute", 3), ("minute", 1)]


class TF:
    """A parsed timeframe. kind: 's' seconds, 'm' minutes, 'D' days, 'W' weeks, 'M' months."""
    __slots__ = ("kind", "n", "text")

    def __init__(self, kind: str, n: int, text: str):
        self.kind, self.n, self.text = kind, n, text

    @property
    def seconds(self) -> int:
        """Nominal bar length (for D/W/M an approximation used only for spacing maths)."""
        return {"s": self.n, "m": self.n * 60, "D": self.n * DAY,
                "W": self.n * 7 * DAY, "M": self.n * 30 * DAY}[self.kind]

    @property
    def intraday(self) -> bool:
        return self.kind in ("s", "m")

    def __repr__(self):
        return f"TF({self.text})"


def parse_tf(text: str) -> TF:
    s = str(text).strip().upper()
    m = _TF_RE.match(s)
    if not m or (m.group(1) is None and not m.group(2)):
        raise ValueError(f"bad timeframe {text!r}")
    n = int(m.group(1) or 1)
    unit = m.group(2) or ""
    if n <= 0:
        raise ValueError(f"bad timeframe {text!r}")
    if unit == "S":
        if 86400 % n and n > 60:
            raise ValueError("seconds timeframe must be ≤ 60 or divide a day")
        return TF("s", n, f"{n}S")
    if unit == "H":
        return TF("m", n * 60, str(n * 60))
    if unit == "D":
        return TF("D", n, "D" if n == 1 else f"{n}D")
    if unit == "W":
        return TF("W", n, "W" if n == 1 else f"{n}W")
    if unit == "M":
        return TF("M", n, "M" if n == 1 else f"{n}M")
    if n >= 1440:
        raise ValueError("use D for daily bars")
    return TF("m", n, str(n))


def kite_base(tf: TF) -> tuple[str, int] | None:
    """The Kite history interval to build `tf` from exactly, or None for seconds (live only)."""
    if tf.kind == "s":
        return None
    if tf.kind in ("D", "W", "M"):
        return ("day", 1440)
    for name, mins in KITE_BASES:
        if tf.n % mins == 0:
            return (name, mins)
    return ("minute", 1)


def session_open_s(exchange: str) -> int:
    h, m = SESSION_OPEN.get((exchange or "NSE").upper(), (9, 15))
    return h * 3600 + m * 60


def bucket_array(t: np.ndarray, tf: TF, exchange: str = "NSE") -> np.ndarray:
    """Bar start time for every chart time in `t` (int64 seconds, IST wall clock)."""
    t = np.asarray(t, dtype=np.int64)
    day0 = t - np.mod(t, DAY)
    if tf.kind == "s":
        return t - np.mod(t, tf.n)
    if tf.kind == "m":
        size = tf.n * 60
        op = session_open_s(exchange)
        tod = t - day0
        k = np.floor_divide(tod - op, size)
        return day0 + op + k * size
    if tf.kind == "D":
        if tf.n == 1:
            return day0
        days = day0 // DAY
        return (days - np.mod(days, tf.n)) * DAY      # n-day bars from the epoch (rarely used)
    if tf.kind == "W":
        days = day0 // DAY
        weekday = np.mod(days + 3, 7)                  # 1970-01-01 was a Thursday; Monday = 0
        start = days - weekday
        if tf.n > 1:                                   # n-week bars counted from Mon 1970-01-05
            wk = np.floor_divide(start - 4, 7)
            start = 4 + (wk - np.mod(wk, tf.n)) * 7
        return start * DAY
    if tf.kind == "M":
        d = pd.to_datetime(day0, unit="s")
        mi = d.year.to_numpy() * 12 + d.month.to_numpy() - 1
        mi = mi - np.mod(mi, tf.n)
        first = pd.to_datetime({"year": mi // 12, "month": mi % 12 + 1, "day": 1})
        return (first.to_numpy().astype("datetime64[s]").astype(np.int64))
    raise ValueError(tf)


def aggregate(df: pd.DataFrame, tf: TF, exchange: str = "NSE") -> pd.DataFrame:
    """OHLCV(+oi) bars with column t (chart seconds) -> bars of timeframe `tf`.

    Input must be sorted by t and be of a base that divides `tf` (see kite_base).
    Output columns: t, o, h, l, c, v, oi (oi only if present in the input).
    """
    if df.empty:
        return df.copy()
    b = bucket_array(df["t"].to_numpy(), tf, exchange)
    g = df.assign(_b=b).groupby("_b", sort=True)
    out = pd.DataFrame({
        "t": g["t"].first().index.to_numpy(dtype=np.int64),
        "o": g["o"].first().to_numpy(),
        "h": g["h"].max().to_numpy(),
        "l": g["l"].min().to_numpy(),
        "c": g["c"].last().to_numpy(),
        "v": g["v"].sum().to_numpy(),
    })
    if "oi" in df.columns:
        out["oi"] = g["oi"].last().to_numpy()
    return out


def to_chart_time(ts) -> int:
    """A tz-aware datetime / pandas Timestamp -> chart seconds (IST wall clock as epoch)."""
    if isinstance(ts, pd.Timestamp):
        ts = ts.to_pydatetime()
    if ts.tzinfo is None:                      # naive = already IST wall clock
        return calendar.timegm(ts.timetuple())
    return int(ts.timestamp()) + 19_800


def chart_time_to_ist(t: int) -> dt.datetime:
    return dt.datetime(1970, 1, 1) + dt.timedelta(seconds=int(t))
