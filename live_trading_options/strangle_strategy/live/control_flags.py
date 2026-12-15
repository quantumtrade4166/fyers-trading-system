"""
live/control_flags.py — cross-process control channel for the live engine.
=========================================================================

The dashboard (one process) and the live controller inside the V2 engine (another
process) can't call each other, so they talk through one small file:
    data/live_state/live_control.json  ->  {"mode": "paper"|"live", "kill": bool}

The dashboard WRITES it (KILL button, Paper/Live toggle); the controller READS it
(throttled) and obeys: kill -> flatten + stop; mode -> simulate vs place real orders.

Deliberately dead simple and file-based so it can never wedge the trading loop.
"""

import json
import datetime as _dt
import datetime as dt
from pathlib import Path

STATE_DIR = Path(__file__).resolve().parents[1] / "data" / "live_state"
STATE_DIR.mkdir(parents=True, exist_ok=True)
CONTROL_FILE = STATE_DIR / "live_control.json"      # legacy global (fallback)

_DEFAULT = {"mode": "paper", "kill": False, "qty": None, "mtm_stop": None,
            "hedge_premium": None, "hedge_delay": 7, "reduce_lots": True,
            "manual_entry": None, "updated": None}
# qty / mtm_stop are OPTIONAL per-index overrides set from the dashboard before arming.
# None = "use the config default" (the controller keeps its parameters.json-derived
# qty and MTM stop). A number overrides it. The controller applies them ONLY while flat
# so an open position is never resized mid-trade.
#
# hedge_premium : ₹ per wing. When set, before the strategy's FIRST live short the
#   engine buys a far-OTM CE and PE each trading nearest this premium (same expiry +
#   lots), as a day-long protective umbrella — see live/hedge.py. None = no hedge.
# hedge_delay   : seconds to wait after the hedge wings are confirmed filled before the
#   strategy's short legs are allowed to deploy (default 7).
# reduce_lots   : on a broker MARGIN rejection of the shorts, step lots down one at a
#   time (both legs kept equal) and retry until it deploys, instead of halting.


def _control_file(index: str = None, state_dir: Path = None) -> Path:
    """PER-INDEX arm switch so NIFTY and SENSEX are armed independently. `index=None`
    falls back to the legacy global file (backward compat).

    `state_dir` lets a SECOND strategy reuse this exact control channel with its own
    files (the delta-neutral strangle keeps its flags under its own data/live_state),
    so both strategies share one implementation and can never read each other's arm
    switch. Default = the VWAP strangle's directory, unchanged."""
    d = state_dir or STATE_DIR
    d.mkdir(parents=True, exist_ok=True)
    if index:
        return d / f"live_control_{index.upper()}.json"
    return d / CONTROL_FILE.name


def _is_stale_kill(d: dict) -> bool:
    """True when `kill` was pressed on an EARLIER day.

    KILL means "stop trading NOW" — it is an action taken during a session, not a
    standing setting. It used to persist in the file forever, so a kill pressed in
    the evening silently disabled the whole of the next day: the engine started,
    read kill=true, and went straight to done without ever attempting an entry.
    That is exactly what happened on 2026-09-01 (pressed 08-31 20:16; the 09:30
    NIFTY 0-DTE entry never fired and it was only noticed at 09:33).

    A kill from today still stands — only yesterday's is cleared."""
    if not d.get("kill"):
        return False
    stamp = str(d.get("updated") or "")[:10]
    if not stamp:
        return True                     # no date to trust -> do not let it linger
    return stamp != _dt.date.today().isoformat()


def read_control(index: str = None, state_dir: Path = None) -> dict:
    f = _control_file(index, state_dir)
    if f.exists():
        try:
            d = {**_DEFAULT, **json.loads(f.read_text())}
            if _is_stale_kill(d):
                # clear it in the FILE too, so the dashboard and every other reader
                # see the same thing and it cannot come back on the next read
                d["kill"] = False
                d["kill_cleared_from"] = d.get("updated")
                try:
                    f.write_text(json.dumps(d, indent=2))
                except Exception:
                    pass
                print(f"  [control] {index}: stale KILL from {d.get('kill_cleared_from')} "
                      f"cleared — it was pressed on an earlier day", flush=True)
            return d
        except Exception:
            pass
    return dict(_DEFAULT)


def write_control(index: str = None, mode: str = None, kill: bool = None,
                  qty: int = None, mtm_stop: float = None,
                  hedge_premium=None, hedge_delay: int = None, reduce_lots: bool = None,
                  manual_entry=None, state_dir: Path = None) -> dict:
    c = read_control(index, state_dir)
    wrote = False
    if mode is not None:
        new_mode = "live" if str(mode).lower() == "live" else "paper"
        if new_mode != c.get("mode"):
            wrote = True
        c["mode"] = new_mode
        # When disarming, clear size overrides so the NEXT arm starts from defaults,
        # not from whatever the previous arm had (this was showing 585 qty on Kotak Rohit).
        if new_mode == "paper" and c.get("qty") is not None:
            c["qty"] = None
            wrote = True
        if new_mode == "paper" and c.get("mtm_stop") is not None:
            c["mtm_stop"] = None
            wrote = True
    if kill is not None:
        if c.get("kill") != bool(kill):
            wrote = True
        c["kill"] = bool(kill)
    if qty is not None:                     # set an explicit size override (0/None-safe)
        new_qty = int(qty) if qty else None
        if new_qty != c.get("qty"):
            wrote = True
        c["qty"] = new_qty
    if mtm_stop is not None:                # set an explicit MTM-stop override
        new_mtm = float(mtm_stop) if mtm_stop else None
        if new_mtm != c.get("mtm_stop"):
            wrote = True
        c["mtm_stop"] = new_mtm
    if hedge_premium is not None:           # ₹/wing for the auto-hedge umbrella (0 = off)
        new_hp = float(hedge_premium) if hedge_premium else None
        if new_hp != c.get("hedge_premium"):
            wrote = True
        c["hedge_premium"] = new_hp
    if hedge_delay is not None:             # secs wings-first before the shorts fire
        new_hd = int(hedge_delay)
        if new_hd != c.get("hedge_delay"):
            wrote = True
        c["hedge_delay"] = new_hd
    if reduce_lots is not None:             # step lots down on a margin reject
        if bool(reduce_lots) != c.get("reduce_lots"):
            wrote = True
        c["reduce_lots"] = bool(reduce_lots)
    if manual_entry is not None:            # one-shot "Enter now" request (epoch secs); the
        c["manual_entry"] = float(manual_entry)   # controller fires once, ignores it if stale
        wrote = True
    if wrote or mode is not None:
        c["updated"] = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        _control_file(index, state_dir).write_text(json.dumps(c, indent=2))
    return c
