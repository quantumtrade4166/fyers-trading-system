"""
live/test_hedge.py — unit tests for the auto-hedge umbrella + margin lot step-down.
Run: ..\..\.venv\Scripts\python.exe live\test_hedge.py   (standalone, no broker/Fyers)
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.stdout.reconfigure(encoding="utf-8")

import core.fyers_client as fc
from live import hedge, controller
from live.controller import LiveController, SELL

PASS = FAIL = 0
def ok(cond, msg):
    global PASS, FAIL
    if cond: PASS += 1; print(f"    ok   {msg}")
    else:    FAIL += 1; print(f"    FAIL {msg}")

fc.get_client = lambda: object()        # never build a real Fyers client in tests

def mk(mode="paper", lots=5, lot_size=50):
    return LiveController("NIFTY", "2099-01-01", "NSE:NIFTY99X25000CE",
                          "NSE:NIFTY99X24000PE", 0, lot_size=lot_size, lots=lots,
                          max_cycles=4, mtm_stop=1000, entry_cutoff="14:30",
                          square_off="15:15", mode=mode, expiry="2099-01-30",
                          ce_strike=25000, pe_strike=24000)

WINGS = {"ce_symbol": "NSE:NIFTY99X25500CE", "pe_symbol": "NSE:NIFTY99X23500PE",
         "ce_strike": 25500, "pe_strike": 23500, "ce_ltp": 7.2, "pe_ltp": 6.8,
         "spot": 24500, "atm": 24500, "premium": 7}

print("\n  -- pure helpers --")
ok(hedge.balanced_lot_sequence(5) == [5, 4, 3, 2, 1], "lot sequence steps down to 1")
ok(hedge.balanced_lot_sequence(0) == [], "zero lots -> empty sequence")
ok(hedge.nearest_by_premium([(1, 2.0), (2, 7.3), (3, 12.0)], 7) == (2, 7.3), "nearest premium pick")

print("\n  -- paper hedge deploy (no real order) --")
c = mk("paper"); c.hedge_premium = 7
hedge.pick_hedge_strikes = lambda *a, **k: dict(WINGS)        # monkeypatch selection
controller_hedge = __import__("live.hedge", fromlist=["x"])
import live.controller as _ctrlmod
_ctrlmod.LiveController  # noqa
# patch the module the controller imports ("from live import hedge as H")
import live.hedge as H
H.pick_hedge_strikes = lambda *a, **k: dict(WINGS)
ok(c._deploy_hedge(1) is True, "paper deploy returns True")
ok(c.hedge and c.hedge["up"] and c.hedge.get("paper"), "hedge marked up (paper)")
ok(c.hedge["cost"] == round((7.2 + 6.8) * 250, 2), "paper cost = (ce+pe)*qty")
ok(c.hedge["ce_strike"] == 25500 and c.hedge["pe_strike"] == 23500, "wings are further OTM than shorts")
ok(c._deploy_hedge(1) is True and c.hedge.get("paper"), "deploy is idempotent while up")

print("\n  -- paper hedge square (after flat) --")
c._quote_wings = lambda h: {h["ce_symbol"]: 1.0, h["pe_symbol"]: 0.5}
c._square_hedge("time square-off")
ok(c.hedge["squared"] and not c.hedge["up"], "hedge squared + down")
ok(c.hedge["pnl"] == round(((1.0 - 7.2) + (0.5 - 6.8)) * 250, 2), "paper square P&L = (exit-entry)*qty")
c._square_hedge("again"); ok(c.hedge["pnl"] == round(((1.0 - 7.2) + (0.5 - 6.8)) * 250, 2), "square is idempotent")

print("\n  -- never-naked gate: wings fail -> NO short --")
c2 = mk("live"); c2._seeding = False; c2.hedge_premium = 7
c2._entry_async = False                        # run inline so the assertions are synchronous
c2.guard.validate_entry = lambda *a, **k: (True, "")
c2._deploy_hedge = lambda cyc: False          # wings won't go up
fired = {"n": 0}
c2._enter_shorts_live = lambda cyc: fired.__setitem__("n", fired["n"] + 1) or (1.0, 1.0)
c2._enter(100.0, 1, "signal")
ok(fired["n"] == 0, "shorts NOT fired when hedge wings fail")
ok(any(e.get("type") == "entry_blocked" for e in c2.events), "entry_blocked event logged")
ok(c2._open is None and not c2.cycles, "no open cycle recorded")

print("\n  -- live entry runs on a BACKGROUND thread (WS thread never blocks) --")
import time as _time
c6 = mk("live", lots=2, lot_size=50); c6._seeding = False; c6.hedge_premium = 7; c6.hedge_delay = 0
c6.guard.validate_entry = lambda *a, **k: (True, "")
c6._deploy_hedge = lambda cyc: (setattr(c6, "hedge", {"up": True, "paper": False}) or True)
c6.persist = lambda: None
fills = {"n": 0}
def _slow_shorts(cyc):
    fills["n"] += 1
    _time.sleep(0.25)                         # placement that WOULD block the WS thread if inline
    return (20.0, 18.0)
c6._enter_shorts_live = _slow_shorts
c6._enter(100.0, 1, "signal")                 # live + async -> hands off to a thread, returns at once
ok(c6._entering is True, "entry handed to a thread (_entering True, on_tick never blocked)")
c6._enter(100.0, 1, "signal")                 # a 2nd press mid-flight must NOT double-fire
for _ in range(80):
    if not c6._entering: break
    _time.sleep(0.05)
ok(c6._entering is False, "_entering resets False once the worker finishes")
ok(fills["n"] == 1, "shorts fired exactly once (no double-fire while in flight)")
ok(c6._open is not None and len(c6.cycles) == 1, "worker recorded the cycle")
ok(c6._open.get("entry_ce") == 20.0 and c6._open.get("entry_pe") == 18.0, "worker recorded the fills")

print("\n  -- margin lot step-down (legs kept equal) --")
c3 = mk("live", lots=5, lot_size=50); c3._seeding = False; c3.reduce_lots = True
calls = []
def fake_sell_pair(cycle):
    calls.append(c3.lots)
    if c3.lots > 2:
        raise RuntimeError("Insufficient margin for this order")   # is_margin_error -> True
    return (12.0, 11.0)
c3._sell_pair_live = fake_sell_pair
covers = {"n": 0}
c3._cover_partial_entry = lambda reason: covers.__setitem__("n", covers["n"] + 1)
res = c3._enter_shorts_live(1)
ok(res == (12.0, 11.0), "entry succeeds after stepping down")
ok(calls == [5, 4, 3, 2], "tried 5->4->3->2 lots in order")
ok(c3.lots == 2 and c3.qty == 100, "final size 2 lots (both legs equal, qty=lot_size*2)")
ok(covers["n"] == 3, "partial cover ran before each smaller retry")

print("\n  -- step-down gives up at zero -> raises margin (caller fails safe) --")
c4 = mk("live", lots=2, lot_size=50); c4._seeding = False; c4.reduce_lots = True
c4._sell_pair_live = lambda cyc: (_ for _ in ()).throw(RuntimeError("insufficient margin"))
c4._cover_partial_entry = lambda r: None
raised = False
try:
    c4._enter_shorts_live(1)
except Exception as e:
    raised = hedge_is_margin = "margin" in str(e).lower()
ok(raised, "exhausted step-down re-raises the margin error")

print("\n  -- non-margin error propagates immediately (no step-down) --")
c5 = mk("live", lots=5, lot_size=50); c5._seeding = False
n = {"c": 0}
def boom(cyc):
    n["c"] += 1
    raise RuntimeError("Order rejected: circuit limit")
c5._sell_pair_live = boom
try:
    c5._enter_shorts_live(1)
except Exception as e:
    ok("circuit" in str(e), "non-margin error raised")
ok(n["c"] == 1, "non-margin error does NOT retry/step down")

print(f"\n  {PASS} passed, {FAIL} failed\n")
sys.exit(1 if FAIL else 0)
