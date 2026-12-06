"""Phase 7 — alert engine: crossing rules, bar timing, validation, real-time (tick) alerts,
bar-close alerts (bar volume, indicators through the charts' own JavaScript), log, expiry.
Ticks and bars here are hand-made test inputs fed to the engine; nothing is shown to a user."""
import calendar
import datetime as dt
import shutil
import sys

import pytest

sys.stdout.reconfigure(encoding="utf-8")

from charts_terminal import aggregate as A
from charts_terminal import alerts as AL
from charts_terminal.instruments import Inst
from charts_terminal.store import Store

MON = calendar.timegm(dt.date(2026, 12, 7).timetuple())      # Monday 7-Dec-2026, chart time 00:00
TOK = 738561


class FakeInst:
    def get(self, tok):
        return Inst(TOK, "RELIANCE", "NSE", "EQ", "RELIANCE INDUSTRIES", "RELIANCE") if int(tok) == TOK else None


class FakeHub:
    bus_up = True

    def __init__(self):
        self.held = set()

    def acquire(self, toks):
        self.held |= set(toks)
        return []

    def release(self, toks):
        self.held -= set(toks)


class FakeKite:
    error = ""

    def available(self):
        return True


class FakeHist:
    def __init__(self, bars):
        self.kite = FakeKite()
        self.bars_ = bars
        self.calls = 0

    def bars(self, token, tf, before=None, count=600):
        self.calls += 1
        return {"bars": self.bars_[-count:], "source": "kite", "complete": True, "note": ""}


def engine(tmp_path, bars=None):
    sent = []
    e = AL.AlertEngine(Store(tmp_path / "t.db"), FakeHist(bars or []), FakeInst(), FakeHub(),
                       notify=lambda u, m: sent.append((u, m)))
    return e, sent


def alert(**kw):
    a = {"token": TOK, "tf": "5", "op": "cross_up", "freq": "once",
         "left": {"type": "price"}, "right": {"type": "value", "value": 100}}
    a.update(kw)
    return a


def test_crossed():
    assert AL.crossed("cross_up", 99, 100, 101, 100)
    assert AL.crossed("cross_up", 100, 100, 101, 100)            # Pine: prev <= level counts
    assert not AL.crossed("cross_up", 101, 100, 102, 100)
    assert AL.crossed("cross_down", 101, 100, 99, 100)
    assert AL.crossed("cross", 101, 100, 99, 100) and AL.crossed("cross", 99, 100, 101, 100)
    assert not AL.crossed("cross", 100, 100, 100, 100)
    assert AL.crossed("gt", None, None, 5, 4) and not AL.crossed("lt", None, None, 5, 4)
    assert not AL.crossed("cross_up", None, 100, 101, 100)       # no previous value yet


def test_next_boundary():
    m5 = A.parse_tf("5")
    assert AL.next_boundary(MON + 9 * 3600 + 17 * 60, m5, "NSE") == MON + 9 * 3600 + 20 * 60
    assert AL.next_boundary(MON + 15 * 3600 + 28 * 60, m5, "NSE") == MON + 15 * 3600 + 30 * 60
    fri_late = MON - 3 * 86400 + 15 * 3600 + 31 * 60               # Friday 15:31 -> Monday 09:20
    assert AL.next_boundary(fri_late, m5, "NSE") == MON + 9 * 3600 + 20 * 60
    h1 = A.parse_tf("60")                                            # 10:15, 11:15 ... 15:15, close 15:30
    assert AL.next_boundary(MON + 15 * 3600 + 16 * 60, h1, "NSE") == MON + 15 * 3600 + 30 * 60
    assert AL.next_boundary(MON + 10 * 3600, A.parse_tf("D"), "NSE") == MON + 15 * 3600 + 30 * 60


def test_validate():
    v = AL.validate(alert(), FakeInst())
    assert v["mode"] == "realtime" and v["symbol"] == "RELIANCE" and v["name"].startswith("RELIANCE Price crossing up 100")
    v = AL.validate(alert(left={"type": "volume", "scope": "bar"}, op="gt", right={"type": "value", "value": 1e6}), FakeInst())
    assert v["mode"] == "bar"
    v = AL.validate(alert(right={"type": "ind", "ind": "ema", "plot": "ema", "inputs": {"len": 20}}), FakeInst())
    assert v["mode"] == "bar" and v["right"]["inputs"] == {"len": 20}
    with pytest.raises(ValueError):
        AL.validate(alert(left={"type": "value", "value": 1}), FakeInst())
    with pytest.raises(ValueError):
        AL.validate(alert(left={"type": "volume", "scope": "day"}, right={"type": "ind", "ind": "ema", "plot": "ema"}), FakeInst())
    with pytest.raises(ValueError):
        AL.validate(alert(token=1), FakeInst())
    with pytest.raises(ValueError):
        AL.validate(alert(tf="1W"), FakeInst())
    with pytest.raises(ValueError):
        AL.validate(alert(op="near"), FakeInst())


def test_realtime_once(tmp_path):
    e, sent = engine(tmp_path)
    a = e.save("local", alert())
    assert TOK in e.hub.held                                         # the engine watches the symbol
    t = MON + 10 * 3600
    for i, px in enumerate([98, 99.5, 100.5, 99, 101]):
        e.on_tick(TOK, {"ltp": px, "v": 1000 + i, "t": t + i})
    assert len(sent) == 1 and sent[0][0] == "local" and sent[0][1]["value"] == 100.5
    got = e.store.get("local", "alert", a["id"])
    assert got["active"] is False and got["fired"] == 1           # "only once" switches itself off
    assert TOK not in e.hub.held                                     # and stops watching
    assert e.list("local")[0]["status"]["state"] == "triggered"
    assert len(e.log("local")) == 1 and e.log("local")[0]["symbol"] == "RELIANCE"
    assert e.list("someone-else") == []                              # alerts are per user


def test_realtime_once_per_minute(tmp_path):
    e, sent = engine(tmp_path)
    e.save("local", alert(op="cross", freq="once_per_min"))
    t = MON + 10 * 3600
    for i, px in enumerate([99, 101, 99, 101]):                      # four crossings within 3 s
        e.on_tick(TOK, {"ltp": px, "t": t + i})
    assert len(sent) == 1
    e.on_tick(TOK, {"ltp": 99, "t": t + 70})                         # a minute later: allowed again
    assert len(sent) == 2


def test_day_volume_alert(tmp_path):
    e, sent = engine(tmp_path)
    e.save("local", alert(left={"type": "volume", "scope": "day"}, op="gt", right={"type": "value", "value": 5_000_000}, freq="once"))
    e.on_tick(TOK, {"ltp": 1, "v": 4_000_000, "t": MON + 36000})
    assert not sent
    e.on_tick(TOK, {"ltp": 1, "v": 5_000_001, "t": MON + 36001})
    assert len(sent) == 1


def bars5(n, last_close=None, last_vol=None, start=MON + 9 * 3600 + 15 * 60):
    out = []
    for i in range(n):
        c = 100 + (i % 7) - 3 + i * 0.1
        out.append([start + i * 300, c - 0.5, c + 1, c - 1, c, 1000 + i, 0])
    if last_close is not None:
        out[-1][4] = last_close
    if last_vol is not None:
        out[-1][5] = last_vol
    return out


def test_bar_volume_alert_and_retry(tmp_path):
    bars = bars5(9)                                                 # 09:15 … 09:55 closed (09:55 bar ends 10:00)
    e, sent = engine(tmp_path, bars[:-1])                           # Kite has not published 09:55 yet
    a = e.save("local", alert(left={"type": "volume", "scope": "bar"}, op="gt", right={"type": "value", "value": 50_000}, freq="once_per_bar"))
    key = ("local", a["id"])
    now = MON + 9 * 3600 + 57 * 60
    assert e.due(now) == []
    b = MON + 10 * 3600
    assert e.state[key]["boundary"] == b
    assert e.due(b + AL.GRACE_S) == [key]
    e.check_bar(key, b + AL.GRACE_S)
    assert not sent and e.state[key]["next"] == b + AL.GRACE_S + AL.RETRY_S    # waits for the bar
    bars[-1][5] = 90_000
    e.hist.bars_ = bars                                             # now it is in
    e.check_bar(key, b + 9)
    assert len(sent) == 1 and sent[0][1]["value"] == 90_000
    assert e.state[key]["boundary"] == b + 300                       # next check 10:05
    e.check_bar(key, b + 10)                                         # same bar again: no repeat
    assert len(sent) == 1


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js not installed")
def test_indicator_alert_uses_chart_code(tmp_path):
    bars = bars5(120)
    e, sent = engine(tmp_path, bars)
    closed = bars
    rsi = e.worker.calc("rsi", {"len": 14}, closed, last=2)["rsi"]
    assert len(rsi) == 2 and all(isinstance(x, float) for x in rsi)
    level = (rsi[0] + rsi[1]) / 2                                     # a level the last bar crossed
    op = "cross_up" if rsi[1] > rsi[0] else "cross_down"
    a = e.save("local", alert(left={"type": "ind", "ind": "rsi", "inputs": {"len": 14}, "plot": "rsi", "label": "RSI 14"},
                              op=op, right={"type": "value", "value": level}, freq="once_per_bar"))
    key = ("local", a["id"])
    b = bars[-1][0] + 300
    e.state[key] = {"boundary": b, "next": b + AL.GRACE_S}
    e.check_bar(key, b + AL.GRACE_S)
    assert len(sent) == 1 and abs(sent[0][1]["value"] - rsi[1]) < 1e-9
    # price crossing an EMA: both sides from the chart's EMA code
    ema = e.worker.calc("ema", {"len": 9}, closed, last=2)["ma"]
    assert len(ema) == 2 and abs(ema[1] - closed[-1][4]) < 10
    with pytest.raises(RuntimeError):
        e.worker.calc("nope", {}, closed)
    e.worker.close()


def test_expiry(tmp_path):
    e, sent = engine(tmp_path)
    a = e.save("local", alert(expires="2020-01-01T00:00"))
    e.on_tick(TOK, {"ltp": 99, "t": MON})
    e.on_tick(TOK, {"ltp": 101, "t": MON + 1})
    assert not sent
    assert e.store.get("local", "alert", a["id"])["expired"] is True
    assert e.list("local")[0]["status"]["state"] == "expired"


def test_delete_and_log_clear(tmp_path):
    e, sent = engine(tmp_path)
    a = e.save("local", alert(op="gt", freq="once_per_bar"))
    e.on_tick(TOK, {"ltp": 120, "t": MON + 36000})
    assert len(e.log("local")) == 1
    e.clear_log("local")
    assert e.log("local") == []
    assert e.delete("local", a["id"]) and e.list("local") == []
    assert TOK not in e.hub.held
