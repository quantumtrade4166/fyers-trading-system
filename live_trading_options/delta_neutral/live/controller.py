"""
live/controller.py — the delta-neutral strangle state machine for ONE index.
============================================================================

Drives one index's day:

    09:30            enter a strangle at the target premium, both legs atomically,
                     each with a resting stop at the exchange
    every 15 min     inside a 1-minute window only, re-balance:
                     - both legs live and one is >= 2x the other -> replace the
                       smaller leg with a strike just below the open leg's premium
                     - one leg live (the other was stopped out) -> re-enter that
                       side by the same "just below" rule
                     - flat -> re-open a fresh strangle at the target premium,
                       UNLESS the position went flat by being stopped out on both
                       legs, which ends the day
    (0 DTE only)     the leg stop tightens on a schedule — 40 -> 30 at 12:00 ->
                     20 at 14:00 — each step arming only once every open leg is
                     far enough below the current stop for the new one to be
                     placeable at all
    15:14            cancel every stop, cover everything, done for the day

Three ways the day ends early: the max-loss limit, the KILL switch, and both legs
being stopped out. All of them stop new orders permanently for that session.

Two rules override everything else and are enforced on EVERY tick, not just at
decision points:

  1. NO SHORT WITHOUT A STOP. A leg is only OPEN once its stop is confirmed
     resting at the exchange. A leg that fills but cannot be protected is bought
     straight back. `Position.unprotected_legs()` must be empty at the end of
     every tick, and the snapshot publishes it so the UI can show the truth.

  2. NO INCOMPLETE STRANGLE AT ENTRY. If one leg of a fresh entry will not fill
     or will not take a stop, the other leg is covered immediately.

Single-legged running IS allowed — but only between a stop-out and the next
adjustment window, which is the behaviour the strategy asks for. It is surfaced
as a warning state rather than hidden.

Own book, never the broker's netted position: all sizing and P&L come from this
strategy's own `dnstrangle`-tagged fills, so the user's manual trades on the same
strikes can never confuse it.
"""

import sys
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

import json
import datetime as dt
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import windows as W
from core.selector import (atm_strike, select_entry_leg, select_reentry_leg,
                           needs_adjustment, CE, PE)
from live.position import Position, Leg
from live.executor import Executor
from live.broker import audit_log, read_control

STATE_DIR = ROOT / "data" / "live_state"
STATE_DIR.mkdir(parents=True, exist_ok=True)


# ── hedge helpers (module-level: defined HERE, never imported from the sibling
# `live/` package, which the broker-loader note warns resolves ambiguously) ──
def _balanced_lot_sequence(start_lots: int) -> list:
    """Lot counts to try on a margin reject, high→low, both legs kept equal."""
    n = int(start_lots)
    return list(range(n, 0, -1)) if n >= 1 else []


def _pick_wings(chain: dict, short_ce: int, short_pe: int, premium: float) -> dict:
    """From the chain {(strike,opt_type): ltp}, pick the CE wing ABOVE the short CE
    and the PE wing BELOW the short PE whose LTP is NEAREST `premium` (tie → cheaper).
    Returns {"ce": (strike, ltp) | None, "pe": (strike, ltp) | None}."""
    ce = [(s, float(l)) for (s, ot), l in chain.items()
          if ot == CE and l is not None and float(l) > 0 and (short_ce is None or s > short_ce)]
    pe = [(s, float(l)) for (s, ot), l in chain.items()
          if ot == PE and l is not None and float(l) > 0 and (short_pe is None or s < short_pe)]
    near = lambda c: min(c, key=lambda sl: (abs(sl[1] - premium), sl[1])) if c else None
    return {"ce": near(ce), "pe": near(pe)}


class DNController:
    def __init__(self, index: str, date_str: str, expiry, dte: int, *,
                 params: dict, lot_size: int, kite=None, symbol_lookup=None,
                 shadow: bool = False):
        # A SHADOW controller is the paper benchmark: identical strategy, identical
        # ticks, fills simulated at the touch. It runs the whole day no matter what
        # the arm switch or the KILL button say, because its job is to answer "what
        # would the strategy have made, untouched" — which is only meaningful if
        # nothing interferes with it. Compare its P&L against the live book and the
        # difference is execution: slippage, fill quality, rejected orders.
        self.shadow = shadow
        self.index, self.date, self.expiry, self.dte = index, date_str, expiry, dte
        self.params = params
        self.lot_size = lot_size
        self.lots = int(params.get("lots", 1))
        self.qty = self.lot_size * self.lots
        self.interval = params["strike_interval"][index]
        self.ratio = float(params.get("adjust_trigger_ratio", 2.0))
        self.max_loss = abs(float(params.get("max_loss", 1000)))
        self.max_fresh = int(params.get("max_fresh_entries", 3))
        self.wcfg = params.get("adjust_windows", {})
        self.entry_time = params.get("entry_time", "09:30")
        self.square_off = params.get("square_off", "15:14")

        # per-index/DTE entry rule (target premium + preferred band + stop level)
        rule = (params.get("entry", {}).get(index, {}) or {}).get(str(dte), {}) or {}
        self.target = rule.get("target")
        self.prefer_min, self.prefer_max = rule.get("prefer_min"), rule.get("prefer_max")
        self.trades_allowed = dte in (0, 1) and self.target is not None

        # `sl` is the level in force RIGHT NOW. On expiry day it tightens through
        # `sl_schedule` as the session runs on; every use of a stop level in this
        # class reads self.sl, so entries, re-entry selection and stop placement
        # all follow the schedule without any of them knowing it exists.
        self.sl_open = rule.get("sl")            # the level the day started on
        self.sl = self.sl_open
        self.sl_steps = [(s["from"], float(s["sl"]))
                         for s in (rule.get("sl_schedule") or [])]
        self.sl_arm_gap = float(params.get("sl_arm_gap", 10))
        self.sl_watchdog_gap = float(params.get("sl_watchdog_gap", 10))
        self.sl_step_i = 0                       # how many steps have taken effect
        self.sl_history: list[dict] = []
        self._sl_defer_logged = None

        # points between the SL trigger and its limit. Config may give one number
        # for everything or a per-index map (Sensex premiums are ~4x Nifty's, so
        # the same gap in POINTS is a very different gap in practice).
        buf = params.get("sl_limit_buffer", 2.0)
        self.sl_buffer = float(buf.get(index, 2.0) if isinstance(buf, dict) else buf)
        self.product = params.get("product", "NRML")
        self.executor = Executor(index, expiry, tag=params.get("live_orders", {})
                                 .get("tag", "dnstrangle"), kite=kite, live=False,
                                 clock=self._hm, sl_buffer=self.sl_buffer,
                                 product=self.product)
        self._symbol_lookup = symbol_lookup      # (strike, opt_type) -> fyers symbol

        self.position = Position()
        self.mode = "paper"
        self.killed = False
        self.kill_reason = None
        self.done = False                        # trading finished for the day
        self.entered = False                     # the 09:30 entry has been attempted
        self.fresh_entries = 0
        self.done_windows: set[str] = set()
        self.events: list[dict] = []
        self.mtm_series: list[dict] = []
        self.chain: dict = {}
        self.spot = None
        self.atm = None
        self._now = None
        self._last_ctrl = 0.0
        self._last_tick_write = 0.0
        self._last_stop_poll = 0.0
        self._last_heartbeat = None
        self._suffix = "_PAPER" if shadow else ""
        # Legs whose buy-back did NOT fill. side -> reason. While this is non-empty
        # the day is NOT over: the stop has already been cancelled by the time we
        # try to cover, so a leg left behind is a naked short with nothing watching
        # it. Retried every tick, at a rising price, until the broker confirms.
        self.margin_halt = None                  # broker message, if funds ran out
        # ── HEDGE umbrella + margin lot step-down ─────────────────────────────
        # Buy far-OTM CE+PE wings (nearest hedge_premium) BEFORE the first short,
        # hold all day, square at EOD once the shorts are flat. On a margin reject,
        # step lots down (both legs equal) and retry. See the VWAP strangle twin.
        self.hedge_premium = None                # ₹/wing from the dashboard; None = off
        self.hedge_delay = 7                     # secs wings-first before the shorts
        self.reduce_lots = True                  # step lots down on a margin reject
        self.hedge = None                        # deployed-umbrella state dict (None = down)
        self._entry_margin = False               # set by _open_leg(halt_on_margin=False)
        # set when the BROKER could not be confirmed flat. While this is set the day
        # is never 'done' and the tab shows an alarm — we do not assume safety.
        self.unconfirmed: dict | None = None
        self._sized_from_control = False         # first control read always sizes
        self.stuck: dict[str, str] = {}
        self.stuck_attempts = 0
        self._last_stuck_try = 0.0

    # ── logging ──────────────────────────────────────────────────────────
    def _log(self, etype: str, **fields):
        """Record one action — in the snapshot AND in the append-only audit file.

        EVERYTHING is audited, paper included, tagged with the mode. The audit log
        is the only record that survives a crash (the snapshot is overwritten and
        stdout is buffered), and a paper day is exactly when you most want to be
        able to reconstruct what the strategy thought it was doing."""
        ev = {"t": self._hm(), "type": etype, **fields}
        self.events.append(ev)
        tag = f"{self.index}~paper" if self.shadow else self.index
        print(f"  [dn] {tag} {etype}: "
              + " ".join(f"{k}={v}" for k, v in fields.items()), flush=True)
        if not self.shadow:
            audit_log(self.index, etype.upper(), mode=self.mode, **fields)

    def _hm(self) -> str:
        return (self._now or dt.datetime.now()).strftime("%H:%M:%S")

    # ── marks ────────────────────────────────────────────────────────────
    def _mark(self, leg) -> float | None:
        if leg is None:
            return None
        v = self.chain.get((leg.strike, leg.opt_type))
        return None if v is None else float(v)

    def marks(self) -> dict:
        out = {}
        for leg in (self.position.ce, self.position.pe):
            if leg is not None:
                m = self._mark(leg)
                if m is not None:
                    out[leg.symbol] = m
        return out

    # ── control channel (arm / kill / qty / max loss) ─────────────────────
    def _check_control(self):
        import time
        now = time.monotonic()
        if now - self._last_ctrl < 1.0:
            return
        self._last_ctrl = now
        try:
            c = read_control(self.index)
        except Exception:
            return
        # size + max-loss changes apply ONLY while flat, so an open position can
        # never be resized underneath itself — EXCEPT the first read after start.
        # A restart mid-position rebuilds the legs from the broker, so the book is
        # not flat, and the flat-only rule used to leave qty at config's 1 lot and
        # max loss at config's default for the rest of the day. On 2026-09-22 the
        # engine restarted at 09:51 holding 8 lots; the 10:15 adjustment then
        # opened the replacement PE at 65 instead of 520, and max loss sat at
        # 5,000 instead of 14,000. The first read is not a resize — it restores
        # the size the position was opened at.
        if self.position.is_flat or not self._sized_from_control:
            q = c.get("qty")
            if isinstance(q, (int, float)) and q > 0 and q % self.lot_size == 0 \
                    and (q // self.lot_size) <= int(self.params.get("max_lots", 15)) \
                    and int(q) != self.qty:
                self.qty = int(q)
                self.lots = int(q) // self.lot_size
            m = c.get("mtm_stop")
            if isinstance(m, (int, float)) and m > 0:
                self.max_loss = abs(float(m))
            hp = c.get("hedge_premium")
            self.hedge_premium = float(hp) if isinstance(hp, (int, float)) and hp > 0 else None
            self._sized_from_control = True
        hd = c.get("hedge_delay")
        if isinstance(hd, (int, float)) and hd >= 0:
            self.hedge_delay = int(hd)
        self.reduce_lots = bool(c.get("reduce_lots", True))
        if self.shadow:
            # size + max-loss track the live book so the comparison is like for
            # like, but arming and KILL are deliberately ignored — see __init__
            return
        new_mode = c.get("mode")
        if new_mode in ("paper", "live") and new_mode != self.mode:
            self.mode = new_mode
            self.executor.set_live(new_mode == "live")
            audit_log(self.index, "ARM" if new_mode == "live" else "DISARM",
                         mode=new_mode, dte=self.dte, qty=self.qty,
                         max_loss=self.max_loss)
        elif new_mode in ("paper", "live"):
            self.executor.set_live(new_mode == "live")
        if c.get("kill") and not self.killed:
            audit_log(self.index, "KILL_PRESSED", live_legs=self.position.n_live)
            self._kill("kill switch")

    def _kill(self, reason: str):
        if not self.killed:
            self.killed = True
            self.kill_reason = reason
        if not self.position.is_flat:
            self._flatten(reason)
        # A failed cover leaves the leg live and registered in `self.stuck`; the day
        # is NOT over until the retry loop actually gets us out.
        self.done = (self.position.is_flat and not self.stuck
                     and self.unconfirmed is None)

    def restore_paper(self) -> bool:
        """Bring the PAPER book back exactly where it was, from its own snapshot.

        The paper book exists to answer "what would the strategy have done, left
        alone all day" — and that answer is worthless if it silently restarts
        whenever the live engine does. On 2026-09-01 an engine restart at 09:38
        (to clear a latched KILL) took the shadow with it; the fresh one had no
        memory of the 09:30 entry, entered at 09:45 instead, and the day's -6,058
        was a 09:45-entry day rather than the strategy as designed.

        Live NEVER uses this. A real position is whatever the BROKER says it is;
        trusting a file for that is how a restart opens a second strangle on top
        of a live one. Paper has no broker, so its own snapshot IS the truth.

        Returns True when a previous session was picked up."""
        if not self.shadow:
            raise RuntimeError("restore_paper is for the paper book only")
        f = STATE_DIR / f"{self.date}_{self.index}_DN{self._suffix}.json"
        if not f.exists():
            return False
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except Exception as e:
            print(f"  [dn] {self.index}~paper snapshot unreadable ({e}) — starting fresh")
            return False
        if d.get("date") != self.date or d.get("index") != self.index:
            return False                       # a different day/index — ignore it

        self.position = Position.from_dict(d.get("position") or {})
        self.events = list(d.get("events") or [])
        self.mtm_series = list(d.get("mtm_series") or [])
        self.entered = bool(d.get("entered"))
        self.fresh_entries = int(d.get("fresh_entries") or 0)
        self.done_windows = set(d.get("windows_done") or [])
        self.killed = bool(d.get("killed"))
        self.kill_reason = d.get("kill_reason")
        self.done = bool(d.get("done"))
        self.sl_history = list(d.get("sl_history") or [])
        # the stop level and how far the schedule has advanced must survive too,
        # or a restart re-arms steps the day has already taken
        if d.get("sl") is not None:
            self.sl = d["sl"]
        self.sl_step_i = int(d.get("sl_step_i") or 0)
        # the executor's order counter, so paper order ids stay unique
        self._log("paper_restored", legs=self.position.n_live,
                  closed=len(self.position.history), entered=self.entered,
                  entries=self.fresh_entries, sl=self.sl,
                  windows=len(self.done_windows), realized=self.position.realized())
        return True

    # ── restart recovery ─────────────────────────────────────────────────
    def reconcile_broker(self):
        """Rebuild today's position from THIS strategy's own broker orders.

        Called once at startup. Without it, an engine restarted mid-day begins
        flat, sees `is_flat` at the next adjustment window, and opens a SECOND
        strangle on top of the one still live at the broker. (That class of bug —
        a restart losing the real position — is what made the VWAP strangle's KILL
        fail to square off on 13-Aug.)

        TAG-SCOPED to `dnstrangle`, and built from our own order ids rather than
        the broker's netted position, so the user's manual trades on the same
        strikes cannot be mistaken for ours.

        Legs recovered here are matched to their still-resting stop orders, so a
        recovered position is correctly seen as PROTECTED and is not covered by
        the protection invariant.
        """
        if not self.executor.broker_ready:
            return
        from live.broker import kite_executor as kx
        kite, tag = self.executor.kite, self.executor.tag
        # read the day's decisions BEFORE anything here persists over the file
        prior = self._read_live_snapshot()
        try:
            fills = kx.strategy_fills(kite, tag)
            stops = kx.resting_stops(kite, tag)
        except Exception as e:
            audit_log(self.index, "RECONCILE_FAIL", error=f"{type(e).__name__}: {e}")
            return

        # THIS index only. The tag is shared by NIFTY (NFO) and SENSEX (BFO), so
        # without this each controller tried to rebuild the other's contracts and
        # logged RECONCILE_SKIP for every one of them.
        ex = self.executor.exchange
        fills = [f for f in fills if (f.get("exchange") or ex) == ex]
        stops = [x for x in stops if (x.get("exchange") or ex) == ex]
        if not fills:
            self._restore_day(prior)
            return

        self.entered = True             # the day's entry clearly already happened
        stop_by_sym = {x["tradingsymbol"]: x for x in stops}
        recovered, closed_n = [], 0
        contracts = {}

        def contract(ts):
            if ts not in contracts:
                contracts[ts] = kx.contract_for(kite, ex, ts)
            return contracts[ts]

        for ts, (opens, closes) in self._fifo_book(fills).items():
            c = contract(ts)
            if c is None or c["opt_type"] not in (CE, PE):
                audit_log(self.index, "RECONCILE_SKIP", symbol=ts,
                          reason="contract not found in the instrument dump")
                continue
            side = c["opt_type"]

            # CLOSED legs of the day. These are what realized P&L — and therefore
            # the max-loss check — is computed from. A restart used to rebuild only
            # the OPEN legs, so realized reset to zero: on 2026-09-22 a +8,164 day
            # showed as 0 after the 11:18 restart, and a losing day would have got
            # its whole max-loss budget a second time.
            for cl in closes:
                leg = Leg(side, c["strike"], ts, cl["qty"], exchange=ex,
                          reason="recovered from the broker after a restart")
                leg.product = self._broker_product(ts) or self.product
                leg.mark_filled(cl["entry_oid"], cl["entry_px"], cl["entry_t"])
                leg.mark_closed(cl["exit_px"], cl.get("reason") or "closed before restart",
                                cl["exit_oid"], cl["exit_t"])
                self.position.history.append(leg)
                closed_n += 1

            qty = sum(o["qty"] for o in opens)
            if qty <= 0:
                continue
            entry = round(sum(o["qty"] * o["px"] for o in opens) / qty, 4)
            leg = Leg(side, c["strike"], ts, qty, exchange=ex,
                      reason="recovered from the broker after a restart")
            # The product the position is REALLY held in, not what config says now.
            # A cover sent in the wrong product does not close the short — it opens
            # a long beside it and leaves the short running.
            leg.product = self._broker_product(ts) or self.product
            leg.mark_filled(opens[-1]["oid"], entry, opens[-1]["t"])
            st = stop_by_sym.get(ts)
            if st:
                # recovered from a REAL resting order, so this one IS at the broker
                leg.mark_protected(st["order_id"], st.get("trigger_price") or self.sl,
                                   at_broker=True, time_str=self._hm())
            # no resting stop -> stays NAKED, and _enforce_protection replaces it
            self.position.set_leg(leg)
            recovered.append(f"{c['strike']}{side}x{qty}@{entry}"
                             f"{'' if st else ' (NO STOP)'}")

        self._restore_day(prior)
        audit_log(self.index, "RECONCILE", fills=len(fills), stops=len(stops),
                  recovered=", ".join(recovered) or "nothing open",
                  closed=closed_n, realized=self.position.realized(),
                  shape=("strangle" if self.position.is_complete
                         else "single leg" if self.position.is_single else "flat"))
        print(f"  [dn] {self.index} reconciled: {', '.join(recovered) or 'nothing open'}"
              f"  (+{closed_n} closed, realized {self.position.realized()})", flush=True)
        self.persist()

    @staticmethod
    def _fifo_book(fills: list) -> dict:
        """Match our own fills per contract, first-in first-out.

        Returns {tradingsymbol: (opens, closes)}: `opens` are the sells still short,
        `closes` one entry per buy that covered them, with the matched entry price.
        FIFO is exact for realized P&L even when a strike is sold, covered and sold
        again the same day."""
        book = {}
        for f in sorted(fills, key=lambda x: (x.get("fill_time") or "", x.get("order_id") or "")):
            ts = f["tradingsymbol"]
            opens, closes = book.setdefault(ts, ([], []))
            q, px = int(f["qty"] or 0), float(f.get("avg_price") or 0)
            if q <= 0:
                continue
            if f["side"] == "SELL":
                opens.append({"qty": q, "px": px, "oid": f.get("order_id"), "t": f.get("fill_time")})
                continue
            take_total, cost = 0, 0.0
            first = None
            while q > 0 and opens:
                o = opens[0]
                take = min(q, o["qty"])
                first = first or o
                cost += take * o["px"]
                take_total += take
                o["qty"] -= take
                q -= take
                if o["qty"] == 0:
                    opens.pop(0)
            if take_total:
                closes.append({"qty": take_total, "entry_px": round(cost / take_total, 4),
                               "entry_oid": first["oid"], "entry_t": first["t"],
                               "exit_px": px, "exit_oid": f.get("order_id"),
                               "exit_t": f.get("fill_time")})
        return book

    def _read_live_snapshot(self) -> dict:
        f = STATE_DIR / f"{self.date}_{self.index}_DN{self._suffix}.json"
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            return {}
        return d if (d.get("date") == self.date and d.get("index") == self.index) else {}

    def _restore_day(self, d: dict):
        """Bring back the day's DECISIONS after a restart — never its holdings.

        What the strategy HOLDS always comes from the broker (above). What it has
        DECIDED lives only in this process: which windows already ran, how many
        fresh entries it has used, how far the stop schedule has advanced, whether
        the day already ended. Losing those on a restart meant a window could run a
        second adjustment, the entry budget reset, the stop schedule re-armed steps
        already taken, and a day that had been halted resumed trading by itself.

        One exception: a halt caused by the KILL button is NOT restored from here.
        The control file is the authority for that — today's KILL still stands on
        its own, and clearing it there (GO LIVE) must actually resume."""
        if not d:
            return
        self.events = list(d.get("events") or []) + self.events
        self.mtm_series = list(d.get("mtm_series") or [])
        self.entered = self.entered or bool(d.get("entered"))
        self.fresh_entries = max(self.fresh_entries, int(d.get("fresh_entries") or 0))
        self.done_windows |= set(d.get("windows_done") or [])
        sl, step = d.get("sl"), int(d.get("sl_step_i") or 0)
        if sl is not None and self.sl_open is not None and float(sl) <= float(self.sl_open):
            self.sl, self.sl_step_i = float(sl), step
            self.sl_history = list(d.get("sl_history") or [])
        reason = d.get("kill_reason") or ""
        if d.get("margin_halt"):
            self.margin_halt = d["margin_halt"]
        if (d.get("killed") or d.get("done")) and reason != "kill switch":
            self.killed = bool(d.get("killed"))
            self.done = bool(d.get("done"))
            self.kill_reason = reason or None
            # A day that had already ended must not be holding anything. If the
            # broker says otherwise, the exit that should have closed it did not
            # finish — so finish it, through the same never-give-up path.
            if not self.position.is_flat:
                for leg in self.position.live_legs():
                    self.stuck[leg.opt_type] = f"day already ended ({reason or 'done'}) — still open at restart"
                self.done = False
        self._log("day_restored", windows=len(self.done_windows),
                  entries=self.fresh_entries, sl=self.sl, step=self.sl_step_i,
                  killed=self.killed, done=self.done, margin_halt=bool(self.margin_halt),
                  stuck=sorted(self.stuck))

    # ── the tick ─────────────────────────────────────────────────────────
    def on_tick(self, chain: dict, spot: float, now: dt.datetime):
        """One market update. `chain` is {(strike, 'CE'|'PE'): ltp}."""
        self._now = now
        self.chain = chain or self.chain
        if spot:
            self.spot = float(spot)
            self.atm = atm_strike(self.spot, self.interval)
        self._check_control()

        # Before anything else: a leg whose cover did not fill is still short at
        # the broker with its stop already cancelled. Nothing matters more, and no
        # early return below is allowed to skip it.
        self._retry_stuck()

        self._check_sl_step(now)
        self._heartbeat(now)

        if not self.trades_allowed:
            self._write_tick()
            return

        self._detect_stops()
        self._stop_watchdog()
        self._enforce_protection()

        if not self.position.is_flat:
            mtm = self.position.mtm(self.marks())
            if mtm <= -self.max_loss and not self.killed:
                self._log("max_loss_hit", mtm=mtm, limit=-self.max_loss)
                self._kill(f"max loss hit ({mtm} <= -{self.max_loss})")
                self._write_tick()
                return

        if W.past_square_off(now, self.square_off):
            if not self.done and not self.stuck:
                self._flatten("15:14 square-off")
            # `done` means the position is genuinely gone, not merely attempted.
            self.done = (self.position.is_flat and not self.stuck
                     and self.unconfirmed is None)
            self._write_tick()
            return

        if not (self.done or self.killed):
            if not self.entered and W.is_entry_time(now, self.entry_time):
                self.entered = True
                self._fresh_entry("09:30 entry")
            else:
                key = W.window_key(now, first=self.wcfg.get("first", "09:45"),
                                   last=self.wcfg.get("last", "15:00"),
                                   every_minutes=self.wcfg.get("every_minutes", 15),
                                   window_seconds=self.wcfg.get("window_seconds", 60))
                if key and key not in self.done_windows:
                    self.done_windows.add(key)
                    self._run_window(key)

        self._write_tick()

    # ── stop detection + continuous broker verification ──────────────────
    def _detect_stops(self):
        """Notice a leg whose stop has fired, AND keep confirming the stops that
        have not.

        PAPER simulates the exchange: the stop fills the moment the premium trades
        at or through the trigger. LIVE asks the broker — the exchange owns the
        stop, so its fill is the truth, not our tick stream.

        The verification half matters as much as the detection half. A stop can
        stop existing without ever firing: cancelled by hand in Kite, rejected
        late, or dropped in a broker-side event. Confirming it on every poll means
        a leg that has quietly lost its protection is demoted to NAKED within
        seconds and the protection invariant replaces it — instead of the terminal
        showing a shield for an order that is no longer there."""
        import time
        live = self.executor.is_live
        if not live:
            # Backtest only: `adverse_chain` (set by the historical harness) carries
            # each option's 1-MINUTE HIGH — the worst price the premium traded at
            # inside the bar. A real resting stop at the exchange fires on that
            # intrabar extreme and fills at its trigger; detecting on the bar CLOSE
            # alone misses spikes that revert before the minute mark and makes the
            # book look better than it really was. When no adverse chain is set
            # (live paper on ticks) this falls back to the close mark with the fill
            # unchanged, so nothing but the historical backtest is affected.
            adverse = getattr(self, "adverse_chain", None)
            for side in (CE, PE):
                leg = self.position.leg(side)
                if leg is None or not leg.is_live or leg.sl_trigger is None:
                    continue
                av = adverse.get((leg.strike, leg.opt_type)) if adverse else None
                if av is not None:
                    hit = float(av) >= leg.sl_trigger
                    fill = leg.sl_trigger          # resting stop fills at its trigger
                else:
                    m = self._mark(leg)
                    hit = m is not None and m >= leg.sl_trigger
                    fill = max(m, leg.sl_trigger) if m is not None else None
                if hit and fill is not None:
                    leg.mark_stopped(fill, self._hm())
                    self._log("stop_hit", side=side, strike=leg.strike,
                              trigger=leg.sl_trigger, fill=leg.exit_price, paper=True)
                    self._retire(side)
                    if self.position.is_flat:
                        self._stopped_flat()
                        return
            return

        if (time.monotonic() - self._last_stop_poll) < 2.0:
            return
        self._last_stop_poll = time.monotonic()
        from live.broker import kite_executor as kx
        try:
            book = kx.orders_by_id(self.executor.kite, self.executor.tag)
        except Exception as e:
            self._log("broker_poll_failed", error=f"{type(e).__name__}: {e}")
            return

        for side in (CE, PE):
            leg = self.position.leg(side)
            if leg is None or not leg.is_live or leg.sl_order_id is None:
                continue
            o = book.get(leg.sl_order_id)
            if o is None:                       # the stop is not in today's book at all
                if leg.sl_at_broker:
                    leg.mark_unprotected(self._hm())
                    self._log("stop_vanished", side=side, strike=leg.strike,
                              order=leg.sl_order_id,
                              note="not in the broker's order book — re-placing")
                continue
            if o["status"] == "COMPLETE":
                leg.mark_stopped(o.get("avg_price"), o.get("fill_time") or self._hm())
                self._log("stop_hit", side=side, strike=leg.strike,
                          trigger=leg.sl_trigger, limit=leg.sl_limit,
                          fill=o.get("avg_price"), order=leg.sl_order_id,
                          fill_time=o.get("fill_time"))
                self._retire(side)
                if self.position.is_flat:
                    self._stopped_flat()
                    return
            elif o["resting"]:
                leg.sl_at_broker = True         # re-confirmed this poll
                leg.sl_verified = True
                leg.sl_checked = self._hm()
            else:                                # CANCELLED / REJECTED / anything else
                leg.mark_unprotected(self._hm())
                self._log("stop_lost", side=side, strike=leg.strike,
                          order=leg.sl_order_id, status=o["status"],
                          note="stop no longer resting — re-placing")

    def _retire(self, side: str):
        self.position.retire(side)
        self._record_equity()

    def _stopped_flat(self):
        """Both legs have now been stopped out — the day is over.

        Being stopped on ONE leg is routine: the position runs single-legged until
        the next adjustment window re-enters that side. Being stopped on BOTH means
        the market has gone through the strategy in both directions, and re-opening
        into that is how a bad day becomes a much worse one. So a stop-out that
        leaves the position flat ends trading; no fresh strangle, no re-entry.

        Only stop-outs do this. An adjustment that leaves the position flat, or an
        entry that failed on a technicality, still get another go at the next
        window — those are not the market stopping us out.
        """
        self._log("stopped_out_flat",
                  reason="both legs stopped out — no re-entry, done for the day",
                  realized=self.position.realized())
        self._kill("both legs stopped out — done for the day")

    # ── the skipped-stop watchdog ────────────────────────────────────────
    def _stop_watchdog(self):
        """Cover a leg ourselves when its exchange stop has clearly been skipped.

        The stop is an SL with a limit (trigger 40, limit 42) because Zerodha will
        not accept SL-M on options. In a violent move the market can print straight
        through 42 without filling it — the order then rests, unfilled, while the
        leg keeps losing, and every screen still shows it protected. That is the
        one hole a resting stop cannot cover by itself.

        So: premium at or beyond trigger + `sl_watchdog_gap` while the leg is still
        live means the stop did not do its job. Cancel it and buy the leg back now,
        at the market, rather than waiting for the max-loss limit to notice.

        Runs on the TICK, not on the broker poll — the whole point is speed. It is
        also why it must run AFTER stop detection: a stop that genuinely filled is
        recognised first, so this only ever sees the skipped case.

        In paper the simulated stop always fills exactly at the trigger, so this
        cannot fire. It is a live-only safety net.
        """
        for side in (CE, PE):
            leg = self.position.leg(side)
            if leg is None or not leg.is_live or not leg.sl_trigger:
                continue
            m = self._mark(leg)
            if m is None or m < leg.sl_trigger + self.sl_watchdog_gap:
                continue
            self._log("stop_skipped", side=side, strike=leg.strike,
                      trigger=leg.sl_trigger, limit=leg.sl_limit, premium=m,
                      past_by=round(m - leg.sl_trigger, 2),
                      sl_order=leg.sl_order_id,
                      note="exchange stop did not fill — covering at market")
            # booked as a stop loss, because that is what it is — the exchange just
            # failed to execute it, so it must not read as a normal exit
            self._cover_and_retire(leg, f"stop loss (skipped at {leg.sl_trigger} — force covered)")
            if self.position.is_flat:
                self._stopped_flat()
                return

    # ── the protection invariant ─────────────────────────────────────────
    def _enforce_protection(self):
        """No short may exist without a confirmed stop. Runs every tick as the
        backstop for any path that leaves a leg unprotected — try once more to
        place the stop, and if that still fails, cover the leg."""
        for leg in list(self.position.unprotected_legs()):
            trigger = leg.sl_trigger or self.sl
            oid, ok, at_broker, limit = self.executor.place_stop(leg, trigger)
            if ok:
                leg.mark_protected(oid, trigger, at_broker, limit, self._hm())
                self._log("stop_placed", side=leg.opt_type, strike=leg.strike,
                          trigger=trigger, limit=limit, order=oid,
                          at_broker=at_broker, recovered=True)
                continue
            self._log("unprotected_cover", side=leg.opt_type, strike=leg.strike,
                      reason="stop could not be placed")
            self._cover_and_retire(leg, "no stop — covered for safety")

    # ── opening and closing single legs ──────────────────────────────────
    def _build_leg(self, side: str, cand: dict) -> Leg | None:
        """Turn a selection into a placeable leg.

        The tradingsymbol comes from the chain, which built it from Kite's own
        instrument dump — the same dump the order layer resolves against, so the
        contract we priced is by construction the contract we trade."""
        ts = self._symbol_lookup(cand["strike"], side) if self._symbol_lookup else None
        if not ts:
            self._log("leg_build_failed", side=side, strike=cand["strike"],
                      reason="strike not in the Kite chain")
            return None
        leg = Leg(side, cand["strike"], ts, self.qty, exchange=self.executor.exchange,
                  otm_level=cand.get("otm_level"), reason=cand.get("why"))
        return leg

    def _open_leg(self, leg: Leg, mark: float, halt_on_margin: bool = True) -> bool:
        """Sell one leg and protect it. Returns True only when the leg ends up
        SHORT AND PROTECTED — any other outcome is unwound here, so the caller
        never has to reason about a half-open leg.

        halt_on_margin=False lets the entry lot step-down intercept a margin reject
        (it sets self._entry_margin and retries smaller) instead of killing the day."""
        # stamp the product BEFORE the order goes out, so the stop and every later
        # cover follow this leg even if the config changes under a running engine
        leg.product = leg.product or self.product
        fill = self.executor.sell(leg, mark)
        if not fill.ok:
            self._log("entry_nofill", side=leg.opt_type, strike=leg.strike,
                      order=fill.order_id, status=fill.status,
                      why=(fill.message or "")[:160])
            if fill.margin:
                if halt_on_margin:
                    # Out of funds. We cannot hold the shape the strategy requires, so
                    # do not limp on single-legged hoping the next window fixes it —
                    # that is exactly what happened on 2026-08-25 and it ran unattended
                    # for hours. Close what we still have and stop for the day.
                    self._margin_halt(fill.message)
                else:
                    self._entry_margin = True      # entry step-down will retry smaller
            return False
        leg.mark_filled(fill.order_id, fill.price, fill.time)
        oid, ok, at_broker, limit = self.executor.place_stop(leg, self.sl)
        if not ok:
            self._log("stop_failed", side=leg.opt_type, strike=leg.strike,
                      trigger=self.sl, limit=limit, order=oid)
            self._cover(leg, "stop rejected — leg unwound")
            return False
        leg.mark_protected(oid, self.sl, at_broker, limit, self._hm())
        self._log("leg_open", side=leg.opt_type, strike=leg.strike,
                  entry=leg.entry_price, sl_trigger=self.sl, sl_limit=limit,
                  sl_at_broker=at_broker, otm=leg.otm_level,
                  qty=leg.qty, order=fill.order_id, sl_order=oid, why=leg.reason)
        return True

    def _broker_product(self, tradingsymbol: str) -> str | None:
        """The product an open SHORT is really held in, per the broker.

        Used when recovering a position this process did not open: defaulting to
        the config would send the cover in the wrong product, which does not close
        the short — it opens a long beside it."""
        if not self.executor.kite:
            return None
        try:
            for p in (self.executor.kite.positions() or {}).get("net", []):
                if p.get("tradingsymbol") == tradingsymbol and (p.get("quantity") or 0) < 0:
                    return p.get("product")
        except Exception:
            return None
        return None

    def _margin_halt(self, message: str):
        """Funds ran out. Flatten everything and stop for the day.

        The flatten goes through the same never-give-up path as any other exit: if
        a cover will not fill it lands in `self.stuck` and is retried every tick
        until the broker confirms. Buying back a short RELEASES margin, so a cover
        is not blocked by the shortfall that caused this."""
        if self.margin_halt:                       # already halting
            return
        self.margin_halt = (message or "margin shortfall")[:300]
        self._log("margin_halt", message=self.margin_halt,
                  note="out of funds — flattening and stopping for the day")
        self._kill(f"margin shortfall — {self.margin_halt}")

    def _cover(self, leg: Leg, reason: str, urgency: float = 1.0) -> float | None:
        """Cancel a leg's stop, then buy it back. The cancel MUST come first — a
        stop left resting after the leg is closed would fire later and open a new,
        unwanted long position.

        Returns the fill price, or None if the buy did NOT fill.

        A leg that does not fill is LEFT OPEN in the book. Writing it closed at an
        assumed price — which is what this used to do — is how a failed cover turned
        into an invisible naked short: the book went flat, MTM stopped moving, the
        max-loss check could never fire again, and nothing ever tried a second time.
        The caller registers the failure in `self.stuck` and we retry until filled.

        `urgency` scales the mark the limit ladder is priced off, so repeated
        attempts bid progressively higher. It stays a LIMIT at every level: Zerodha
        rejects MARKET orders on options, so "escalate to market" is not available."""
        # What happened to the resting stop decides whether we may buy AT ALL.
        state = self.executor.cancel_stop(leg)
        if state == self.executor.STOP_FILLED:
            # The exchange stop fired while we were deciding to cover. The leg is
            # ALREADY closed; buying now would buy the same quantity a second time and
            # leave a LONG. That is the 2026-10-12 overnight carry (~Rs15.7k).
            f = self.executor.stop_fill(leg)
            px = (f.price if f and f.price is not None else leg.sl_trigger)
            leg.mark_stopped(px, (f.time if f else None) or self._hm())
            self._log("stop_hit", side=leg.opt_type, strike=leg.strike,
                      trigger=leg.sl_trigger, limit=leg.sl_limit, fill=px,
                      order=leg.sl_order_id,
                      note="stop filled during the cover race — NOT covering again")
            return px
        if state == self.executor.STOP_UNKNOWN:
            # Cannot see whether the stop is gone. Buying could double-cover, so do
            # nothing this tick; the caller leaves the leg OPEN and retries.
            self._log("stop_cancel_unconfirmed", side=leg.opt_type, strike=leg.strike,
                      order=leg.sl_order_id, reason=reason,
                      note="stop state unknown — refusing to cover until it is clear")
            return None
        # the mark is now only the FALLBACK for when the book cannot be read; the
        # real price comes from the depth, so urgency goes to the executor instead
        # of being baked into an inflated mark
        mark = self._mark(leg) or leg.entry_price
        fill = self.executor.buy(leg, mark, kind="exit", urgency=urgency)
        if not fill.ok:
            self._log("cover_failed", side=leg.opt_type, strike=leg.strike,
                      mark=round(mark, 2), reason=reason, order=fill.order_id,
                      note="leg left OPEN — retrying every tick until it fills")
            return None
        leg.mark_closed(fill.price, reason, fill.order_id, fill.time)
        self._log("leg_closed", side=leg.opt_type, strike=leg.strike,
                  exit=fill.price, reason=reason, pnl=leg.pnl(), order=fill.order_id)
        return fill.price

    def _cover_and_retire(self, leg: Leg, reason: str) -> bool:
        """Cover a leg and retire it — but ONLY if the buy actually filled."""
        side = leg.opt_type
        if self._cover(leg, reason) is None:
            self.stuck[side] = reason
            return False
        self.stuck.pop(side, None)
        self._retire(side)
        return True

    def _retry_stuck(self):
        """Keep trying to close legs whose cover did not fill — every tick, all day,
        bidding higher each round, until the broker confirms the fill.

        This is the difference between "I tried once and assumed it worked" and
        "I am not stopping until I see the fill". Throttled to ~2s so a stuck leg
        does not hammer the order API several times a second."""
        import time
        if not self.stuck:
            return
        now = time.monotonic()
        if now - self._last_stuck_try < 2.0:
            return
        self._last_stuck_try = now
        self.stuck_attempts += 1
        # bid up as attempts mount, capped so we never chase a runaway print
        urgency = min(1.0 + 0.25 * self.stuck_attempts, 3.0)
        for side, reason in list(self.stuck.items()):
            leg = self.position.leg(side)
            if leg is None or not leg.is_live:      # already gone (its stop filled)
                self.stuck.pop(side, None)
                continue
            if self._cover(leg, reason, urgency=urgency) is not None:
                self.stuck.pop(side, None)
                self._retire(side)
                self._log("cover_recovered", side=side, attempts=self.stuck_attempts,
                          urgency=round(urgency, 2))
        if not self.stuck:
            self._log("flatten_complete", attempts=self.stuck_attempts)
            self.stuck_attempts = 0
            # only the broker may end the day
            self.done = self._verify_flat_with_broker("stuck legs finally covered")

    # ── the three window actions ─────────────────────────────────────────
    def _run_window(self, key: str):
        pos = self.position
        if pos.is_complete:
            ce_m, pe_m = self._mark(pos.ce), self._mark(pos.pe)
            trig, small = needs_adjustment(ce_m, pe_m, self.ratio)
            if not trig:
                self._log("window_checked", window=key, ce=ce_m, pe=pe_m,
                          action="balanced — no adjustment")
                return
            self._adjust(key, small)
        elif pos.is_single:
            self._reenter_missing(key)
        else:
            self._fresh_entry(f"window {key} — re-open after flat")

    # ── mid-day margin survival: trim both legs to an equal smaller size ──
    def _shrink_leg_to(self, leg: Leg, new_lots: int) -> bool:
        """Reduce an already-open short leg to `new_lots`, keeping it protected the
        whole way: cancel its resting stop, buy back ONLY the excess lots, book that
        bought-back slice to history (so realized P&L stays exact), then re-arm a stop
        for the smaller size. Returns True when the leg is live, protected and trimmed;
        False if it could not be done safely (the caller then halts the day).

        The cancel-before-buy order and the three-way cancel result are the same
        hard-won safety as `_cover`: a stop left resting, or a blind buy into an
        UNKNOWN cancel, is exactly how a trim could become a naked long."""
        target = self.lot_size * new_lots
        excess = leg.qty - target
        if excess <= 0:
            return True
        ex = self.executor
        state = ex.cancel_stop(leg)
        if state == ex.STOP_FILLED:
            # the exchange stop fired while we were cancelling — the WHOLE leg is
            # already covered. Buy nothing; record it and let the caller halt.
            f = ex.stop_fill(leg)
            px = (f.price if f and f.price is not None else leg.sl_trigger)
            leg.mark_stopped(px, (f.time if f else None) or self._hm())
            self.position.retire(leg.opt_type)
            self._log("rebalance_abort", side=leg.opt_type,
                      note="open leg stopped out during trim — not buying again")
            return False
        if state == ex.STOP_UNKNOWN:
            # cannot confirm the stop is gone; buying could double-cover. Leave the
            # leg exactly as it is (still protected) and halt rather than risk it.
            self._log("rebalance_abort", side=leg.opt_type,
                      note="stop state unknown — refusing to trim")
            return False
        # stop confirmed gone — the leg is briefly unprotected while we trim it
        leg.mark_unprotected(self._hm())
        fill = ex.buy(leg, self._mark(leg) or leg.entry_price,
                      kind="rebalance_trim", qty=excess)
        if not fill.ok:
            # could not buy the slice back — re-protect at full size and bail
            oid, ok, at_broker, limit = ex.place_stop(leg, self.sl)
            if ok:
                leg.mark_protected(oid, self.sl, at_broker, limit, self._hm())
            self._log("rebalance_trim_failed", side=leg.opt_type, want=excess,
                      status=fill.status, note="leg left at full size — halting")
            return False
        # book the bought-back slice as a closed leg so realized() stays exact
        trimmed = Leg(leg.opt_type, leg.strike, leg.tradingsymbol, excess,
                      exchange=leg.exchange, otm_level=leg.otm_level,
                      reason="rebalance trim")
        trimmed.product = leg.product
        trimmed.entry_order_id = leg.entry_order_id
        trimmed.entry_price = leg.entry_price
        trimmed.entry_time = leg.entry_time
        trimmed.mark_closed(fill.price, "rebalance trim (margin step-down)",
                            order_id=fill.order_id, time_str=self._hm())
        self.position.history.append(trimmed)
        # shrink the live leg and re-arm its stop at the smaller size
        leg.qty = target
        oid, ok, at_broker, limit = ex.place_stop(leg, self.sl)
        if not ok:
            # trimmed but now unprotected — cover the remainder; never run naked
            self._log("rebalance_stop_failed", side=leg.opt_type,
                      note="stop would not re-place after trim — covering remainder")
            self._cover_and_retire(leg, "rebalance: stop would not re-place")
            return False
        leg.mark_protected(oid, self.sl, at_broker, limit, self._hm())
        self._log("leg_trimmed", side=leg.opt_type, strike=leg.strike,
                  to_lots=new_lots, to_qty=target, bought_back=excess,
                  at=fill.price, realized=trimmed.pnl())
        return True

    def _open_reentry_with_stepdown(self, new_leg: Leg, prem: float,
                                    open_leg: Leg) -> bool:
        """Open a re-entry / adjustment leg while the opposite leg (`open_leg`) is
        already on. On a MARGIN reject, trim BOTH the open leg and this new leg to an
        equal smaller lot count and retry, until it fits — or, at one lot, halt the
        day. This is what lets DN survive a mid-day margin shortfall instead of
        squaring off, and it always leaves the two legs balanced.

        The open leg is brought DOWN first (which itself frees margin), then the new
        leg is sized to match — so the pair can only ever end equal."""
        attempts = _balanced_lot_sequence(self.lots) if self.reduce_lots else [self.lots]
        for lots in attempts:
            if lots != self.lots:
                if not (open_leg and open_leg.is_live
                        and self._shrink_leg_to(open_leg, lots)):
                    break                         # cannot trim safely — halt below
                self.lots, self.qty = lots, self.lot_size * lots
                new_leg.qty = self.qty
                self._log("lots_reduced", lots=lots, qty=self.qty,
                          reason="margin step-down (mid-day re-entry)")
            self._entry_margin = False
            if self._open_leg(new_leg, prem, halt_on_margin=False):
                return True
            if not self._entry_margin:
                return False                      # non-margin fail — already unwound
            # margin reject: fall through to the next (smaller) lot count
        self._margin_halt("re-entry margin shortfall after lot step-down")
        return False

    def _adjust(self, key: str, small_side: str):
        """Replace the smaller leg with one just below the open leg's premium.

        The replacement strike is validated BEFORE anything is closed. If no strike
        qualifies, the window is skipped whole and the existing position is left
        exactly as it is — closing the small leg first and only then discovering
        there is nothing to re-enter would strand the position single-legged for
        no reason."""
        pos = self.position
        open_side = PE if small_side == CE else CE
        open_leg = pos.leg(open_side)
        open_prem = self._mark(open_leg)
        small_leg = pos.leg(small_side)
        if open_prem is None:
            self._log("window_skipped", window=key, reason="no mark for the open leg")
            return

        cand = select_reentry_leg(self.chain, self.atm, self.interval, small_side,
                                  below_premium=open_prem, ratio=self.ratio, sl=self.sl)
        if cand is None:
            self._log("window_skipped", window=key, side=small_side,
                      open_leg=f"{open_leg.strike}{open_side}@{open_prem}",
                      reason="no strike just below the open leg — waiting for next window")
            return

        new_leg = self._build_leg(small_side, cand)
        if new_leg is None:
            self._log("window_skipped", window=key, reason="could not build the new leg")
            return

        self._log("adjust_triggered", window=key, replace=small_side,
                  ce=self._mark(pos.ce), pe=self._mark(pos.pe), ratio=self.ratio,
                  from_strike=small_leg.strike, to_strike=cand["strike"],
                  new_premium=cand["premium"], sl_gated=cand.get("sl_gated"))

        if not self._cover_and_retire(small_leg, f"adjustment {key} — 2x rule"):
            return              # old leg still open — do NOT stack a new one on top
        if self._open_reentry_with_stepdown(new_leg, cand["premium"], open_leg):
            self.position.set_leg(new_leg)
        else:
            self._log("adjust_incomplete", window=key, side=small_side,
                      note="replacement leg would not open — single-legged until next window")
        self._record_equity()
        self.persist()

    def _reenter_missing(self, key: str):
        """Re-open the side that was stopped out, by the same "just below" rule."""
        pos = self.position
        side = pos.missing_side()
        open_leg = pos.leg(PE if side == CE else CE)
        open_prem = self._mark(open_leg)
        if open_prem is None:
            self._log("window_skipped", window=key, reason="no mark for the open leg")
            return
        cand = select_reentry_leg(self.chain, self.atm, self.interval, side,
                                  below_premium=open_prem, ratio=self.ratio, sl=self.sl)
        if cand is None:
            self._log("window_skipped", window=key, side=side,
                      open_leg=f"{open_leg.strike}{open_leg.opt_type}@{open_prem}",
                      reason="no strike just below the open leg — still single-legged")
            return
        leg = self._build_leg(side, cand)
        if leg is None:
            return
        self._log("reentry", window=key, side=side, strike=cand["strike"],
                  premium=cand["premium"], below=open_prem,
                  sl_gated=cand.get("sl_gated"))
        if self._open_reentry_with_stepdown(leg, cand["premium"], open_leg):
            self.position.set_leg(leg)
        self._record_equity()
        self.persist()

    # ── HEDGE umbrella: buy long wings before the first short, square at EOD ──
    _HEDGE_TAG = "dnhedge"      # own tag — wings are NEVER netted into the dnstrangle book

    def _deploy_hedge(self, picks: dict) -> bool:
        """Raise the protective umbrella: BUY a far-OTM CE + PE each trading nearest
        `hedge_premium`, FURTHER OTM than the short strikes, same lots. Returns True
        only when BOTH wings are up (live: filled; paper: simulated) — a half-hedge is
        never 'up', so the strategy will not short without it."""
        if self.hedge and self.hedge.get("up"):
            return True
        wings = _pick_wings(self.chain, picks[CE]["strike"], picks[PE]["strike"], self.hedge_premium)
        if not wings["ce"] or not wings["pe"]:
            self._log("hedge_pick_failed", premium=self.hedge_premium,
                      ce=bool(wings["ce"]), pe=bool(wings["pe"]))
            return False
        ce_strike, ce_ltp = wings["ce"]
        pe_strike, pe_ltp = wings["pe"]
        ce_leg = self._build_leg(CE, {"strike": ce_strike, "why": "hedge wing"})
        pe_leg = self._build_leg(PE, {"strike": pe_strike, "why": "hedge wing"})
        if ce_leg is None or pe_leg is None:
            self._log("hedge_build_failed", ce=bool(ce_leg), pe=bool(pe_leg))
            return False
        ce_leg.product = pe_leg.product = self.product
        live = self.executor.is_live
        h = {"ce_strike": ce_strike, "pe_strike": pe_strike,
             "ce_symbol": ce_leg.tradingsymbol, "pe_symbol": pe_leg.tradingsymbol,
             "ce_entry": round(ce_ltp, 2), "pe_entry": round(pe_ltp, 2),
             "premium": self.hedge_premium, "qty": self.qty, "lots": self.lots,
             "live": live, "up": False, "squared": False, "t": self._hm()}
        if not live:
            h.update(up=True, paper=True, cost=round((ce_ltp + pe_ltp) * self.qty, 2))
            self.hedge = h
            self._log("hedge_deployed", paper=True, ce=f"{ce_strike}@{ce_ltp}",
                      pe=f"{pe_strike}@{pe_ltp}", cost=h["cost"])
            self.persist()
            return True
        ce_fill = self.executor.buy(ce_leg, ce_ltp, kind="hedge_open", tag=self._HEDGE_TAG)
        pe_fill = self.executor.buy(pe_leg, pe_ltp, kind="hedge_open", tag=self._HEDGE_TAG)
        if ce_fill.ok and pe_fill.ok:
            h.update(up=True, ce_fill=ce_fill.price, pe_fill=pe_fill.price,
                     cost=round((ce_fill.price + pe_fill.price) * self.qty, 2))
            self.hedge = h
            self._log("hedge_deployed", ce=f"{ce_strike}@{ce_fill.price}",
                      pe=f"{pe_strike}@{pe_fill.price}", cost=h["cost"])
            self.persist()
            return True
        # a wing did not fill — unwind any single filled wing (never half-hedged, never a
        # stray long) and report failure so NO naked short is placed.
        if ce_fill.ok:
            self.executor.sell(ce_leg, ce_fill.price, tag=self._HEDGE_TAG)
        if pe_fill.ok:
            self.executor.sell(pe_leg, pe_fill.price, tag=self._HEDGE_TAG)
        self._log("hedge_incomplete", ce=ce_fill.ok, pe=pe_fill.ok, premium=self.hedge_premium)
        return False

    def _square_hedge(self, reason: str):
        """Take the umbrella down — SELL both wings — AFTER the shorts are flat. Paper
        simulates at the live chain LTP. Idempotent; no-op when no hedge is up."""
        h = self.hedge
        if not h or not h.get("up") or h.get("squared"):
            return
        qty = h["qty"]
        if not h.get("live"):
            ce_x = self.chain.get((h["ce_strike"], CE)); pe_x = self.chain.get((h["pe_strike"], PE))
            ce_x = float(ce_x) if ce_x is not None else 0.0
            pe_x = float(pe_x) if pe_x is not None else 0.0
            h.update(ce_exit=round(ce_x, 2), pe_exit=round(pe_x, 2), up=False, squared=True,
                     pnl=round(((ce_x - h["ce_entry"]) + (pe_x - h["pe_entry"])) * qty, 2))
            self._log("hedge_squared", paper=True, pnl=h["pnl"], reason=reason[:90])
            self.persist()
            return
        exits = {}
        for side, strike, entry in ((CE, h["ce_strike"], h["ce_entry"]),
                                    (PE, h["pe_strike"], h["pe_entry"])):
            leg = self._build_leg(side, {"strike": strike, "why": "hedge square"})
            if leg is None:
                exits[side] = None
                continue
            leg.product = self.product
            mark = self.chain.get((strike, side)) or entry
            f = self.executor.sell(leg, mark, tag=self._HEDGE_TAG)
            exits[side] = f.price if f.ok else None
        ce_x, pe_x = exits.get(CE), exits.get(PE)
        h.update(ce_exit=ce_x, pe_exit=pe_x, up=False, squared=True,
                 pnl=round((((ce_x or 0) - h["ce_entry"]) + ((pe_x or 0) - h["pe_entry"])) * qty, 2))
        self._log("hedge_squared", pnl=h["pnl"], ce_exit=ce_x, pe_exit=pe_x, reason=reason[:90])
        if ce_x is None or pe_x is None:
            self._log("hedge_square_incomplete", ce=ce_x, pe=pe_x, note="CHECK BROKER")
        self.persist()

    def _place_strangle_once(self, picks: dict) -> str:
        """Place BOTH legs atomically at the current self.qty. Returns 'ok', 'margin'
        (funds shortfall — caller steps lots down), or 'fail' (already unwound+logged)."""
        legs = {}
        for side in (CE, PE):
            leg = self._build_leg(side, picks[side])
            if leg is None:
                self._unwind(legs, "leg could not be built")
                return "fail"
            if not self._open_leg(leg, picks[side]["premium"], halt_on_margin=False):
                # ATOMIC ENTRY: one leg failed -> immediately close whatever opened
                self._unwind(legs, f"{side} leg failed — no incomplete strangles")
                return "margin" if self._entry_margin else "fail"
            legs[side] = leg
        for side, leg in legs.items():
            self.position.set_leg(leg)
        self._log("entry_complete",
                  ce=f"{legs[CE].strike}@{legs[CE].entry_price}",
                  pe=f"{legs[PE].strike}@{legs[PE].entry_price}",
                  combined=round((legs[CE].entry_price or 0) + (legs[PE].entry_price or 0), 2))
        self._record_equity()
        self.persist()
        return "ok"

    def _fresh_entry(self, reason: str):
        """Open a complete strangle at the target premium — both legs or neither.
        Raises the hedge umbrella FIRST (if armed) and steps lots down on a margin reject."""
        if self.fresh_entries >= self.max_fresh:
            self._log("entry_blocked", reason=f"max {self.max_fresh} fresh entries reached")
            return
        if self.atm is None or not self.chain:
            self._log("entry_blocked", reason="no chain/spot yet")
            return

        picks = {}
        for side in (CE, PE):
            c = select_entry_leg(self.chain, self.atm, self.interval, side,
                                 target=self.target, prefer_min=self.prefer_min,
                                 prefer_max=self.prefer_max)
            if c is None:
                self._log("entry_blocked", side=side, reason="no strike found in the chain")
                return
            picks[side] = c

        # HEDGE umbrella FIRST: wings up before any short, else no entry. Runs in PAPER
        # too (simulated from the chain) so the umbrella is rehearsed before arming.
        if self.hedge_premium and not (self.hedge and self.hedge.get("up")):
            if not self._deploy_hedge(picks):
                self._log("entry_blocked", reason="hedge wings not up — no naked short")
                return
            if self.executor.is_live and self.hedge_delay and self.hedge_delay > 0:
                import time as _t
                _t.sleep(min(int(self.hedge_delay), 30))   # wings-first lead (live only)

        self.fresh_entries += 1
        self._log("entry_start", reason=reason, spot=self.spot, atm=self.atm,
                  target=self.target, sl=self.sl, qty=self.qty,
                  ce=f"{picks[CE]['strike']}@{picks[CE]['premium']}",
                  pe=f"{picks[PE]['strike']}@{picks[PE]['premium']}")

        attempts = _balanced_lot_sequence(self.lots) if self.reduce_lots else [self.lots]
        for lots in attempts:
            if lots != self.lots:
                self.lots, self.qty = lots, self.lot_size * lots
                self._log("lots_reduced", lots=lots, qty=self.qty, reason="margin step-down")
            self._entry_margin = False
            st = self._place_strangle_once(picks)
            if st == "ok":
                return
            if st == "margin" and self.reduce_lots and lots > 1:
                continue                          # step down, retry both legs equal
            if st == "margin":                    # exhausted the ladder — now halt the day
                self._margin_halt("entry margin shortfall after lot step-down")
                return
            return                                # non-margin fail — already unwound + logged

    def _unwind(self, legs: dict, reason: str):
        """Close every leg that opened during a failed entry. This is what makes
        the entry atomic."""
        for side, leg in legs.items():
            if leg.is_live:
                self.position.set_leg(leg)
                self._cover_and_retire(leg, f"entry unwound — {reason}")
        self._log("entry_aborted", reason=reason)
        self.persist()

    # ── the broker is the only authority on what we hold ─────────────────
    def _broker_net(self) -> dict | None:
        """Net position per contract as the BROKER reports it, from THIS strategy's
        own tagged fills on this index's exchange.

        `{tradingsymbol: qty}` where **+ is still SHORT** and **- is a LONG we should
        not have** (an over-cover). `{}` means the broker confirms flat. **None means
        the broker could not be read — the caller must NOT conclude anything.**

        Our own record is never good enough here. On 2026-10-12 the book said flat
        while the account actually held a long 390 PE, because one short had been
        closed twice; nothing ever asked the broker, so it carried overnight."""
        if not self.executor.broker_ready:
            return {}
        from live.broker import kite_executor as kx
        try:
            fills = kx.strategy_fills(self.executor.kite, self.executor.tag)
        except Exception as e:
            self._log("broker_read_failed", error=f"{type(e).__name__}: {e}"[:160],
                      note="cannot confirm what we hold — treating as UNKNOWN")
            return None
        ex = self.executor.exchange
        net: dict[str, int] = {}
        for f in fills:
            if (f.get("exchange") or ex) != ex:
                continue
            ts, q = f.get("tradingsymbol"), int(f.get("qty") or 0)
            if not ts or q <= 0:
                continue
            net[ts] = net.get(ts, 0) + (q if f.get("side") == "SELL" else -q)
        return {t: q for t, q in net.items() if q != 0}

    def _verify_flat_with_broker(self, reason: str, rounds: int = 5):
        """Confirm with the BROKER that we really hold nothing, and fix it if we do.

        The hard rule: never believe our own book about being flat. Three outcomes
        are handled, and all three used to be mishandled:
          - still SHORT  -> cover it (the stuck loop keeps at it every tick)
          - gone LONG    -> we over-covered; SELL the excess back out
          - unreadable   -> UNKNOWN: retry, and if it still cannot be confirmed raise
                            a loud alarm instead of quietly calling the day done.
        Kite timing out at square-off is exactly when this matters most, so a read
        failure is retried rather than taken as 'nothing there'."""
        import time as _t
        for attempt in range(1, rounds + 1):
            net = self._broker_net()
            if net == {}:
                self.unconfirmed = None
                self._log("broker_flat_confirmed", reason=reason[:120], attempt=attempt)
                return True
            if net is None:
                _t.sleep(1.0)
                continue
            shorts = {t: q for t, q in net.items() if q > 0}
            longs = {t: -q for t, q in net.items() if q < 0}
            self._log("broker_not_flat", attempt=attempt, shorts=shorts, longs=longs,
                      reason=reason[:90])
            for ts, q in shorts.items():
                leg = self._leg_for_symbol(ts)
                if leg is not None and leg.is_live:
                    self.stuck[leg.opt_type] = reason        # the tick loop keeps covering
                else:
                    self._close_stray(ts, q, "BUY", reason)
            for ts, q in longs.items():
                self._close_stray(ts, q, "SELL", reason)     # undo an over-cover
            _t.sleep(0.5)

        final = self._broker_net()
        self.unconfirmed = {"reason": reason[:120], "net": final, "at": self._hm()}
        self._log("failsafe_unconfirmed", net=final, reason=reason[:120],
                  note="COULD NOT CONFIRM FLAT AT THE BROKER — CHECK THE TERMINAL")
        print(f"  [dn] {self.index} *** COULD NOT CONFIRM FLAT: {final} — CHECK BROKER ***",
              flush=True)
        self.persist()
        return False

    def _leg_for_symbol(self, tradingsymbol: str):
        for side in (CE, PE):
            leg = self.position.leg(side)
            if leg is not None and leg.tradingsymbol == tradingsymbol:
                return leg
        return None

    def _close_stray(self, tradingsymbol: str, qty: int, side: str, reason: str):
        """Close a position the broker shows but our book does not account for —
        either direction. A stray LONG is just as wrong as a stray short: it is real
        money at risk that nothing else watches (the 15:20 watchdog only hunts
        shorts), and on NRML it carries overnight."""
        from live.broker import kite_executor as kx
        product = self._broker_product(tradingsymbol) or self.product
        try:
            price = kx.marketable_price(self.executor.kite, self.executor.exchange,
                                        tradingsymbol, side, qty, fallback=None,
                                        cushion_ticks=6)
            if price is None:
                book = kx.quote_book(self.executor.kite, self.executor.exchange, tradingsymbol)
                ltp = (book or {}).get("ltp")
                if not ltp:
                    self._log("stray_no_price", symbol=tradingsymbol, side=side, qty=qty)
                    return
                price = round(ltp * (2 if side == "BUY" else 0.5), 1)
            oid = kx.place_limit_verified(self.executor.kite, tradingsymbol,
                                          self.executor.exchange, side, qty, price,
                                          product, self.executor.tag)
        except Exception as e:
            self._log("stray_close_failed", symbol=tradingsymbol, side=side, qty=qty,
                      error=f"{type(e).__name__}: {e}"[:140])
            return
        self._log("stray_closed", symbol=tradingsymbol, side=side, qty=qty,
                  price=price, product=product, order=oid, reason=reason[:90],
                  note="position the broker held that our book did not")

    # ── end of day / kill ────────────────────────────────────────────────
    def _flatten(self, reason: str):
        for side in (CE, PE):
            leg = self.position.leg(side)
            if leg is not None and leg.is_live:
                self._cover_and_retire(leg, reason)
        if self.stuck:
            self._log("flatten_failed", reason=reason, stuck=sorted(self.stuck),
                      note="STILL SHORT at the broker — retrying every tick until filled")
        else:
            self._log("flatten", reason=reason, realized=self.position.realized())
        # Our own book saying "flat" means nothing. Ask the broker, fix whatever it
        # really holds (short OR an over-covered long), and never conclude flat from
        # a read that failed.
        self._verify_flat_with_broker(reason)
        # umbrella comes down ONLY now that the shorts are confirmed flat — a short is
        # never left without its wing. (paper + live; no-op when no hedge is up)
        self._square_hedge(reason)
        self._record_equity()
        self.persist()

    # ── expiry-day stop tightening ───────────────────────────────────────
    def _check_sl_step(self, now: dt.datetime):
        """Tighten the leg stop on schedule — but only when it is actually placeable.

        A step becomes DUE at its clock time and ARMS only once EVERY open leg is
        trading at least `sl_arm_gap` below the level currently in force. That
        condition exists because a buy-stop must sit ABOVE the market: tightening
        onto a leg that has already run past the new level is rejected by the
        broker, and forcing it through would just be an instant exit at whatever
        the clock happened to catch.

        Both legs move together or neither does. A due-but-unarmed step is not
        skipped — it stays pending and fires the moment the condition is met, which
        may be seconds or an hour later.
        """
        if not self.sl_steps or self.sl_step_i >= len(self.sl_steps):
            return
        at, new_sl = self.sl_steps[self.sl_step_i]
        if now.time() < W._t(at):
            return
        if new_sl >= self.sl:                    # not a tightening — nothing to do
            self.sl_step_i += 1
            return

        legs = self.position.live_legs()
        # TWO conditions, and both matter:
        #   1. at least `arm_gap` below the stop in force — the user's rule, "let
        #      the premium come 10 below the old SL before tightening"
        #   2. STRICTLY below the new stop — a buy-stop must sit above the market,
        #      so this is what makes the new stop placeable at all
        # For Nifty (40->30, gap 10) the two coincide. For Sensex (80->60, gap 10)
        # they do not: rule 1 alone would arm at a premium of 65 and then try to
        # put a stop at 60 underneath it, which the broker rejects.
        need = self.sl - self.sl_arm_gap
        blockers = []
        for leg in legs:
            m = self._mark(leg)
            if m is None or m > need or m >= new_sl:
                blockers.append(f"{leg.strike}{leg.opt_type}@{m}")
        if blockers:
            # log the deferral ONCE per (step, reason) — this runs every tick
            key = (at, tuple(blockers))
            if self._sl_defer_logged != key:
                self._sl_defer_logged = key
                self._log("sl_step_deferred", due=at, from_sl=self.sl, to_sl=new_sl,
                          need_at_or_below=min(need, new_sl),
                          waiting_on=", ".join(blockers))
            return

        old = self.sl
        moved, failed = [], []
        for leg in legs:
            ok, limit = self.executor.modify_stop(leg, new_sl)
            if ok:
                leg.sl_trigger, leg.sl_limit, leg.sl_checked = new_sl, limit, self._hm()
                moved.append(f"{leg.strike}{leg.opt_type}")
            else:
                # the modify was refused; the OLD stop is still in the book, so the
                # leg stays protected. Demote it so the protection invariant re-places
                # it at the new level rather than silently leaving it wide.
                leg.mark_unprotected(self._hm())
                failed.append(f"{leg.strike}{leg.opt_type}")

        self.sl = new_sl
        self.sl_step_i += 1
        self._sl_defer_logged = None
        self.sl_history.append({"t": self._hm(), "at": at, "from": old, "to": new_sl,
                                "legs_moved": moved, "legs_failed": failed})
        self._log("sl_tightened", due=at, from_sl=old, to_sl=new_sl,
                  legs_moved=", ".join(moved) or "none open",
                  legs_failed=", ".join(failed) or None,
                  note="new legs from here are born with this stop")

    # ── periodic status heartbeat ────────────────────────────────────────
    def _heartbeat(self, now: dt.datetime):
        """Every 15 minutes, append a full status line to the audit log.

        Not driven by events — it fires whether or not anything happened, which is
        the point: an event log tells you what the strategy DID, and this tells you
        what it BELIEVED at fixed intervals. When something goes wrong the gap
        between the two is usually where the bug is.

        Each line carries, per live leg: strike, entry, current premium, distance
        to its stop, and whether the broker has CONFIRMED that stop is resting.
        """
        slot = now.replace(minute=(now.minute // 15) * 15, second=0, microsecond=0)
        key = slot.strftime("%H:%M")
        if key == self._last_heartbeat:
            return
        self._last_heartbeat = key

        legs = []
        for side in (CE, PE):
            leg = self.position.leg(side)
            if leg is None or not leg.is_live:
                legs.append(f"{side}:none")
                continue
            m = self._mark(leg)
            if self.executor.is_live:
                sl = (f"SL_AT_BROKER({leg.sl_trigger}/{leg.sl_limit})"
                      if leg.sl_at_broker else "SL_MISSING!")
            else:
                sl = f"SL_PAPER({leg.sl_trigger})"
            dist = None if (m is None or not leg.sl_trigger) else round(leg.sl_trigger - m, 2)
            legs.append(f"{side}:{leg.strike}@{leg.entry_price}"
                        f" now={m} to_sl={dist} {sl} qty={leg.qty}"
                        f" confirmed={leg.sl_checked or '-'}")

        shape = ("strangle" if self.position.is_complete
                 else "single-leg" if self.position.is_single else "flat")
        pending = (f"{self.sl_steps[self.sl_step_i][0]}->{self.sl_steps[self.sl_step_i][1]}"
                   if self.sl_step_i < len(self.sl_steps) else None)
        if self.shadow:
            return
        audit_log(self.index, "STATUS", mode=self.mode, at=key, shape=shape,
                  sl_now=self.sl, sl_next=pending,
                  spot=self.spot, atm=self.atm, dte=self.dte,
                  legs=" | ".join(legs),
                  realized=self.position.realized(),
                  mtm=self.position.mtm(self.marks()),
                  max_loss=self.max_loss,
                  unprotected=len(self.position.unprotected_legs()),
                  windows_done=len(self.done_windows),
                  entries=f"{self.fresh_entries}/{self.max_fresh}",
                  killed=self.killed or None, done=self.done or None)

    # ── state published to the dashboard ─────────────────────────────────
    def _record_equity(self):
        self.mtm_series.append({"t": self._hm()[:5],
                                "rupees": self.position.mtm(self.marks())})

    def _write_tick(self):
        """Small, frequent snapshot for the terminal's live P&L + chain (~0.4s)."""
        import time
        now = time.monotonic()
        if now - self._last_tick_write < 0.4:
            return
        self._last_tick_write = now
        try:
            m = self.marks()
            secs = W.seconds_to_next_window(
                self._now or dt.datetime.now(),
                first=self.wcfg.get("first", "09:45"), last=self.wcfg.get("last", "15:00"),
                every_minutes=self.wcfg.get("every_minutes", 15))
            (STATE_DIR / f"{self.date}_{self.index}_TICK{self._suffix}.json").write_text(json.dumps({
                "t": self._hm(), "spot": self.spot, "atm": self.atm,
                "mtm": self.position.mtm(m),
                "realized": self.position.realized(),
                "ce": self._mark(self.position.ce), "pe": self._mark(self.position.pe),
                "n_live": self.position.n_live, "single": self.position.is_single,
                "armed": self.executor.is_live, "next_window_secs": secs,
                "chain": {f"{k[0]}{k[1]}": v for k, v in (self.chain or {}).items()},
                "updated": dt.datetime.now().strftime("%H:%M:%S"),
            }))
        except Exception:
            pass

    def snapshot(self) -> dict:
        m = self.marks()
        now = self._now or dt.datetime.now()
        return {
            "index": self.index, "date": self.date, "dte": self.dte,
            "book": "paper" if self.shadow else "live",
            "stuck": sorted(self.stuck), "stuck_attempts": self.stuck_attempts,
            "margin_halt": self.margin_halt, "unconfirmed": self.unconfirmed,
            "expiry": str(self.expiry), "mode": self.mode,
            "armed": self.executor.is_live, "broker_ready": self.executor.broker_ready,
            "trades_allowed": self.trades_allowed, "killed": self.killed,
            "kill_reason": self.kill_reason, "done": self.done,
            "target": self.target, "sl": self.sl, "ratio": self.ratio,
            "sl_open": self.sl_open, "sl_history": self.sl_history,
            "sl_steps": [{"at": a, "sl": v} for a, v in self.sl_steps],
            "sl_step_i": self.sl_step_i, "sl_arm_gap": self.sl_arm_gap,
            "qty": self.qty, "lots": self.lots, "lot_size": self.lot_size,
            "max_loss": self.max_loss,
            "hedge": self.hedge, "hedge_premium": self.hedge_premium,
            "spot": self.spot, "atm": self.atm,
            "position": self.position.to_dict(m),
            "entered": self.entered, "fresh_entries": self.fresh_entries,
            "max_fresh_entries": self.max_fresh,
            "windows_done": sorted(self.done_windows),
            "next_window_secs": W.seconds_to_next_window(
                now, first=self.wcfg.get("first", "09:45"),
                last=self.wcfg.get("last", "15:00"),
                every_minutes=self.wcfg.get("every_minutes", 15)),
            "in_window": W.window_key(
                now, first=self.wcfg.get("first", "09:45"),
                last=self.wcfg.get("last", "15:00"),
                every_minutes=self.wcfg.get("every_minutes", 15),
                window_seconds=self.wcfg.get("window_seconds", 60)),
            "events": self.events, "mtm_series": self.mtm_series,
            "updated": dt.datetime.now().strftime("%H:%M:%S"),
        }

    def persist(self):
        (STATE_DIR / f"{self.date}_{self.index}_DN{self._suffix}.json").write_text(
            json.dumps(self.snapshot(), indent=2))
