"""test_force_entry.py — the MANUAL 'Enter now' path in LiveTrigger.

OFFLINE, no broker, no network. Verifies force_entry() behaves like a real fill as
far as the state machine is concerned, so exits + further signals stay consistent, and
that it is refused when it must be (already in a position, or the day is done).

    .venv\\Scripts\\python.exe live_trading_options/strangle_strategy/live/test_force_entry.py
"""
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")
sys.path.insert(0, str(Path(__file__).resolve().parent))

from trigger_engine import LiveTrigger

PASS = FAIL = 0


def check(name, got, want):
    global PASS, FAIL
    if got == want:
        PASS += 1
        print(f"    ok   {name}")
    else:
        FAIL += 1
        print(f"    FAIL {name}: got {got!r}, want {want!r}")


def make():
    entries, exits = [], []
    t = LiveTrigger(lambda p, c, r: entries.append((p, c, r)),
                    lambda p, c, r: exits.append((p, c, r)),
                    max_entries=4, entry_cutoff="14:30", square_off="15:15")
    return t, entries, exits


print("\n  -- force_entry fires once, flat -> in position --")
t, entries, exits = make()
ok = t.force_entry(31.5, "10:45")
check("returns True while flat", ok, True)
check("on_entry called once", len(entries), 1)
check("priced at the current premium", entries[0][0], 31.5)
check("cycle counted (entries=1)", t.entries, 1)
check("now in position", t.in_pos, True)
check("reason marks it MANUAL", "MANUAL" in entries[0][2], True)

print("\n  -- a second press while in a position is refused (no double entry) --")
ok2 = t.force_entry(30.0, "10:46")
check("returns False in position", ok2, False)
check("still only one entry", len(entries), 1)

print("\n  -- the fill-candle's own close does NOT also exit it --")
t.on_candle_close({"time": "10:45", "open": 40, "close": 45, "low": 30, "high": 46, "vwap": 42})
check("no exit on the entry candle", len(exits), 0)
check("still in position", t.in_pos, True)

print("\n  -- a later close ABOVE vwap exits normally (state stayed consistent) --")
t.on_candle_close({"time": "10:50", "open": 44, "close": 48, "low": 43, "high": 49, "vwap": 45})
check("exit fired", len(exits), 1)
check("exit at the close", exits[0][0], 48.0)
check("flat again", t.in_pos, False)

print("\n  -- force_entry is refused once the day is done --")
t2, e2, x2 = make()
t2.done = True
check("returns False when done", t2.force_entry(20.0, "11:00"), False)
check("no entry when done", len(e2), 0)

print("\n  -- a manual entry then a normal square-off at 15:15 --")
t3, e3, x3 = make()
t3.force_entry(25.0, "13:00")
t3.on_candle_close({"time": "15:15", "open": 22, "close": 23, "low": 21, "high": 24, "vwap": 30})
check("square-off exit fired", len(x3), 1)
check("square-off ends the day", t3.done, True)

print(f"\n  {PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
