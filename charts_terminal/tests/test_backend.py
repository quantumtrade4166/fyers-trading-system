"""Offline tests for the charts terminal backend (no broker, no network)."""
import calendar
import datetime as dt

import numpy as np
import pandas as pd
import pytest

from charts_terminal import aggregate as A
from charts_terminal.instruments import build, search
from charts_terminal.live import LiveHub
from charts_terminal.store import Store


def ct(y, mo, d, h=0, mi=0, s=0):
    return calendar.timegm((y, mo, d, h, mi, s))


def minute_bars(day, start=(9, 15), end=(15, 29), seed=1):
    rng = np.random.default_rng(seed)
    t0 = ct(*day, *start)
    n = (end[0] * 60 + end[1]) - (start[0] * 60 + start[1]) + 1
    t = t0 + np.arange(n) * 60
    c = 100 + np.cumsum(rng.normal(0, 0.2, n))
    o = np.r_[100, c[:-1]]
    h = np.maximum(o, c) + 0.1
    l = np.minimum(o, c) - 0.1
    v = rng.integers(100, 1000, n)
    return pd.DataFrame({"t": t, "o": o, "h": h, "l": l, "c": c, "v": v, "oi": np.arange(n)})


# ── timeframes ──
def test_parse_tf():
    assert A.parse_tf("45").n == 45 and A.parse_tf("45").kind == "m"
    assert A.parse_tf("4H").text == "240"
    assert A.parse_tf("5s").kind == "s"
    assert A.parse_tf("D").kind == "D" and A.parse_tf("W").kind == "W" and A.parse_tf("M").kind == "M"
    for bad in ("", "0", "abc", "1440"):
        with pytest.raises(ValueError):
            A.parse_tf(bad)


def test_kite_base_divides_exactly():
    for tf in ["1", "2", "3", "5", "10", "15", "30", "45", "60", "120", "180", "240", "7", "20"]:
        name, mins = A.kite_base(A.parse_tf(tf))
        assert int(tf) % mins == 0
    assert A.kite_base(A.parse_tf("45")) == ("15minute", 15)
    assert A.kite_base(A.parse_tf("240")) == ("60minute", 60)
    assert A.kite_base(A.parse_tf("W")) == ("day", 1440)
    assert A.kite_base(A.parse_tf("5S")) is None


def test_45min_anchored_to_session_open():
    df = minute_bars((2026, 12, 4))
    out = A.aggregate(df, A.parse_tf("45"))
    starts = [A.chart_time_to_ist(t).strftime("%H:%M") for t in out["t"]]
    assert starts[:3] == ["09:15", "10:00", "10:45"]
    assert starts[-1] == "15:15"                     # 09:15 + 8x45 = 15:15 (partial bar to 15:29)
    first = df[df["t"] < ct(2026, 12, 4, 10, 0)]
    r = out.iloc[0]
    assert r.o == first.o.iloc[0] and r.c == first.c.iloc[-1]
    assert r.h == first.h.max() and r.l == first.l.min() and r.v == first.v.sum()
    assert r.oi == first.oi.iloc[-1]
    assert out.v.sum() == df.v.sum()


def test_45_from_15_equals_45_from_1():
    df = minute_bars((2026, 12, 4), seed=7)
    m15 = A.aggregate(df, A.parse_tf("15"))
    a = A.aggregate(m15, A.parse_tf("45")).reset_index(drop=True)
    b = A.aggregate(df, A.parse_tf("45")).reset_index(drop=True)
    pd.testing.assert_frame_equal(a, b)


def test_hourly_and_4h():
    df = minute_bars((2026, 12, 4))
    h1 = A.aggregate(df, A.parse_tf("60"))
    assert [A.chart_time_to_ist(t).strftime("%H:%M") for t in h1.t] == \
        ["09:15", "10:15", "11:15", "12:15", "13:15", "14:15", "15:15"]
    h4 = A.aggregate(h1, A.parse_tf("240"))
    assert [A.chart_time_to_ist(t).strftime("%H:%M") for t in h4.t] == ["09:15", "13:15"]


def test_mcx_anchor_0900():
    df = minute_bars((2026, 12, 4), start=(9, 0), end=(10, 0))
    out = A.aggregate(df, A.parse_tf("45"), "MCX")
    assert A.chart_time_to_ist(out.t.iloc[0]).strftime("%H:%M") == "09:00"
    assert A.chart_time_to_ist(out.t.iloc[1]).strftime("%H:%M") == "09:45"


def test_weekly_monday_and_monthly_first():
    days = pd.date_range("2026-11-02", "2026-12-04", freq="B")
    t = np.array([calendar.timegm(d.timetuple()) for d in days])
    df = pd.DataFrame({"t": t, "o": 1.0, "h": 2.0, "l": 0.5, "c": 1.5, "v": 10})
    w = A.aggregate(df, A.parse_tf("W"))
    assert all(A.chart_time_to_ist(x).weekday() == 0 for x in w.t)
    assert len(w) == 5 and w.v.tolist() == [50, 50, 50, 50, 50]
    m = A.aggregate(df, A.parse_tf("M"))
    assert [A.chart_time_to_ist(x).strftime("%Y-%m-%d") for x in m.t] == ["2026-11-01", "2026-12-01"]


def test_chart_time_is_ist_wall_clock():
    ist = dt.timezone(dt.timedelta(hours=5, minutes=30))
    t = A.to_chart_time(dt.datetime(2026, 12, 4, 9, 15, tzinfo=ist))
    assert A.chart_time_to_ist(t) == dt.datetime(2026, 12, 4, 9, 15)
    assert A.to_chart_time(pd.Timestamp("2026-12-04 09:15")) == t


# ── instruments ──
NSE = """instrument_token,exchange_token,tradingsymbol,name,last_price,expiry,strike,tick_size,lot_size,instrument_type,segment,exchange
738561,2885,RELIANCE,RELIANCE INDUSTRIES,0,,0,0.1,1,EQ,NSE,NSE
341249,1333,HDFCBANK,HDFC BANK,0,,0,0.05,1,EQ,NSE,NSE
256265,1001,NIFTY 50,,0,,0,0,0,EQ,INDICES,NSE
"""
NFO = """instrument_token,exchange_token,tradingsymbol,name,last_price,expiry,strike,tick_size,lot_size,instrument_type,segment,exchange
1,1,RELIANCE26DECFUT,"RELIANCE",0,2026-12-29,0,0.1,500,FUT,NFO-FUT,NFO
2,2,RELIANCE27JANFUT,"RELIANCE",0,2027-01-25,0,0.1,500,FUT,NFO-FUT,NFO
3,3,RELIANCE26DEC1500CE,"RELIANCE",0,2026-12-29,1500,0.05,500,CE,NFO-OPT,NFO
4,4,RELIANCE26DEC1500PE,"RELIANCE",0,2026-12-29,1500,0.05,500,PE,NFO-OPT,NFO
5,5,NIFTY26DECFUT,"NIFTY",0,2026-12-29,0,0.1,65,FUT,NFO-FUT,NFO
6,6,NIFTY26D0826000CE,"NIFTY",0,2026-12-08,26000,0.05,65,CE,NFO-OPT,NFO
7,7,OLDCO26NOVFUT,"OLDCO",0,2026-11-25,0,0.1,100,FUT,NFO-FUT,NFO
"""


def test_master_universe_and_search():
    m = build({"NSE": NSE, "NFO": NFO}, "2026-12-06")
    assert m.fno_stocks == ["RELIANCE"]              # NIFTY is an index, HDFCBANK has no futures
    assert 7 not in m.by_token                        # expired contract dropped
    assert [i.symbol for i in search(m, "reliance fut")] == ["RELIANCE26DECFUT", "RELIANCE27JANFUT"]
    assert search(m, "RELIANCE")[0].kind == "EQ"
    assert [i.token for i in search(m, "reliance 1500 pe")] == [4]
    assert [i.token for i in search(m, "nifty 26000 ce")] == [6]
    assert search(m, "NIFTY")[0].kind == "INDEX"
    assert search(m, "hdfc bank")[0].symbol == "HDFCBANK"


# ── live hub ──
def test_live_ticks_volume_deltas_and_seconds():
    hub = LiveHub(connect=False)
    hub.acquire([99])
    base = dt.datetime(2026, 12, 4, 9, 15, 0)
    def tick(sec, p, cum):
        return {"instrument_token": 99, "last_price": p, "volume_traded": cum,
                "exchange_timestamp": base + dt.timedelta(seconds=sec), "ohlc": {"close": 100}}
    hub.on_ticks([tick(0, 101, 1000), tick(0, 102, 1010), tick(1, 101.5, 1030), tick(6, 103, 1030)])
    d = hub.drain()[99]
    assert [x[2] for x in d[0]] == [0, 10, 20, 0]          # first tick = baseline, never a fake spike
    assert d[1]["chg"] == 3 and d[1]["chgp"] == 3.0
    s5 = hub.seconds(99, 5)["bars"]
    assert len(s5) == 2 and s5[0][1:6] == [101, 102, 101, 101.5, 30]
    vap = dict((r[0], (r[1], r[2])) for r in hub.vap(99)["rows"])
    assert vap[102.0] == (10, 0) and vap[101.5] == (0, 20)
    assert hub.drain() == {}


def test_budget_refuses_beyond_cap(monkeypatch):
    import charts_terminal.live as L
    monkeypatch.setattr(L, "MAX_LIVE_TOKENS", 3)
    hub = LiveHub(connect=False)
    assert hub.acquire([1, 2, 3]) == []
    assert hub.acquire([4]) == [4]
    hub.release([1])
    assert hub.acquire([1]) == []                        # already in today's budget


# ── store ──
def test_store_isolates_users(tmp_path):
    s = Store(tmp_path / "t.db")
    s.put("a@x", "watchlist", "main", {"items": [1]})
    s.put("b@x", "watchlist", "main", {"items": [2]})
    assert s.get("a@x", "watchlist", "main") == {"items": [1]}
    assert s.get("b@x", "watchlist", "main") == {"items": [2]}
    assert [r["key"] for r in s.list("a@x", "watchlist")] == ["main"]
    assert s.delete("a@x", "watchlist", "main") and s.get("a@x", "watchlist", "main") is None
    with pytest.raises(ValueError):
        s.put("a@x", "bogus", "k", {})
