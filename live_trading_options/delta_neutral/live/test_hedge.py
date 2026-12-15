"""
live/test_hedge.py (DN) — auto-hedge umbrella + margin lot step-down for delta-neutral.
Run: ..\..\.venv\Scripts\python.exe live\test_hedge.py   (standalone, no broker)
"""
import sys, os, datetime as dt
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.stdout.reconfigure(encoding="utf-8")

from live import controller as C
from core.selector import CE, PE

PASS = FAIL = 0
def ok(cond, msg):
    global PASS, FAIL
    if cond: PASS += 1; print(f"    ok   {msg}")
    else:    FAIL += 1; print(f"    FAIL {msg}")

PARAMS = {
    "lots": 5, "strike_interval": {"NIFTY": 50}, "max_loss": 5000, "max_fresh_entries": 3,
    "product": "NRML", "max_lots": 15, "sl_limit_buffer": 2.0,
    "entry": {"NIFTY": {"0": {"target": 100, "sl": 200, "prefer_min": 80, "prefer_max": 120}}},
    "live_orders": {"tag": "dnstrangle"},
}
# chain {(strike,opt_type): ltp}: ATM 24500; CE richer above, PE below; wings ~₹7 far OTM.
CHAIN = {}
for n in range(0, 16):
    CHAIN[(24500 + n*50, CE)] = max(0.5, 120 - n*8)   # 24500:120 ... far OTM cheap
    CHAIN[(24500 - n*50, PE)] = max(0.5, 120 - n*8)

def mk():
    c = C.DNController("NIFTY", "2099-01-01", dt.date(2099, 1, 30), 0,
                       params=PARAMS, lot_size=50, kite=None,
                       symbol_lookup=lambda strike, side: f"NIFTY99X{strike}{side}")
    c.chain = dict(CHAIN); c.atm = 24500; c.spot = 24500.0
    return c

print("\n  -- pure helpers --")
ok(C._balanced_lot_sequence(5) == [5, 4, 3, 2, 1], "lot sequence steps down to 1")
# short CE 25000 / PE 24000; wings must be FURTHER OTM and nearest ₹7
w = C._pick_wings(CHAIN, 25000, 24000, 7)
ok(w["ce"] and w["ce"][0] > 25000, f"CE wing further OTM than short ({w['ce']})")
ok(w["pe"] and w["pe"][0] < 24000, f"PE wing further OTM than short ({w['pe']})")

print("\n  -- paper hedge deploy + square --")
c = mk(); c.hedge_premium = 7
picks = {CE: {"strike": 25000, "premium": 100}, PE: {"strike": 24000, "premium": 100}}
ok(c._deploy_hedge(picks) is True, "paper deploy returns True")
ok(c.hedge and c.hedge["up"] and c.hedge.get("paper"), "hedge up (paper)")
ok(c.hedge["ce_strike"] > 25000 and c.hedge["pe_strike"] < 24000, "wings beyond the shorts")
ok(c._deploy_hedge(picks) is True, "deploy idempotent while up")
# square at the chain LTPs
c._square_hedge("time square-off")
ok(c.hedge["squared"] and not c.hedge["up"], "hedge squared + down")
exp = round(((CHAIN[(c.hedge['ce_strike'], CE)] - c.hedge['ce_entry'])
            + (CHAIN[(c.hedge['pe_strike'], PE)] - c.hedge['pe_entry'])) * c.hedge['qty'], 2)
ok(c.hedge["pnl"] == exp, "paper square P&L = (exit-entry)*qty")

print("\n  -- never-naked gate: wings fail -> NO entry --")
c2 = mk(); c2.hedge_premium = 7
c2.executor._live = True; c2.executor.kite = object()     # force is_live True
c2._deploy_hedge = lambda picks: False
placed = {"n": 0}
c2._place_strangle_once = lambda picks: placed.__setitem__("n", placed["n"] + 1) or "ok"
c2._fresh_entry("09:30 window")
ok(placed["n"] == 0, "no strangle placed when hedge fails")
ok(c2.fresh_entries == 0, "fresh-entry count not consumed")

print("\n  -- margin lot step-down (legs equal) --")
c3 = mk(); c3.reduce_lots = True
c3.executor._live = True; c3.executor.kite = object()
c3.hedge_premium = None                                   # isolate step-down
seen = []
def fake_once(picks):
    seen.append(c3.lots)
    if c3.lots > 2:
        c3._entry_margin = True
        return "margin"
    return "ok"
c3._place_strangle_once = fake_once
c3._fresh_entry("09:30 window")
ok(seen == [5, 4, 3, 2], f"tried 5->4->3->2 ({seen})")
ok(c3.lots == 2 and c3.qty == 100, "final 2 lots, qty=100 (both legs equal)")

print("\n  -- step-down exhausted -> margin_halt --")
c4 = mk(); c4.reduce_lots = True; c4.lots = 2; c4.qty = 100
c4.executor._live = True; c4.executor.kite = object(); c4.hedge_premium = None
halted = {"n": 0}
c4._margin_halt = lambda msg: halted.__setitem__("n", halted["n"] + 1)
def always_margin(picks):
    c4._entry_margin = True; return "margin"
c4._place_strangle_once = always_margin
c4._fresh_entry("09:30 window")
ok(halted["n"] == 1, "margin_halt called once after ladder exhausted")

print("\n  -- non-margin fail: no step-down, no halt --")
c5 = mk(); c5.reduce_lots = True
c5.executor._live = True; c5.executor.kite = object(); c5.hedge_premium = None
n = {"c": 0}; halt = {"c": 0}
c5._margin_halt = lambda m: halt.__setitem__("c", halt["c"] + 1)
def fail_once(picks):
    n["c"] += 1; c5._entry_margin = False; return "fail"
c5._place_strangle_once = fail_once
c5._fresh_entry("09:30 window")
ok(n["c"] == 1, "non-margin fail tried once (no step-down)")
ok(halt["c"] == 0, "non-margin fail does NOT margin_halt")

print("\n  -- mid-day trim: _shrink_leg_to books the slice + stays protected --")
cA = mk()
legA = cA._build_leg(CE, {"strike": 25000, "premium": 40, "otm_level": 10, "why": "t"})
ok(cA._open_leg(legA, 40) is True, "paper open leg (5 lots) protected")
cA.position.set_leg(legA)
legA.entry_price = 100.0                         # fix entry for a clean P&L check
ok(legA.qty == 250 and legA.sl_verified, "leg live at 250 units, protected")
ok(cA._shrink_leg_to(legA, 3) is True, "trim 5 -> 3 lots succeeds")
ok(legA.qty == 150, "live leg now 150 units (3 lots)")
ok(legA.sl_verified, "leg re-protected after the trim")
ok(len(cA.position.history) == 1 and cA.position.history[0].qty == 100,
   "bought-back slice (2 lots = 100u) booked to history")
sliceA = cA.position.history[0]
ok(sliceA.entry_price == 100.0 and sliceA.exit_price is not None, "slice carries entry + exit")
exp = round((sliceA.entry_price - sliceA.exit_price) * sliceA.qty, 2)
ok(cA.position.realized() == exp, f"realized P&L = (entry-exit)*100 = {exp}")

print("\n  -- mid-day re-entry: BOTH legs step down equally on margin --")
cB = mk(); cB.reduce_lots = True
pe = cB._build_leg(PE, {"strike": 24000, "premium": 40, "otm_level": 10, "why": "t"})
cB._open_leg(pe, 40); cB.position.set_leg(pe); pe.entry_price = 100.0
new_ce = cB._build_leg(CE, {"strike": 25000, "premium": 40, "otm_level": 10, "why": "t"})
tries = []
def fake_open_B(leg, prem, halt_on_margin=True):
    tries.append(cB.lots)
    if cB.lots > 2:
        cB._entry_margin = True; return False     # broker says: not enough margin
    return True                                   # fits at 2 lots
cB._open_leg = fake_open_B
ok(cB._open_reentry_with_stepdown(new_ce, 40, pe) is True, "re-entry succeeds after step-down")
ok(tries == [5, 4, 3, 2], f"new leg tried 5->4->3->2 ({tries})")
ok(cB.lots == 2 and cB.qty == 100, "final 2 lots, qty=100")
ok(pe.qty == 100 and pe.sl_verified, "pre-existing PE leg trimmed to 100u and still protected")
ok(new_ce.qty == 100, "new CE leg sized to 100u — legs equal")
bought = sum(l.qty for l in cB.position.history)
ok(bought == 150, f"3 lots (150u) booked back across the trims ({bought})")

print("\n  -- mid-day re-entry: ladder exhausted -> margin_halt --")
cC = mk(); cC.reduce_lots = True; cC.lots = 2; cC.qty = 100
peC = cC._build_leg(PE, {"strike": 24000, "premium": 40, "otm_level": 10, "why": "t"})
cC._open_leg(peC, 40); cC.position.set_leg(peC); peC.entry_price = 100.0
halted = {"n": 0}; cC._margin_halt = lambda m: halted.__setitem__("n", halted["n"] + 1)
def always_margin_C(leg, prem, halt_on_margin=True):
    cC._entry_margin = True; return False
cC._open_leg = always_margin_C
new_ceC = cC._build_leg(CE, {"strike": 25000, "premium": 40, "otm_level": 10, "why": "t"})
ok(cC._open_reentry_with_stepdown(new_ceC, 40, peC) is False, "exhausted re-entry returns False")
ok(halted["n"] == 1, "margin_halt called once after the ladder is exhausted")

print("\n  -- mid-day re-entry: non-margin fail -> no trim, no halt --")
cD = mk(); cD.reduce_lots = True
peD = cD._build_leg(PE, {"strike": 24000, "premium": 40, "otm_level": 10, "why": "t"})
cD._open_leg(peD, 40); cD.position.set_leg(peD); peD.entry_price = 100.0
halt = {"n": 0}; cD._margin_halt = lambda m: halt.__setitem__("n", halt["n"] + 1)
def fail_nonmargin_D(leg, prem, halt_on_margin=True):
    cD._entry_margin = False; return False
cD._open_leg = fail_nonmargin_D
new_ceD = cD._build_leg(CE, {"strike": 25000, "premium": 40, "otm_level": 10, "why": "t"})
ok(cD._open_reentry_with_stepdown(new_ceD, 40, peD) is False, "non-margin re-entry fail returns False")
ok(halt["n"] == 0, "no margin_halt on a non-margin failure")
ok(peD.qty == 250, "pre-existing leg NOT trimmed on a first-try non-margin fail")

print(f"\n  {PASS} passed, {FAIL} failed\n")
sys.exit(1 if FAIL else 0)
