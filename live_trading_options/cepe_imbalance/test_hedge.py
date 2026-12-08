"""
cepe_imbalance/test_hedge.py — owner 7-Dec: timed hedge buys on the Synthetic / Premium books, against a FAKE Kotak.

    .venv\\Scripts\\python.exe -m pytest live_trading_options/cepe_imbalance/test_hedge.py -q
"""
import datetime as dt

import pytest

from live_trading_options.cepe_imbalance import hedge as H
from live_trading_options.cepe_imbalance.book import IST
from live_trading_options.cepe_imbalance.test_live import Rig, fast, universe  # noqa: F401 (fixtures)

PAPER, LIVE = "NIFTY_SYN", "NIFTY_SYN_LIVE"
MON = dt.datetime(2026, 11, 2, 9, 15, 5, tzinfo=IST)          # a Monday


def far_prices(f, top=None):
    """Realistic far-OTM prices (the model's go to ~0 with a 0 bid): Rs 7 at 600 pts .. Rs 1 at 1,500 pts."""
    out = {}
    for k in range(int(f) - 1500, int(f) + 1501, 50):
        d = abs(k - f)
        if d >= 500:
            out[(k, "CE" if k > f else "PE")] = top or round(6000 / d - 3, 2)
    return out


def rig(universe, armed=True):
    g = Rig(universe)
    g.ctx.control.set(LIVE, armed)
    g.move(g.f, run=False, override=far_prices(g.f))
    return g


def test_closest_price_strikes_and_paper_buy(universe):
    g = rig(universe)
    h = g.eng.runners[PAPER].hedge
    h.save_settings({"on": True, "price": 1, "lots": 2, "time": "09:15:05"})
    v = h.view()
    ce, pe = v["preview"]["CE"], v["preview"]["PE"]
    assert ce["strike"] > g.f and pe["strike"] < g.f                       # out of the money on each side
    for kind, p in (("CE", ce), ("PE", pe)):                               # nothing else is closer to Rs 1
        for c in h.candidates(kind):
            q = g.m.quote(c.key)
            if q and q.ask:
                assert abs(p["price"] - 1) <= abs(q.ask - 1) + 1e-9
    assert h.deploy(wait=True)["ok"]
    v = h.view()
    assert v["status"] == "holding" and len(v["legs"]) == 2
    assert all(x["units"] == 2 * 65 for x in v["legs"])
    book = g.eng.runners[PAPER].book
    assert not any(p.lots for p in book.positions.values()) and not book.trades   # never part of the book
    assert not h.due(MON)                                                   # once a day


def test_time_window_and_missed(universe):
    g = rig(universe)
    h = g.eng.runners[PAPER].hedge
    h.save_settings({"on": True, "time": "09:15:05"})
    assert not h.due(MON - dt.timedelta(seconds=1))
    assert h.due(MON)
    assert not h.due(MON.replace(day=7))                                    # Saturday
    assert not h.due(MON + dt.timedelta(minutes=6))                         # engine was down: missed, not bought
    assert h.view()["status"] == "missed"
    h.save_settings({"on": False})
    h.clear()
    assert not h.due(MON)                                                   # off


def test_live_not_armed_buys_nothing(universe):
    g = rig(universe, armed=False)
    h = g.eng.runners[LIVE].hedge
    h.save_settings({"on": True, "time": "09:15:05"})
    assert not h.deploy()["ok"]
    h.tick(MON)
    assert h.view()["status"] == "skipped"
    assert not g.k.orders


def test_live_real_buys_outside_the_book(universe):
    g = rig(universe)
    r = g.eng.runners[LIVE]
    h = r.hedge
    h.save_settings({"on": True, "price": 1, "lots": 3, "ce": True, "pe": True})
    assert h.deploy(wait=True)["ok"]
    places = [kw for t, kw in g.k.calls if t == "place"]
    assert len(places) == 2 and all(kw["transaction_type"] == "B" and kw["quantity"] == "195" for kw in places)
    assert all(float(kw["price"]) <= 2.0 for kw in places)                  # never above max(2 x, +Rs 1)
    v = h.view()
    assert v["status"] == "holding" and all(x["units"] == 195 for x in v["legs"])
    assert not r.book.orders and not r.book.trades                         # the book's own record is untouched
    g.ctx.account.read_positions()
    assert all(x["kotak_units"] == 195 for x in h.view()["legs"])
    assert not h.clear()["ok"]                                              # still held at Kotak
    for x in h.doc["legs"]:                                                 # owner closes them in the Kotak app
        g.k.drop[x["key"]] = -195
    g.ctx.account.read_positions()
    assert h.clear()["ok"] and h.view()["status"] == "waiting"
    assert all(x["status"] == "COMPLETE" for x in h.doc["orders"])


def test_price_far_above_target_is_not_bought(universe):
    g = rig(universe)
    h = g.eng.runners[LIVE].hedge
    over = {(k, kind): 6.0 for k in range(int(g.f) - 1500, int(g.f) + 1501, 50) for kind in ("CE", "PE")
            if (kind == "CE" and k > g.f) or (kind == "PE" and k < g.f)}
    g.move(g.f, run=False, override=over)                                   # every OTM strike Rs 6
    h.save_settings({"on": True, "price": 1, "ce": True, "pe": False})
    h.deploy(wait=True)
    v = h.view()
    assert v["status"] == "failed" and not g.k.orders and not v["legs"]
    assert "above the limit" in v["msg"]


def test_watch_keys(universe):
    g = rig(universe)
    h = g.eng.runners[PAPER].hedge
    assert h.watch_keys() == []                                             # off: nothing extra on the feed
    h.save_settings({"on": True, "ce": True, "pe": False})
    k = h.watch_keys()
    assert 0 < len(k) <= H.MAX_PER_SIDE
    h.deploy(wait=True)
    bought = [x["key"] for x in h.doc["legs"]]
    assert set(bought) <= set(h.watch_keys())                               # bought hedges + candidates (for a move)
    h.save({"on": False})
    assert h.watch_keys() == bought                                         # off: only the hedges themselves


def test_bad_settings(universe):
    h = rig(universe).eng.runners[PAPER].hedge
    for bad in ({"price": 0}, {"lots": 0}, {"time": "25:00"}, {"ce": False, "pe": False}):
        with pytest.raises(ValueError):
            h.save_settings(bad)


def _calls(g):
    return [(kw["transaction_type"], kw["trading_symbol"], int(kw["quantity"])) for t, kw in g.k.calls if t == "place"]


def test_lots_follow_the_setting(universe):
    g = rig(universe)
    h = g.eng.runners[LIVE].hedge
    h.save({"on": True, "price": 1, "lots": 4})
    h.deploy(wait=True)
    syms = {x["kind"]: x["symbol"] for x in h.doc["legs"]}
    g.k.calls.clear()
    h.save({"lots": 2}, wait=True)                                          # fewer lots -> the extra are SOLD
    assert sorted(_calls(g)) == sorted([("S", syms["CE"], 130), ("S", syms["PE"], 130)])
    assert all(x["units"] == 130 for x in h.held())
    g.k.calls.clear()
    h.save({"lots": 5}, wait=True)                                          # more lots -> more of the SAME strike
    assert sorted(_calls(g)) == sorted([("B", syms["CE"], 195), ("B", syms["PE"], 195)])
    g.k.calls.clear()
    h.save({"pe": False}, wait=True)                                        # PE unticked -> PE sold
    assert _calls(g) == [("S", syms["PE"], 325)]
    assert [x["kind"] for x in h.held()] == ["CE"]
    v = h.view()
    assert v["status"] == "holding" and v["pnl"] is not None


def test_new_price_moves_hedges_buy_first_then_sell(universe):
    g = rig(universe)
    h = g.eng.runners[LIVE].hedge
    h.save({"on": True, "price": 1, "lots": 2, "pe": False})
    h.deploy(wait=True)
    old = h.held()[0]
    g.k.calls.clear()
    h.save({"price": 5})                                                    # price alone: nothing traded on save
    assert not g.k.calls
    h.deploy(wait=True)                                                     # Deploy with hedges held -> shift
    c = _calls(g)
    assert c[0][0] == "B" and c[0][1] != old["symbol"] and c[0][2] == 130   # new strike bought FIRST
    assert c[1] == ("S", old["symbol"], 130)                                # then the old one sold
    new = h.held()
    assert len(new) == 1 and new[0]["strike"] < old["strike"]               # Rs 5 = nearer the money
    assert old["units"] == 0 and "realized" in old


def test_exit_and_sell_never_more_than_kotak_holds(universe):
    g = rig(universe)
    h = g.eng.runners[LIVE].hedge
    h.save({"on": True, "price": 1, "lots": 3})
    h.deploy(wait=True)
    ce, pe = sorted(h.held(), key=lambda x: x["kind"])
    g.k.drop[ce["key"]] = -195                                              # CE closed by hand in the Kotak app
    g.k.drop[pe["key"]] = -65                                               # 1 of 3 PE lots closed by hand
    g.k.calls.clear()
    assert h.exit(wait=True)["ok"]
    assert _calls(g) == [("S", pe["symbol"], 130)]                          # only what Kotak still holds
    assert not h.held() and h.view()["status"] == "exited"
    g.ctx.account.read_positions()
    assert all((x["kotak_units"] or 0) == 0 for x in h.view()["legs"])      # never short
    assert h.clear()["ok"]


def test_paper_resize_shift_exit(universe):
    g = rig(universe)
    h = g.eng.runners[PAPER].hedge
    h.save({"on": True, "price": 1, "lots": 2})
    h.deploy(wait=True)
    h.save({"lots": 1}, wait=True)
    assert all(x["units"] == 65 for x in h.held())
    h.save({"price": 5})
    h.deploy(wait=True)
    assert len(h.held()) == 2 and all(x["units"] == 65 for x in h.held())
    assert len(h.doc["legs"]) == 4                                          # 2 old (closed) + 2 new
    h.exit(wait=True)
    assert not h.held() and h.view()["status"] == "exited"


def test_buy_refused_when_disarmed_but_sell_allowed(universe):
    g = rig(universe)
    h = g.eng.runners[LIVE].hedge
    h.save({"on": True, "price": 1, "lots": 2})
    h.deploy(wait=True)
    g.ctx.control.set(LIVE, False)
    assert not h.deploy()["ok"]                                             # no new buys while disarmed
    g.k.calls.clear()
    h.save({"lots": 1}, wait=True)                                          # reducing still works
    assert {t for t, _s, _q in _calls(g)} == {"S"}


def test_late_kotak_confirmation_heals_the_unknown(universe, monkeypatch):
    """Owner 8-Dec: Kotak kept the 09:15 hedge buys 'validation pending' and refused the cancel -> UNKNOWN with
    0 held, though Kotak filled them. The record must heal from Kotak's order book and lots must change again."""
    monkeypatch.setattr(H, "RECHECK_S", 0.0)
    g = rig(universe)
    h = g.eng.runners[LIVE].hedge
    h.save({"on": True, "price": 1, "lots": 3})
    for c in h.candidates("CE") + h.candidates("PE"):                       # orders rest, cancel not accepted
        g.k.no_fill.add(c.symbol)
        g.k.ignore_cancel.add(c.symbol)
    h.deploy(wait=True)
    assert h.view()["status"] == "unknown" and not h.held()
    assert not h.save({"lots": 2}, wait=True)["ok"] or not h.held()        # nothing held on record yet
    for row in g.k.orders.values():                                         # ... Kotak fills them a bit later
        row.update(ordSt="complete", fldQty=row["qty"], avgPrc=row["prc"])
    h.tick(MON)                                                             # the timer looks again by itself
    for _ in range(200):
        if h.doc["status"] != "unknown" and not h.busy:
            break
        import time; time.sleep(0.01)
    v = h.view()
    assert v["status"] == "holding" and all(x["units"] == 195 and not x["unknown"] for x in v["legs"])
    assert "confirmed it later" in v["msg"]
    g.k.no_fill.clear(); g.k.ignore_cancel.clear()                          # Kotak back to normal
    g.k.calls.clear()
    j = h.save({"lots": 2}, wait=True)                                     # setting already 2: still resized
    assert j["ok"] and sorted(t for t, _s, _q in _calls(g)) == ["S", "S"]
    assert all(x["units"] == 130 for x in h.held())


def test_clear_rechecks_first(universe):
    g = rig(universe)
    h = g.eng.runners[LIVE].hedge
    h.save({"on": True, "price": 1, "lots": 1, "pe": False})
    for c in h.candidates("CE"):
        g.k.no_fill.add(c.symbol)
        g.k.ignore_cancel.add(c.symbol)
    h.deploy(wait=True)
    assert h.view()["status"] == "unknown"
    for row in g.k.orders.values():                                         # Kotak cancelled it in the end
        row.update(ordSt="cancelled")
    assert h.clear()["ok"] and h.view()["status"] == "waiting"
