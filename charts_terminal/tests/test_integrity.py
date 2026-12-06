"""Phase 8 — data checks on history candles (integrity.clean) and their use in the history service."""
import calendar
import datetime as dt
import sys

import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")

from charts_terminal import integrity as I

DAY0 = calendar.timegm(dt.date(2026, 12, 4).timetuple())
NOW = DAY0 + 20 * 3600


def frame(rows):
    return pd.DataFrame(rows, columns=["t", "o", "h", "l", "c", "v", "oi"])


def m(hh, mm):
    return DAY0 + hh * 3600 + mm * 60


def test_clean_rules():
    df = frame([
        [m(9, 15), 100, 101, 99, 100.5, 10, 0],
        [m(9, 20), 100.5, 100.4, 99, 100.9, 5, 0],          # close above high -> high widened
        [m(9, 20), 100.5, 101.2, 99.5, 100.9, 7, 0],         # duplicate -> last wins
        [m(9, 10), 99, 99, 99, 99, 1, 0],                    # pre-open print -> dropped
        [m(15, 30), 100, 100, 100, 100, 0, 0],               # 15:30 index minute -> dropped
        [m(9, 25), 0, 101, 99, 100, 3, 0],                   # zero price -> dropped
        [m(9, 30), 101, 102, 100, 101, -4, 0],               # negative volume -> 0
        [NOW + 3600, 1, 1, 1, 1, 1, 0],                      # future -> dropped
    ])
    out, rep = I.clean(df, "NSE", intraday=True, now_ct=NOW)
    assert list(out["t"]) == [m(9, 15), m(9, 20), m(9, 30)]
    assert out.loc[1, "h"] == 101.2 and out.loc[1, "v"] == 7        # the later duplicate kept
    assert out.loc[2, "v"] == 0
    assert rep == {"bad_price": 1, "duplicate": 1, "future": 1, "off_session": 2, "neg_volume": 1}
    txt = I.describe(rep)
    assert txt.startswith("Data checks:") and "2 bars outside market hours dropped" in txt


def test_envelope_and_daily():
    df = frame([[DAY0, 4384.0, 4383.7, 4351.1, 4351.3, 1, 0]])           # HEROMOTOCO 29-May-2025 style
    out, rep = I.clean(df, "NSE", intraday=False, now_ct=NOW)
    assert rep == {"envelope": 1} and out.loc[0, "h"] == 4384.0 and out.loc[0, "l"] == 4351.1
    clean = frame([[DAY0, 10, 11, 9, 10, 1, 0]])
    out, rep = I.clean(clean, "NSE", intraday=False, now_ct=NOW)
    assert rep == {} and I.describe(rep) == "" and out.equals(clean)


def test_mcx_session():
    df = frame([[m(9, 0), 1, 1, 1, 1, 1, 0], [m(23, 50), 1, 1, 1, 1, 1, 0], [m(23, 55), 1, 1, 1, 1, 1, 0]])
    out, rep = I.clean(df, "MCX", intraday=True, now_ct=NOW + 86400)
    assert len(out) == 2 and rep == {"off_session": 1}


def test_history_uses_checks():
    from charts_terminal.history import LocalSource
    src = LocalSource()
    if not src.base_minutes(256265, "NIFTY 50", "INDEX"):
        return
    df = src.load(256265, "NIFTY 50", "INDEX")
    tod = df["t"] % 86400
    assert ((tod >= 9 * 3600 + 15 * 60) & (tod < 15 * 3600 + 30 * 60)).all()   # 15:30 minutes gone
    assert src.rep[256265].get("off_session", 0) > 0
    assert (df["h"] >= df[["o", "c"]].max(axis=1)).all() and (df["l"] <= df[["o", "c"]].min(axis=1)).all()
