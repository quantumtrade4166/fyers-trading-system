"""Phase 6 — F&O manager: sectors, universe changes, board rows, previous-session OI, chain quotes.
Uses a fake Kite client (no token needed) on top of the real instrument master."""
import datetime as dt
import sys
import time

import pandas as pd
import pytest

sys.stdout.reconfigure(encoding="utf-8")

from charts_terminal import fno as F
from charts_terminal.instruments import InstrumentStore


def test_parse_sectors():
    t = "Company Name,Industry,Symbol,Series,ISIN Code\nReliance Industries Ltd.,Oil Gas & Consumable Fuels,RELIANCE,EQ,X\nBad,,NOIND,EQ,Y\n"
    assert F.parse_sectors(t) == {"RELIANCE": "Oil Gas & Consumable Fuels"}


def test_universe_changes():
    assert F.universe_changes(["A", "B", "C"], ["B", "C", "D"]) == {"added": ["A"], "removed": ["D"]}
    assert F.universe_changes(["A"], None)["previous"] is None


def test_prev_session_oi():
    c = [["2026-12-01", 100], ["2026-12-02", 120], ["2026-12-03", 150]]
    assert F.prev_session_oi(c, "2026-12-03") == 120      # live day: yesterday's close OI
    assert F.prev_session_oi(c, "2026-12-04") == 150
    assert F.prev_session_oi(c, "2026-12-01") is None
    assert F.prev_session_oi([], "2026-12-03") is None


def test_board_row():
    eq = {"last_price": 110.0, "ohlc": {"open": 101, "high": 112, "low": 99, "close": 100.0}, "volume": 5000,
          "last_trade_time": dt.datetime(2026, 12, 4, 15, 29, 59)}
    fut = {"last_price": 111.0, "oi": 1_200}
    r = F.board_row(eq, fut, 1_000)
    assert (r["ltp"], r["chg"], r["chgp"], r["o"], r["h"], r["l"], r["pc"], r["v"]) == (110.0, 10.0, 10.0, 101, 112, 99, 100.0, 5000)
    assert (r["oi"], r["oi_chg"], r["oi_chgp"]) == (1200, 200, 20.0)
    assert r["t"] == int(dt.datetime(2026, 12, 4, 15, 29, 59, tzinfo=dt.timezone.utc).timestamp())
    r = F.board_row(eq, fut, None)                         # previous OI unknown -> no made-up change
    assert r["oi"] == 1200 and r["oi_chg"] is None and r["oi_chgp"] is None
    r = F.board_row(None, None, None)
    assert all(v is None for v in r.values())


class FakeKite:
    """Quotes: every equity at 100 + i, future OI 10_000 + i; daily OI candles end yesterday."""
    def __init__(self, m):
        self.m, self.calls, self.error = m, 0, ""
        self.last = dt.datetime(2026, 12, 4, 15, 29, 0)

    def client(self):
        return self

    def quote(self, keys):
        self.calls += 1
        assert len(keys) <= 500
        out = {}
        for n, k in enumerate(keys):
            ex, sym = k.split(":", 1)
            if ex == "NFO" and sym.endswith("FUT"):
                out[k] = {"last_price": 200.0, "oi": 10_000 + n, "ohlc": {"close": 199.0}}
            else:
                out[k] = {"last_price": 100.0 + n, "ohlc": {"open": 99, "high": 120, "low": 98, "close": 100.0},
                          "volume": 1000 * n, "last_trade_time": self.last}
        return out

    def fetch(self, token, interval, start, end):
        t = [int(dt.datetime(2026, 12, d, tzinfo=dt.timezone.utc).timestamp()) for d in (2, 3, 4)]
        return pd.DataFrame({"t": t, "oi": [8_000, 9_000, 10_000]})


@pytest.fixture(scope="module")
def store():
    return InstrumentStore()


def test_board_with_fake_kite(store, tmp_path, monkeypatch):
    monkeypatch.setattr(F, "MASTER", tmp_path)
    m = store.master()
    k = FakeKite(m)
    mgr = F.FnoManager(store, k)
    b = mgr.board()
    assert b["source"] == "kite-quote" and len(b["rows"]) == len(m.fno_stocks) > 100
    assert k.calls == 1                                   # equities + futures fit in one call
    mgr._oi_thread.join(timeout=60)
    mgr._board_t = 0
    b = mgr.board()
    sym = m.fno_stocks[0]
    r = b["rows"][sym]
    assert r["ltp"] == 100.0 and r["chgp"] == 0.0
    # session date 2026-12-04 -> previous session close OI is the 2026-12-03 candle (9,000)
    assert r["oi"] == 10_000 + len(m.fno_stocks) and r["oi_chg"] == r["oi"] - 9_000
    assert b["note"] == ""
    # cached for QUOTE_MIN_S: no second call
    n = k.calls; mgr.board(); assert k.calls == n


def test_board_offline(store):
    class Off:
        error = "Kite token is from 2026-09-10"
        def client(self): return None
    import datetime as _dt
    mgr = F.FnoManager(store, Off())
    mgr.eod = type("NoEod", (), {"equity_quotes": lambda s: None, "future_quotes": lambda s: None})()
    b = mgr.board()
    assert b["rows"] == {} and b["source"] is None and "2026-09-10" in b["note"]
    # NSE's end-of-day files available: closing prices, labelled, never "kite-quote"
    m = store.master()
    sym = m.fno_stocks[0]
    fut = m.derivs[sym]["fut"][0]
    d = _dt.date(2026, 12, 4)
    eq = {sym: {"last_price": 110.0, "ohlc": {"open": 100, "high": 111, "low": 99, "close": 100.0}, "volume": 5}}
    fq = {(sym, fut.expiry): {"last_price": 111.0, "oi": 2000, "prev_oi": 1600}}
    mgr = F.FnoManager(store, Off())
    mgr.eod = type("Eod", (), {"equity_quotes": lambda s: (d, eq), "future_quotes": lambda s: (d, fq)})()
    b = mgr.board()
    r = b["rows"][sym]
    assert b["source"] == "nse-eod" and "NSE end-of-day close 04-Dec-2026" in b["note"] and "not live" in b["note"]
    assert r["ltp"] == 110.0 and r["chgp"] == 10.0 and r["oi"] == 2000 and r["oi_chg"] == 400


def test_universe_and_chain(store, tmp_path, monkeypatch):
    monkeypatch.setattr(F, "MASTER", tmp_path)
    mgr = F.FnoManager(store, FakeKite(store.master()))
    monkeypatch.setattr(mgr, "sectors", lambda: {"map": {"RELIANCE": "Oil Gas"}, "date": "x", "source": "test"})
    m = store.master()
    day = m.files["NFO"]["date"]
    prev = [s for s in m.fno_stocks if s != "RELIANCE"] + ["ZZZGONE"]
    (tmp_path / "fno_universe_2000-01-01.json").write_text(__import__("json").dumps(prev))
    u = mgr.universe()
    assert u["count"] == len(m.fno_stocks)
    assert u["changes"] == {"added": ["RELIANCE"], "removed": ["ZZZGONE"], "previous": "2000-01-01"}
    rel = next(s for s in u["stocks"] if s["symbol"] == "RELIANCE")
    assert rel["sector"] == "Oil Gas" and rel["futures"] and rel["expiries"]
    assert [f["expiry"] for f in rel["futures"]] == sorted(f["expiry"] for f in rel["futures"])
    assert all(f["lot"] == rel["lot"] for f in rel["futures"][:1])
    other = next(s for s in u["stocks"] if s["symbol"] != "RELIANCE")
    assert other["sector"] == F.OTHER_SECTOR
    assert (tmp_path / f"fno_universe_{day}.json").exists()
    # chain quotes
    exp = rel["expiries"][0]
    c = mgr.chain_quotes("RELIANCE", exp)
    assert c["underlying"]["symbol"] == "RELIANCE" and c["strikes"] and c["source"] == "kite-quote"
    toks = {s[side]["token"] for s in c["strikes"] for side in ("CE", "PE") if s[side]}
    assert toks <= set(c["quotes"]) and c["spot"] is not None and c["fut_ltp"] == 200.0
    assert c["future"]["expiry"] >= exp


@pytest.mark.skipif(__import__("shutil").which("node") is None, reason="node missing")
def test_js_sort_and_atm():
    import json, subprocess
    from pathlib import Path
    r = subprocess.run(["node", str(Path(__file__).resolve().parent.parent / "static" / "tests" / "run_fno.mjs")],
                       capture_output=True, text=True, check=True)
    o = json.loads(r.stdout)
    # missing values always last (C then D, by symbol); ties by symbol
    assert o["alpha"] == "ABCD"
    assert o["gain"] == "ABCD" and o["lose"] == "BACD"
    assert o["chg"] == "ABCD" and o["vol"] == "BACD" and o["oi"] == "BACD"
    assert o["oichg"] == "BACD" and o["oichgp"] == "BACD"
    assert o["atm"] == [150, 200, None, None]
