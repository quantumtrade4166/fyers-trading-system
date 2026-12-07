"""Deploy prep — Kite pacing and the 'saved Kite candles' fallback used when Kite is down (weekends)."""
import calendar
import datetime as dt
import sys
import time
from types import SimpleNamespace

import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")

from charts_terminal import config, history as H


class _Kite:
    error = "Kite token is from 2026-12-04 (today 2026-12-06)"

    def available(self):
        return False


class _Local:
    rep = {}

    def __init__(self, has):
        self.has = has

    def base_minutes(self, *a):
        return 5 if self.has else None

    def has_daily(self, *a):
        return False

    def load(self, *a):
        raise H.NoData("stub archive")


INST = SimpleNamespace(get=lambda tok: SimpleNamespace(token=tok, exchange="NSE", symbol="TEST", kind="EQ"))


def _cache(tmp_path, monkeypatch, tok=111, interval="5minute"):
    monkeypatch.setattr(H, "CACHE", tmp_path)
    day = calendar.timegm(dt.date(2026, 12, 4).timetuple())
    rows = [[day + 9 * 3600 + 15 * 60 + i * 300, 100 + i, 101 + i, 99 + i, 100.5 + i, 10, 0] for i in range(75)]
    rows.append([day + 9 * 3600 + 15 * 60, 1, 1, 1, 1, 1, 0])           # duplicate -> cleaned
    p = tmp_path / str(tok)
    p.mkdir()
    pd.DataFrame(rows, columns=H.COLS).to_parquet(p / f"{interval}.parquet", index=False)
    return day


def test_serves_saved_kite_candles(tmp_path, monkeypatch):
    day = _cache(tmp_path, monkeypatch)
    hs = H.HistoryService(INST, kite=_Kite(), local=_Local(has=True))
    out = hs.bars(111, "25", count=10)          # 25m = built from saved 5-min candles
    assert out["source"] == "kite-cache" and len(out["bars"]) == 10
    assert "Saved Kite candles" in out["note"] and "04-Dec-2026 15:25" in out["note"]
    assert out["complete"] is False                                      # archive can continue further back
    assert out["bars"][-1][0] == day + 15 * 3600 + 5 * 60                 # last 25m bar opens 15:05
    # scrolling back past the saved candles falls through to the archive path
    first = min(b[0] for b in hs.bars(111, "5", count=500)["bars"])
    try:
        hs.bars(111, "5", before=first, count=10)
        assert False, "should reach the archive"
    except H.NoData as e:
        assert str(e) == "stub archive"


def test_cache_absent_uses_archive_message(tmp_path, monkeypatch):
    monkeypatch.setattr(H, "CACHE", tmp_path)
    hs = H.HistoryService(INST, kite=_Kite(), local=_Local(has=False))
    try:
        hs.bars(222, "5", count=10)
        assert False, "should raise"
    except H.NoData as e:
        assert "needs Kite" in str(e) and "pick 1D" in str(e)        # pane offers a "Show 1D" button


def test_eod_only_daily(tmp_path, monkeypatch):
    monkeypatch.setattr(H, "CACHE", tmp_path)
    hs = H.HistoryService(INST, kite=_Kite(), local=_Local(has=False))
    day = calendar.timegm(dt.date(2026, 12, 4).timetuple())
    rows = pd.DataFrame([[day - 86400, 1, 2, 0.5, 1.5, 5, 0], [day, 1.5, 3, 1, 2.5, 7, 0]], columns=H.COLS)
    hs.eod = SimpleNamespace(daily_after=lambda kind, sym, last: rows)
    out = hs.bars(333, "D", count=10)
    assert out["source"] == "nse-eod" and [b[4] for b in out["bars"]] == [1.5, 2.5]
    assert "NSE end-of-day files only" in out["note"] and "04-Dec-2026" in out["note"]


def test_paced_kite_calls(monkeypatch):
    assert config.KITE_PACE_S >= 1.0 and config.KITE_QUOTE_GAP_S >= 1.0 and config.QUOTE_MIN_S >= 5
    from charts_terminal.fno import FnoManager
    stamps = []
    k = SimpleNamespace(quote=lambda keys: stamps.append(time.monotonic()) or {})
    f = FnoManager(None, None)
    f._quote(k, [f"NSE:X{i}" for i in range(1100)])                       # 3 pages
    gaps = [b - a for a, b in zip(stamps, stamps[1:])]
    assert len(stamps) == 3 and all(g >= 1.05 for g in gaps), gaps
