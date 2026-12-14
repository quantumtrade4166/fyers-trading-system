"""Basket: paper fills at the latest price, and LIVE through a (fake) NSE desk only when it is armed."""
import asyncio
import json
import sys
import types

import pytest

sys.stdout.reconfigure(encoding="utf-8")

from charts_terminal import orders as O
from charts_terminal.instruments import Inst
from charts_terminal.store import Store

CE = Inst(token=111, symbol="NIFTY26D1525200CE", exchange="NFO", kind="CE", name="NIFTY", root="NIFTY",
          expiry="2026-12-15", strike=25200.0, lot=65)
PE = Inst(token=222, symbol="NIFTY26D1525200PE", exchange="NFO", kind="PE", name="NIFTY", root="NIFTY",
          expiry="2026-12-15", strike=25200.0, lot=65)
STK = Inst(token=333, symbol="RELIANCE26DEC1400CE", exchange="NFO", kind="CE", name="RELIANCE", root="RELIANCE",
           expiry="2026-12-29", strike=1400.0, lot=500)


class FakeInst:
    by = {i.token: i for i in (CE, PE, STK)}

    def get(self, t):
        return self.by.get(int(t))

    def chain(self, root, expiry):
        return [{"strike": 25200.0, "CE": CE.public(), "PE": PE.public()}] if root == "NIFTY" else []


class FixedPricer:
    def __init__(self, px):
        self.px = px

    def prices(self, toks):
        return {t: {"price": self.px[t], "src": "test"} for t in toks if t in self.px}


def test_apply_fill():
    p = {"net": 0, "avg": 0.0, "realized": 0.0, "bought": 0, "sold": 0}
    O.apply_fill(p, "S", 130, 100.0)
    assert p["net"] == -130 and p["avg"] == 100.0
    O.apply_fill(p, "S", 65, 130.0)
    assert p["avg"] == pytest.approx(110.0)
    O.apply_fill(p, "B", 65, 90.0)                     # buy back 65 at 90: +20 x 65
    assert p["net"] == -130 and p["realized"] == pytest.approx(1300.0) and p["avg"] == pytest.approx(110.0)
    O.apply_fill(p, "B", 195, 100.0)                   # flips long 65 at 100
    assert p["net"] == 65 and p["avg"] == 100.0 and p["realized"] == pytest.approx(2600.0)


def test_paper_deploy_view_exit(tmp_path):
    pr = FixedPricer({111: 120.0, 222: 80.0})
    bk = O.PaperBook(Store(tmp_path / "t.db"), FakeInst(), pr)
    r = bk.deploy("a@x", [{"token": 111, "side": "S", "lots": 2}, {"token": 222, "side": "B", "lots": 1}])
    assert r["ok"] and "PAPER filled" in r["msg"] and r["msg"].index("BUY") < r["msg"].index("SELL")
    pr.px[111] = 100.0
    v = bk.view("a@x")
    ce = next(p for p in v["positions"] if p["token"] == 111)
    assert ce["net"] == -130 and ce["mtm"] == pytest.approx(2600.0)
    assert v["totals"]["complete"] and len(v["fills"]) == 2
    assert bk.view("b@x")["positions"] == []           # one book per user
    # a leg with no price refuses the whole basket
    r = bk.deploy("a@x", [{"token": 111, "side": "B", "lots": 1}, {"token": 333, "side": "B", "lots": 1}])
    assert not r["ok"] and "RELIANCE" in r["msg"]
    assert len(bk.view("a@x")["fills"]) == 2
    assert not bk.deploy("a@x", [{"token": 111, "side": "B", "lots": 0}])["ok"]
    assert not bk.deploy("a@x", [{"token": 999, "side": "B", "lots": 1}])["ok"]
    r = bk.exit("a@x", 111)
    assert r["ok"]
    ce = next(p for p in bk.view("a@x")["positions"] if p["token"] == 111)
    assert ce["net"] == 0 and ce["realized"] == pytest.approx(2600.0)
    assert bk.exit("a@x")["ok"] and not bk.exit("a@x")["ok"]
    assert bk.clear_closed("a@x")["ok"] and bk.view("a@x")["positions"] == []


def test_pricer_order(monkeypatch):
    now = O._now_chart()
    hub = types.SimpleNamespace(bus_up=True, quote=lambda t: {"ltp": 50.0, "t": now - 5} if t == 111 else
                                {"ltp": 9.0, "t": now - 5000})
    eod = types.SimpleNamespace(fo_quotes=lambda root: {"date": __import__("datetime").date(2026, 12, 4),
                                                        "quotes": {("2026-12-15", 25200.0, "PE"): {"last_price": 64.8}}},
                                equity_quotes=lambda: None)
    fno = types.SimpleNamespace(kite=types.SimpleNamespace(client=lambda: None), eod=eod)
    p = O.Pricer(FakeInst(), lambda: hub, fno).prices([111, 222, 333])
    assert p[111] == {"price": 50.0, "src": "live tick", "t": now - 5}
    assert p[222]["price"] == 64.8 and p[222]["src"] == "NSE end-of-day close 04-Dec-2026"   # stale tick skipped
    assert 333 not in p


# ── a fake NSE desk ──────────────────────────────────────────────────────────

def run_desk(mode, script):
    """Start a fake desk, run `script(bridge)`, return (result, ops the desk received)."""
    from websockets.asyncio.server import serve
    seen = []

    async def handler(ws):
        await ws.send(json.dumps({"t": "meta", "products": [{"name": "NIFTY"}, {"name": "BANKNIFTY"}],
                                  "live_orders": True, "broker": "Kotak P", "max_lots": 300}))
        await ws.send(json.dumps({"t": "d", "u": []}))
        await ws.send(json.dumps({"t": "status", "mode": mode, "gateway": {"on": True, "up": True},
                                  "broker": {"ok": True}, "live_open": 1}))
        await ws.send(json.dumps({"t": "book", "positions": [{"token": 9001, "symbol": "NIFTY 25200 CE", "name": "NIFTY",
                                  "kind": "CE", "strike": 25200.0, "expiry": "2026-12-15", "net": -65, "avg": 100.0,
                                  "realized": 0.0, "lot": 65}], "orders": []}))
        async for raw in ws:
            m = json.loads(raw)
            seen.append(m)
            if m["op"] == "chain":
                await ws.send(json.dumps({"t": "chain", "name": m["name"], "expiry": m["expiry"], "lot": 65,
                                          "rows": [{"k": 25200.0, "ce": 9001, "pe": 9002}]}))
            elif m["op"] == "margin":
                await ws.send(json.dumps({"t": "ack", "op": "margin", "req": m["req"], "ok": True, "quiet": True,
                                          "available": 812345.5, "used": 100.0}))
            elif m["op"] == "basket":
                await ws.send(json.dumps({"t": "ack", "op": "basket", "req": m["req"], "ok": True, "msg": "sent 2 orders"}))

    async def main():
        async with serve(handler, "127.0.0.1", 0) as srv:
            port = srv.sockets[0].getsockname()[1]
            return await script(O.DeskBridge(FakeInst(), f"ws://127.0.0.1:{port}"))
    return asyncio.run(main()), seen


LEGS = [{"token": 111, "side": "S", "lots": 1}, {"token": 222, "side": "S", "lots": 2}]


def test_live_refused_when_paper():
    r, seen = run_desk("PAPER", lambda b: b.deploy("a@x", LEGS))
    assert not r["ok"] and "PAPER mode" in r["msg"]
    assert not [m for m in seen if m["op"] == "basket"]


def test_live_sent_when_armed():
    r, seen = run_desk("LIVE", lambda b: b.deploy("a@x", LEGS))
    assert r["ok"] and "sent 2 orders" in r["msg"]
    bask = [m for m in seen if m["op"] == "basket"]
    assert len(bask) == 1 and bask[0]["legs"] == [{"token": 9001, "side": "S", "lots": 1},
                                                  {"token": 9002, "side": "S", "lots": 2}]
    assert bask[0]["source"] == "charts:a@x"


def test_live_refuses_stock_options():
    r, seen = run_desk("LIVE", lambda b: b.deploy("a@x", [{"token": 333, "side": "B", "lots": 1}]))
    assert not r["ok"] and "RELIANCE" in r["msg"] and not seen


def test_live_view():
    r, _ = run_desk("LIVE", lambda b: b.view())
    assert r["ok"] and r["positions"][0]["token"] == 111 and r["positions"][0]["net"] == -65
    r, _ = run_desk("PAPER", lambda b: b.view())
    assert r["positions"] == [] and "PAPER mode" in r["msg"]


def test_desk_down():
    r = asyncio.run(O.DeskBridge(FakeInst(), "ws://127.0.0.1:1").deploy("a@x", LEGS))
    assert not r["ok"] and "not reachable" in r["msg"]


def test_funds():
    r, seen = run_desk("PAPER", lambda b: b.funds())
    assert r["ok"] and r["available"] == 812345.5 and [m["op"] for m in seen] == ["margin"]


def test_margin_calc():
    import threading
    calls = []

    class K:
        def basket_order_margins(self, params, consider_positions=True, mode=None):
            calls.append((params, consider_positions, mode))
            return {"initial": {"total": 300000.0}, "final": {"total": 95000.0, "span": 80000.0, "exposure": 15000.0,
                                                              "option_premium": -1500.0}}
    fno = types.SimpleNamespace(kite=types.SimpleNamespace(client=lambda: K(), error=""), _lock=threading.Lock(), _quote_t=0.0)
    ok, _ = O.legs_in(FakeInst(), LEGS)
    m = O.MarginCalc(fno)
    r = m.basket(ok)
    assert r["ok"] and r["total"] == 95000.0 and r["without_hedge"] == 300000.0
    p = calls[0][0]
    assert calls[0][1] is False and p[0]["tradingsymbol"] == CE.symbol and p[1]["quantity"] == 130
    assert p[0]["transaction_type"] == "SELL" and p[0]["product"] == "NRML"
    assert m.basket(ok) == r and len(calls) == 1                     # cached
    off = O.MarginCalc(types.SimpleNamespace(kite=types.SimpleNamespace(client=lambda: None, error="no token")))
    r = off.basket(ok)
    assert not r["ok"] and "no estimate" in r["msg"] and "total" not in r


def test_payoff_js():
    import subprocess
    from pathlib import Path
    r = subprocess.run(["node", str(Path(__file__).resolve().parent.parent / "static" / "tests" / "run_payoff.mjs")],
                       capture_output=True, text=True, check=True)
    o = json.loads(r.stdout)
    assert o["call"] == 10.4506 and o["put"] == 5.5735 and o["iv"] == 0.2 and o["T"] == 1.25
    assert o["ssMax"] == 11602.5 and o["ssAt"] == 11602.5 and o["ssBe"] == [25721.5, 26078.5]
    assert o["ssUnl"] == [False, True] and o["ssToday0"] == 0
    assert o["bc"] == [7800, -5200, False, False, 25980]
    assert "no price" in o["miss"]
    assert abs(o["posToday"] - 1202.5) <= 1 and o["posMax"] == 11602.5     # open positions: from avg, IV from price now
    assert o["fut"] == [3250, -5122]


def test_drawing_trading_clock_js():
    """Drawings keep their candles on every timeframe: nights and weekends are not counted."""
    import subprocess
    from pathlib import Path
    r = subprocess.run(["node", str(Path(__file__).resolve().parent.parent / "static" / "tests" / "run_timemap.mjs")],
                       capture_output=True, text=True, check=True)
    o = json.loads(r.stdout)
    assert o == {"weekend": 0, "friToMon": 1, "satEqMon": True, "days": 22, "bars5": 1650, "round": True,
                 "next": "2026-12-07T09:20",
                 "cd": [150, 120, 600, 5400, 174600, 88200, None, None, 900],
                 "fmt": ["02:30", "1:02:05", "2d 00h"]}


def _asgi_get(app, path):
    """Minimal ASGI GET (no test-client package on this machine) -> (status, headers, body)."""
    out = {"body": b""}

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(m):
        if m["type"] == "http.response.start":
            out["status"] = m["status"]
            out["headers"] = {k.decode().lower(): v.decode() for k, v in m["headers"]}
        elif m["type"] == "http.response.body":
            out["body"] += m.get("body", b"")
    scope = {"type": "http", "method": "GET", "path": path, "raw_path": path.encode(), "query_string": b"",
             "headers": [(b"host", b"127.0.0.1:47710")], "scheme": "http", "server": ("127.0.0.1", 47710),
             "client": ("127.0.0.1", 5000), "root_path": "", "http_version": "1.1"}
    asyncio.run(app(scope, receive, send))
    return out["status"], out["headers"], out["body"].decode("utf-8", "replace")


def test_static_versioned_urls():
    """Cloudflare turns no-cache into max-age=14400 on .js: the page must point at per-deploy URLs."""
    from charts_terminal import server as S
    v = S.STATIC_VER
    st, h, html = _asgi_get(S.app, "/")
    assert st == 200 and f'"/static/v/{v}/js/app.js"' in html and f'"/static/v/{v}/css/terminal.css"' in html
    st, h, body = _asgi_get(S.app, f"/static/v/{v}/js/ui/payoff.js")
    assert st == 200 and "impliedVol" in body and "immutable" in h["cache-control"]
    assert _asgi_get(S.app, "/static/js/ui/payoff.js")[1]["cache-control"] == "no-cache"
    assert _asgi_get(S.app, f"/static/v/{v}/js/nope.js")[0] == 404


def test_fo_daily_from_slim_days(tmp_path, monkeypatch):
    """Offline option / futures charts: daily candles from NSE's F&O files (slim copies), untraded days skipped."""
    import datetime as dt
    import pandas as pd
    from charts_terminal import eod
    monkeypatch.setattr(eod, "SLIM", tmp_path)
    E = eod.EodFiles(fetch=lambda seg, d: None)

    def day(o, c, vol):
        return pd.DataFrame({"TckrSymb": ["360ONE", "360ONE", "ABB"], "XpryDt": ["2026-12-29"] * 3,
                             "FinInstrmTp": ["STO", "STF", "STO"], "OptnTp": ["PE", "", "PE"],
                             "StrkPric": [1160.0, None, 1160.0], "OpnPric": [o, 1200.0, 9.0],
                             "HghPric": [None if o is None else max(o, c) + 1, 1210.0, 9.0],
                             "LwPric": [None if o is None else min(o, c) - 1, 1190.0, 9.0],
                             "ClsPric": [c, 1205.0, 9.0], "TtlTradgVol": [vol, 10, 1], "OpnIntrst": [500, 900, 1]})
    eod._write_slim(dt.date(2026, 12, 8), day(20.0, 12.35, 161))
    eod._write_slim(dt.date(2026, 12, 9), day(None, None, 0))          # listed, not traded
    eod._write_slim(dt.date(2026, 12, 10), day(11.55, 9.70, 127))
    pe = E.fo_daily("360one", "2026-12-29", 1160, "PE")
    assert pe["c"].tolist() == [12.35, 9.70] and pe["v"].tolist() == [161, 127]
    assert pe["t"].tolist() == [1796688000, 1796860800]                 # 08-Dec, 10-Dec at 00:00 chart time
    fut = E.fo_daily("360ONE", "2026-12-29", None, "FUT")
    assert len(fut) == 3 and fut["c"].iloc[0] == 1205.0
    assert E.fo_daily("360ONE", "2026-12-29", 1200, "PE").empty
    assert E.slim_span() == (dt.date(2026, 12, 8), dt.date(2026, 12, 10), 3)
