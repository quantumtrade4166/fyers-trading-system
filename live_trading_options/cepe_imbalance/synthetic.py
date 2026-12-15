"""
cepe_imbalance/synthetic.py — SYNTHETIC TO-AND-FRO (owner's rules, agreed 23-Nov-2026).
========================================================================================

Books "NIFTY_SYN" / "SENSEX_SYN" (paper) and "NIFTY_SYN_LIVE" / "SENSEX_SYN_LIVE" (real Kotak P orders).
Same engine, feed, paper fills, live order book and MTM history as the CE/PE imbalance books; only the
rules differ. The CE/PE imbalance of the held book is shown on the screen, it never triggers anything.

SYNTHETIC = K + CE(LTP) - PE(LTP), K = the listed strike nearest the index (re-taken at the strike nearest
  the synthetic once, if that differs). Every tick.
GRID step = 50 NIFTY / 100 SENSEX.  Buffer = 5 points (editable).

ENTRY (entry time editable, or Start): ATM = synthetic rounded to the grid.
  SELL CE at ATM, ATM+1, ATM+2 and PE at ATM, ATM-1, ATM-2, `lots` lots each (CE/PE pairs, nearest first).

OUT = buy back a sold strike that went in the money and sell it one step PAST the last sold strike on that side.
IN  = buy back the farthest sold strike and sell it at ATM (one step inside the nearest sold strike).

  market up                                              market down (mirror)
  CALL OUT  synthetic >= lowest CE + step/2 + buffer     PUT OUT  synthetic <= highest PE - step/2 - buffer
            (NIFTY: 25000 CE out at 25030)                         (NIFTY: 25000 PE out at 24970)
  PUT IN    synthetic >= highest PE + step + buffer      CALL IN  synthetic <= lowest CE - step - buffer
            (NIFTY: 25000 PE in at 25055)                          (NIFTY: 25000 CE in at 24945)

  Owner's worked example: start 25000 -> CE 25000/25050/25100, PE 25000/24950/24900.
    25030 call out (25000 CE -> 25150), 25055 put in (24900 PE -> 25050), 25080 call out, 25105 put in ...
    back down: 25020 put out (25050 PE -> 24900), 24995 call in (25150 CE -> 25000) = the starting book.
  A big jump repeats the steps (one strike each) until no trigger is left; outs go before ins.

EXITS (all editable, 0 / blank = off): exit time (default 15:15 = the engine square-off), MTM stop loss,
  profit target, trailing profit lock, ATM CE+PE level exits — each exits everything, stopped for the day.
"""
import datetime as dt
import time

from live_trading_options.cepe_imbalance import config as C
from live_trading_options.cepe_imbalance.strategy import CePeImbalance

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


class SynToFro(CePeImbalance):
    params = {
        "lots": 1,               # lots per strike (3 CE + 3 PE strikes)
        "buffer": 5.0,           # points past the trigger (owner: midpoint + 5 out, strike + 5 in)
        "step": 0,               # strike grid; 0 = config default (NIFTY 50, SENSEX 100)
        "exit_time": "15:15",    # IST; exit all at / after this (the engine squares off at 15:15 anyway)
        "mtm_stop": 0.0,         # rupees; 0 = off
        "profit_target": 0.0,    # rupees; 0 = off
        "lock_start": 0.0,       # trailing profit lock: once the day's best MTM reaches this ...
        "lock_gap": 0.0,         # ... exit when MTM falls this far below the best (0 = off)
        "keep_pct": 0.0,         # owner 1-Dec: once the best reaches lock_start, exit if MTM < this % of the best (0 = off)
        "profit_floor": 0.0,     # owner 1-Dec: once the best reaches this, exit if MTM drops below it (0 = off)
        "exit_above": 0.0,       # ATM CE + ATM PE >= this -> exit (0 = off)
        "exit_below": 0.0,       # ATM CE + ATM PE <= this -> exit (0 = off)
        "exit_leg_below": 0.5,   # owner 2-Dec: a sold leg < this -> buy back THAT leg only; never sell below it (0 = off)
        "max_actions": 12,       # safety: adjustments in one tick (a 150-pt jump = 6)
        "max_spread_pct": 3.0,   # never SELL into a bid-ask gap wider than this % of mid
        "band": 0.0,             # unused here (kept: shared CE/PE code reads it)
        "entry_gap": 0.0,        # entry waits while |synthetic - index carried to expiry| > this; 0 = 50 points
        # owner 1-Dec: the Premium book shape for Synthetic too (defaults = the original 3 strikes, one step, ATM)
        "strike_gap": 0.0,       # points between sold strikes on a side; 0 = the strike step
        "strikes": 3,            # sold strikes per side, 1..6 (each gets `lots` lots)
        "start_otm": 0,          # first sold strike = this many strikes OTM from the ATM (0 = at the ATM)
    }
    MIN_STRIKES, MAX_STRIKES = 1, 6   # owner 15-Dec: 1 strike a side (plain strangle) allowed
    MAX_ADJ_PER_MIN = 20
    # owner 1-Dec: the entry-gap check is only for the opening (stale option prices); later in the day the
    # options can sit 25-30 pts rich of the index for real (30-Nov 14:45 entry waited 8 minutes for nothing)
    ENTRY_GAP_UNTIL = dt.time(9, 25)
    ENTRY_GAP_DEFAULT = 50.0
    FAST_ORDERS = True           # 26-Nov: live orders re-priced every 0.7 s (not 2-3 s) - see live.WAIT_FAST_S
    CARRY_PCT_YEAR = 6.5         # index -> forward for the entry check (synthetic sits ~ this much above spot)         # loop safety (to-and-fro returns to old legs on purpose: no repeat-book guard)

    # ── synthetic price ─────────────────────────────────────────────────────
    @staticmethod
    def _ltp(ctx, c):
        q = ctx.quote(c.key) if c else None
        return float(q.ltp) if q and q.ltp and q.ltp > 0 else None

    def synthetic(self, ctx):
        """(synthetic, strike used) from ATM CE / PE LTPs, or (None, why)."""
        k = ctx.atm()
        if k is None:
            return None, "no index price"
        for _ in range(2):
            ce, pe = self._ltp(ctx, ctx.contract(k, "CE")), self._ltp(ctx, ctx.contract(k, "PE"))
            if ce is None or pe is None:
                return None, f"no LTP for {k:g} CE / PE"
            syn = k + ce - pe
            strikes = ctx.market.u.underlyings[ctx.name].strikes(ctx.expiry)
            k2 = min(strikes, key=lambda s: (abs(s - syn), s)) if strikes else k
            if k2 == k:
                break
            k = k2
        return round(syn, 2), k

    def current_atm(self, ctx):
        syn, k = self.synthetic(ctx)
        ctx.state["syn"], ctx.state["syn_k"] = syn, (k if syn is not None else None)
        if syn is None:
            self.blocked(ctx, f"waiting for the synthetic ({k})", key="synthetic")
            return None
        s = self.step(ctx)
        atm = round(syn / s) * s
        ctx.state["atm"] = atm
        return atm

    # ── triggers ────────────────────────────────────────────────────────────
    def levels(self, ctx, legs=None):
        """The four trigger prices for the held book (None where a side is empty). Owner 1-Dec: on the book's
        shape - s = one GAP, each side's centre = nearest sold strike -/+ Start OTM x grid (default shape: the
        original rule, centre = the nearest strike, s = the strike step)."""
        legs = legs or self.legs(ctx)
        sh = self.shape(ctx)
        s, off, b = sh["gap"], sh["otm"] * sh["grid"], float(ctx.params.get("buffer") or 0)
        ce, pe = legs["CE"], legs["PE"]
        kc, kp = (min(ce) - off if ce else None), (max(pe) + off if pe else None)
        return {"call_out": kc + s / 2 + b if kc is not None else None,
                "call_in": kc - s - b if kc is not None else None,
                "put_in": kp + s + b if kp is not None else None,
                "put_out": kp - s / 2 - b if kp is not None else None}

    @staticmethod
    def _roll(kind, frm, to, n):
        return [(kind, frm, "BUY", n), (kind, to, "SELL", n)]

    def candidates(self, ctx, atm):
        syn = ctx.state.get("syn")
        if syn is None:
            return
        legs, s = self.legs(ctx), self.shape(ctx)["gap"]        # owner 1-Dec: one move = one gap
        ce, pe = legs["CE"], legs["PE"]
        if not ce and not pe:
            return
        lv = self.levels(ctx, legs)        # owner 2-Dec: a side emptied by the leg exit -> the other side rolls on
        kc, kp = (min(ce) if ce else None), (max(pe) if pe else None)
        if ce and syn >= lv["call_out"]:                       # nearest CE in the money: push it past the last CE
            yield self._roll("CE", kc, max(ce) + s, ce[kc]), \
                f"call out ({kc:g} CE -> {max(ce) + s:g}, synthetic {syn:g} >= {lv['call_out']:g})"
        if pe and syn <= lv["put_out"]:                        # nearest PE in the money: push it below the last PE
            yield self._roll("PE", kp, min(pe) - s, pe[kp]), \
                f"put out ({kp:g} PE -> {min(pe) - s:g}, synthetic {syn:g} <= {lv['put_out']:g})"
        if pe and syn >= lv["put_in"]:                         # puts far out of the money: farthest PE in to ATM
            yield self._roll("PE", min(pe), kp + s, pe[min(pe)]), \
                f"put in ({min(pe):g} PE -> {kp + s:g}, synthetic {syn:g} >= {lv['put_in']:g})"
        if ce and syn <= lv["call_in"]:                        # calls far out of the money: farthest CE in to ATM
            yield self._roll("CE", max(ce), kc - s, ce[max(ce)]), \
                f"call in ({max(ce):g} CE -> {kc - s:g}, synthetic {syn:g} <= {lv['call_in']:g})"

    def loop_ok(self, ctx, ops, reason) -> bool:
        m = int(time.time() // 60)
        cnt = ctx.state.get("adj_minute") or [m, 0]
        if cnt[0] == m and cnt[1] >= self.MAX_ADJ_PER_MIN:
            self.blocked(ctx, f"{reason}: held - {self.MAX_ADJ_PER_MIN} adjustments already this minute (safety cap)",
                         key="per-minute cap")
            return False
        return True

    # ── entry / exits ───────────────────────────────────────────────────────
    def entry_ready(self, ctx, atm):
        """26-Nov-2026 (owner): at 09:15:10 SENSEX's synthetic was 83,932 while the index was 84,030 - option
        LTPs had not traded since the open yet - so the book sold 'ATM' 83900 with the real ATM at 84100 and
        lost ~Rs 10.5k in the first second. Entry now waits until the synthetic agrees with the index (carried
        to expiry) within `entry_gap` (default 40% of a strike). -> (ok, why)"""
        if ctx.now.astimezone(IST).time() >= self.ENTRY_GAP_UNTIL:
            return True, ""
        syn = ctx.state.get("syn")
        ref = ctx.market.ref_price(ctx.name, ctx.expiry)
        if syn is None or not ref:
            return False, "no synthetic / index price yet"
        try:
            days = max(0, (dt.date.fromisoformat(str(ctx.expiry)) - ctx.now.astimezone(IST).date()).days)
        except ValueError:
            days = 0
        fwd = ref * (1 + self.CARRY_PCT_YEAR / 100 * days / 365)
        tol = float(ctx.params.get("entry_gap") or 0) or self.ENTRY_GAP_DEFAULT
        gap = syn - fwd
        if abs(gap) > tol:
            return False, (f"entry: waiting - synthetic {syn:,.1f} vs index {ref:,.1f} (expected {fwd:,.1f}, "
                           f"gap {gap:+.0f} > {tol:.0f}): option prices not settled yet")
        return True, ""

    def _place_entry(self, ctx, atm):
        rq = ctx.quote(ctx.market.ref_key(ctx.name, ctx.expiry))
        if rq and rq.recv_ts and time.time() - rq.recv_ts > 60:
            return self.blocked(ctx, "entry: no live price in the last 60 s (market closed?)")
        ok, why = self.entry_ready(ctx, atm)
        if not ok:
            return self.blocked(ctx, why, key="entry gap")
        unit = max(1, int(ctx.params.get("lots") or 1))
        legs = self.layout(ctx, atm, unit)
        ops = self.paired([(k, st, "SELL", n) for k in ("CE", "PE") for st, n in sorted(legs[k].items())], atm)
        ctx.state["entry_syn"] = ctx.state.get("syn")
        self.run_entry(ctx, ops, atm, f"entry (synthetic {ctx.state.get('syn'):g} -> ATM {atm:g})")

    # ── book shape (owner 27-Nov-2026) ─────────────────────────────────────
    # strike gap G (points, a multiple of the strike step s), N strikes per side, Start OTM n (in strikes).
    # Entry around ATM A: CE at A+n*s, A+n*s+G, ... (N of them); PE mirror. Rolls move one GAP. The price
    # rules compare the call one gap past the nearest call with the put the same distance on the other side
    # of the book's centre (call out CE(Kc+G) >= PE(Kc-2ns)), so they fire at the same synthetic as an
    # ATM book (centre + G/2 out, centre + G in) and Start OTM 0 is exactly the 25-Nov rule.
    # A shape / lots change while in trade reshapes the open book at once: nearest strikes stay (Start OTM
    # change: the centre stays), legs bought back / sold to the new layout, buy-backs first, CE/PE pairs.
    def gap(self, ctx, shape=None):
        if shape:
            return shape["gap"]
        s, g = self.step(ctx), float(ctx.params.get("strike_gap") or 0)
        return max(1, round(g / s)) * s if g > 0 else s

    def want_shape(self, ctx):
        """The shape the settings ask for now (owner 1-Dec: + the strike grid, e.g. NIFTY 100 = round 100s)."""
        n = int(ctx.params.get("strikes") or 3)
        return {"gap": self.gap(ctx), "strikes": min(self.MAX_STRIKES, max(self.MIN_STRIKES, n)),
                "otm": max(0, int(ctx.params.get("start_otm") or 0)), "grid": self.step(ctx)}

    def shape(self, ctx):
        """The shape the OPEN book was built with (a book from before 27-Nov: 3 strikes, one step, at the ATM)."""
        sh = dict(ctx.state.get("shape") or {"gap": float(C.STRIKE_STEP[ctx.name]), "strikes": 3, "otm": 0})
        sh.setdefault("grid", float(C.STRIKE_STEP[ctx.name]))   # a book from before 1-Dec: the index step
        return sh

    def build(self, ctx, centre, unit, shape):
        s = shape.get("grid") or self.step(ctx)
        off, g = shape["otm"] * s, shape["gap"]
        return {"CE": {centre + off + i * g: unit for i in range(shape["strikes"])},
                "PE": {centre - off - i * g: unit for i in range(shape["strikes"])}}

    def layout(self, ctx, atm, unit):
        sh = self.want_shape(ctx)
        ctx.state["shape"] = sh
        return self.build(ctx, atm, unit, sh)

    @classmethod
    def unit(cls, ctx) -> int:
        """Lots per strike of the open book (the most common leg size), else the `lots` setting."""
        legs = cls.legs(ctx)
        sizes = list(legs["CE"].values()) + list(legs["PE"].values())
        if sizes:
            return max(set(sizes), key=sizes.count)
        return max(1, int(ctx.params.get("lots") or 1))

    def params_changed(self, ctx, changes) -> dict:
        """Engine hook after a settings change. In trade, a new strike gap / strikes / Start OTM (or lots)
        reshapes the open book at once (via the engine's resize path)."""
        keys = {"strike_gap", "strikes", "start_otm", "lots", "step"}
        if not keys & set(changes):
            return {}
        ctx.state["reshape_target"] = None
        legs = self.legs(ctx)
        if not legs["CE"] or not legs["PE"] or ctx.state.get("phase") != "in":
            return {}
        target = self.reshape_target(ctx)
        if target == legs:
            ctx.state["resize_to"] = None
            ctx.state["shape"] = self.want_shape(ctx)      # 1-Dec: e.g. Only 100s on a book already on 100s
            return {}
        ctx.state["resize_to"] = max(1, int(ctx.params.get("lots") or 1))
        return {"resize": f"open book -> {self.shape_text(self.want_shape(ctx), ctx.state['resize_to'])}: orders go out now"}

    @staticmethod
    def shape_text(sh, lots):
        return f"{sh['strikes']} strikes x {lots} lots, gap {sh['gap']:g}, start OTM {sh['otm']}"

    def reshape_target(self, ctx):
        legs, old = self.legs(ctx), self.shape(ctx)
        s = old["grid"]
        new, lots = self.want_shape(ctx), max(1, int(ctx.params.get("lots") or 1))
        cc, cp = min(legs["CE"]) - old["otm"] * s, max(legs["PE"]) + old["otm"] * s   # centre of each side
        g2 = new["grid"]
        if g2 != s:                     # owner 1-Dec: strike grid changed in trade -> each centre onto the new grid
            syn = ctx.state.get("syn")
            def snap(x):
                lo = (x // g2) * g2
                hi = lo + g2
                if x - lo != hi - x:
                    return lo if x - lo < hi - x else hi
                ref = syn if syn is not None else x                     # a tie (26,050 -> 26,000 / 26,100):
                return lo if abs(ref - lo) <= abs(ref - hi) else hi     # the one nearer the synthetic
            cc, cp = snap(cc), snap(cp)
        a, b = self.build(ctx, cc, lots, new), self.build(ctx, cp, lots, new)
        return {"CE": a["CE"], "PE": b["PE"]}

    def margin_ok(self, ctx, sells):
        """(ok, why) before NEW sells (entry / more strikes / more lots). Paper: always ok. Live books
        override this with the broker's free margin (owner: margin short -> warn, skip the orders)."""
        fn = getattr(ctx.book, "margin_check", None)
        return fn(sells, ctx) if fn else (True, "")

    def resize(self, ctx, new, atm):
        """A pending lots / shape change on the open book. True = done / dropped, False = retry next tick."""
        legs = self.legs(ctx)
        if not legs["CE"] or not legs["PE"]:
            ctx.state["resize_to"] = ctx.state["reshape_target"] = None
            return True
        tgt = ctx.state.get("reshape_target")
        if tgt:
            target = {k: {float(a): int(b) for a, b in tgt[k].items()} for k in ("CE", "PE")}
        else:
            target = self.reshape_target(ctx)
            ctx.state["reshape_target"] = {k: {str(a): b for a, b in target[k].items()} for k in ("CE", "PE")}
        sh = self.want_shape(ctx)
        if target == legs:
            ctx.state["resize_to"] = ctx.state["reshape_target"] = None
            ctx.state["shape"] = sh
            return True
        ops = self.op_to(legs, target)
        centre = (min(legs["CE"]) + max(legs["PE"])) / 2
        buys = self.paired([o for o in ops if o[2] == "BUY"], centre)
        sells = self.paired([o for o in ops if o[2] == "SELL"], centre)
        lots = int(new)
        if sells:
            ok, why = self.margin_ok(ctx, sells)
            if not ok:
                ctx.state["resize_to"] = ctx.state["reshape_target"] = None
                ctx.log("reshape_skipped", why=why)
                return self.blocked(ctx, f"reshape skipped - margin short: {why}", key="margin") or True
        cost = self.cost_note(ctx, buys + sells) if hasattr(self, "cost_note") else f"{len(buys + sells)} orders"
        why = f"reshape -> {self.shape_text(sh, lots)} ({cost})"
        self._fail = None
        if self.execute(ctx, buys + sells, why):
            ctx.state["resize_to"] = ctx.state["reshape_target"] = None
            ctx.state["shape"] = sh
            return True
        if getattr(self, "_margin_paused", False):
            return False                                   # sells paused a few seconds: same re-size next tick
        if getattr(self, "_margin", False):
            n = self.margin_scale(ctx, why)                # Kotak margin short -> fewer lots on every strike
            ctx.state["reshape_target"] = None
            ctx.state["resize_to"] = n
            if n:                                          # owner 10-Dec: "it should be instant" - same moment,
                return self.resize(ctx, n, atm)            # not next tick (ends: lots fall every time, min 1)
            return False
        if self._fail == "order":
            ctx.state["resize_to"] = ctx.state["reshape_target"] = None
            self.balance_guard(ctx, why=why)               # 11-Dec: a re-size that failed part-way: CE = PE at once
        return False

    def after_failed_step(self, ctx, before, ops, reason, atm):
        """Owner 10-Dec-2026 (SENSEX Premium live 14:57:50): a roll bought back its old call, Kotak refused the new
        call for margin, the code kept the rest -> 0 calls, 24 lots of puts. Now, at once in the same moment:
        margin -> fewer lots on EVERY strike of the book the roll was making (CE = PE), down to 1 lot; whatever is
        still uneven after that (margin at 1 lot, any other failed order) -> the balance guard buys back the extra."""
        if getattr(self, "_margin_paused", False):
            return                                         # the whole step waited: nothing was sent
        if getattr(self, "_margin", False):
            self.margin_rebuild(ctx, self.apply_ops(before, ops), reason, atm)
        self.balance_guard(ctx, why=reason)

    def margin_rebuild(self, ctx, want, reason, atm, depth=0):
        n = self.margin_scale(ctx, reason)
        if not n:
            return False
        target = {k: {s: n for s in want[k]} for k in ("CE", "PE")}
        ops = self.op_to(self.legs(ctx), target)
        if not ops:
            return True
        centre = (min(want["CE"]) + max(want["PE"])) / 2 if want["CE"] and want["PE"] else atm
        buys = self.paired([o for o in ops if o[2] == "BUY"], centre)
        sells = self.paired([o for o in ops if o[2] == "SELL"], centre)
        self._fail = None
        if self.execute(ctx, buys + sells, f"margin re-size -> {n} lots on every strike (after {reason.split(' (')[0]})"):
            return True
        if getattr(self, "_margin", False) and not getattr(self, "_margin_paused", False) and depth < 12:
            return self.margin_rebuild(ctx, want, reason, atm, depth + 1)
        return False

    def balance_guard(self, ctx, why="check"):
        """Owner 10-Dec-2026: the book must never be left one-sided. Calls minus puts (lots) may change only through
        a step that FINISHED (entry pair, roll, re-size, leg exit - recorded in state 'side_diff'). If the book differs
        from that (a step failed part-way, whatever the reason), buy back the extra lots on the heavier side at once,
        farthest strike first. Buys only: they never need margin. -> True if it sent orders."""
        legs = self.legs(ctx)
        d = self.side_diff(legs)
        if not legs["CE"] and not legs["PE"]:
            ctx.state["side_diff"] = None
            return False
        ok = ctx.state.get("side_diff")
        if ok is None:                                       # first look (a book from before this rule): as it is
            ctx.state["side_diff"] = d
            return False
        e = d - ok
        if not e:
            return False
        kind, need, ops = ("CE" if e > 0 else "PE"), abs(e), []
        held = getattr(ctx.book, "held", None)
        order = sorted(legs[kind], reverse=(kind == "CE"))            # farthest from the money first ...
        stuck = [k for k in order if held and held(getattr(ctx.contract(k, kind), "key", None), "BUY") > 0]
        for k in [k for k in order if k not in stuck] + stuck:        # ... a contract whose buy just failed last
            take = min(need, legs[kind][k])
            ops.append((kind, k, "BUY", take))
            need -= take
            if need <= 0:
                break
        ce, pe = sum(legs["CE"].values()), sum(legs["PE"].values())
        ctx.log("balance_guard", ce=ce, pe=pe, expected_diff=ok, why=why,
                buy=[f"{o[3]:g} {o[1]:g} {o[0]}" for o in ops])
        self._fail = None
        self.execute(ctx, ops, f"balance guard: calls {ce:g} vs puts {pe:g} lots - buying back {abs(e):g} {kind}")
        return True

    def margin_scale(self, ctx, why):
        """Owner 10-Dec-2026: "if margin error comes, reduce the lots and deploy, keep the book always balanced with
        equal lots on both sides and keep adjusting normally". -> the new lots for EVERY strike (or None = cannot go
        lower). Kotak carried ~P lots a side when it refused the next sell -> P / strikes, always below the lots it
        was trying; the re-size (buy-backs first) then the next ticks put the full shape on at that size. Another
        refusal goes lower again, down to 1 lot."""
        try_lots = int(ctx.state.get("resize_to") or 0) or max(1, int(ctx.params.get("lots") or 1))
        strikes = max(1, int(self.want_shape(ctx)["strikes"]))
        peak = float(getattr(self, "_margin_peak", 0) or 0)
        n = int(peak // strikes) if peak >= strikes else try_lots // 2
        n = min(try_lots - 1, max(1, n))
        if try_lots <= 1 or n >= try_lots:                                  # already at 1 lot: keep what the book holds
            ctx.log("margin_floor", why=why, lots=try_lots)
            self.blocked(ctx, f"Kotak margin short even at {try_lots} lot - book kept as it is", key="margin floor")
            return None
        ctx.params["lots"] = n
        if hasattr(ctx.book, "margin_hold_until"):        # a SMALLER size goes at once: no pause, no spam risk
            ctx.book.margin_hold_until = 0.0
        ctx.log("lots_reduced", frm=try_lots, to=n, why="Kotak margin short: " + why, carried_per_side=peak)
        self.blocked(ctx, f"Kotak margin short - lots reduced {try_lots} -> {n} on every strike", key="margin lots")
        return n

    def entry(self, ctx, atm):
        if ctx.state.get("phase") == "wait_entry":
            unit = max(1, int(ctx.params.get("lots") or 1))
            sh = self.want_shape(ctx)
            sells = [(k, st, "SELL", n) for k, side in self.build(ctx, atm, unit, sh).items() for st, n in side.items()]
            ok, why = self.margin_ok(ctx, sells)
            if not ok:
                return self.blocked(ctx, f"entry skipped - margin short: {why}", key="margin")
        return self._place_entry(ctx, atm)

    def run_entry(self, ctx, ops, atm, label):
        """Entry legs go out one CE / PE pair at a time. 26-Nov (owner): before every later pair the ATM is read
        again - if the market has moved a strike while the first pairs were filling, the remaining legs are
        placed around the NEW ATM (same distance from it), never at strikes the market has already left.
        Legs that could not be placed are kept in state 'entry_left' and retried on the next tick."""
        step = self.gap(ctx)
        pairs = [list(ops[i:i + 2]) for i in range(0, len(ops), 2)]
        for i in range(len(pairs)):
            if i or ctx.state.get("phase") == "in":
                new = self.current_atm(ctx)
                if new is not None and new != atm:
                    held = self.legs(ctx)
                    taken = {k: set(held[k]) for k in ("CE", "PE")}
                    moved = []
                    for pr in pairs[i:]:
                        q = []
                        for kind, k, side, n in pr:
                            k2 = k + (new - atm)
                            out = step if kind == "CE" else -step
                            while k2 in taken[kind]:          # never double a strike already sold
                                k2 += out
                            taken[kind].add(k2)
                            q.append((kind, k2, side, n))
                        moved.append(q)
                    pairs[i:] = moved
                    ctx.log("entry_recentre", frm=atm, to=new, legs=[f"{o[0]} {o[1]:g}" for pr in moved for o in pr])
                    atm = new
            tag = f"{label} [{i + 1}/{len(pairs)}]" if len(pairs) > 1 else label
            if not self.execute(ctx, pairs[i], tag):
                left = [list(o) for pr in pairs[i:] for o in pr]
                if getattr(self, "_margin", False) and not getattr(self, "_margin_paused", False):
                    # owner 10-Dec: Kotak margin short -> fewer lots on EVERY strike, CE = PE. In trade: the pairs
                    # already sold are re-sized and the missing ones added (the resize path); still flat: the
                    # entry simply goes again next tick at the new size. Never the same size retried.
                    n = self.margin_scale(ctx, tag)
                    if ctx.state.get("phase") == "in":
                        if n:                              # instant: re-size the pairs held + add the rest now
                            ctx.state["resize_to"], ctx.state["reshape_target"] = n, None
                            ctx.state["entry_left"] = None
                            return self.resize(ctx, n, atm)
                        ctx.log("entry_cut", why="Kotak margin short at 1 lot",
                                left=[f"{o[0]} {o[1]:g}" for o in left])
                    elif n:                                # still flat: the whole entry again, smaller, now
                        ctx.state["entry_left"] = None
                        return self._place_entry(ctx, self.current_atm(ctx) or atm)
                    left = None
                ctx.state["entry_left"] = left if ctx.state.get("phase") == "in" else None
                ctx.state["entry_left_atm"] = atm
                if getattr(self, "_fail", None) == "order" and ctx.state.get("phase") == "in":
                    self.balance_guard(ctx, why=tag)       # 11-Dec: a pair half-sold (not margin): CE = PE at once
                return False
            if ctx.state.get("phase") != "in":
                ctx.state["phase"] = "in"
                ctx.state["entry_atm"] = atm
        ctx.state["entry_left"] = None
        return True

    def _exit_time(self, ctx):
        t = str(ctx.params.get("exit_time") or "").strip()
        if not t:
            return None
        try:
            return dt.time.fromisoformat(t)
        except ValueError:
            return None

    def _evaluate(self, ctx):
        ph = ctx.state.get("phase")
        et = self._exit_time(ctx)
        if et and ph in ("wait_entry", "in") and ctx.now.astimezone(IST).time() >= et:
            out = ctx.book.exit_all(f"exit time {et.strftime('%H:%M:%S')}") if ph == "in" else []
            ctx.state["phase"] = "done"
            ctx.state["blocked"] = f"exit time {et.strftime('%H:%M:%S')} reached - done for the day"
            ctx.log("exit_time", time=et.strftime("%H:%M:%S"), mtm=ctx.book.mtm()["total"], exits=len(out))
            ctx.save()
            return
        if ph == "in" and ctx.in_session() and self.risk_exit(ctx):   # 10-Dec: stops come before EVERYTHING
            return
        if ph == "in" and ctx.in_session() and self.balance_guard(ctx):  # 10-Dec: CE = PE before any new move
            ctx.save()
            return
        if ph == "in" and ctx.state.get("entry_left") and ctx.in_session():   # finish an interrupted entry first
            atm = self.current_atm(ctx)
            if atm is not None:
                left = [tuple(o) for o in ctx.state["entry_left"]]
                self.run_entry(ctx, left, ctx.state.get("entry_left_atm") or atm, "entry (rest)")
                ctx.save()
            return
        super()._evaluate(ctx)

    # ── read model for the screen ───────────────────────────────────────────
    def view(self, ctx) -> dict:
        legs = self.legs(ctx)
        return {"syn": ctx.state.get("syn"), "syn_k": ctx.state.get("syn_k"), "atm": ctx.state.get("atm"),
                "entry_atm": ctx.state.get("entry_atm"), "entry_syn": ctx.state.get("entry_syn"),
                "levels": self.levels(ctx, legs),
                "legs": {k: sorted(([s, n] for s, n in v.items()), key=lambda x: x[0]) for k, v in legs.items()},
                "step": self.step(ctx), "buffer": float(ctx.params.get("buffer") or 0),
                "shape": self.shape(ctx), "shape_wanted": self.want_shape(ctx)}


class SynToFroV2(SynToFro):
    """V2 (owner 25-Nov-2026): the SAME to-and-fro book and moves as V1 - only WHEN a move fires differs.
    V1 waits for the synthetic to cross a fixed level (strike +- half / one strike + buffer); V2 reads the
    option prices themselves (LTP, every tick, no buffer). K = 1st (nearest-money) sold CE, J = 1st sold PE.

      CALL OUT  LTP(CE K+1) >= LTP(PE K)      (owner: "2nd call = 1st put")    1st CE -> past the last CE
      PUT OUT   LTP(PE J-1) >= LTP(CE J)      (mirror)                          1st PE -> past the last PE
      CALL IN   LTP(CE K-1) <= LTP(PE K-1)    (owner: "ITM call = the ATM put") farthest CE -> K-1 (new ATM)
      PUT IN    LTP(PE J+1) <= LTP(CE J+1)    (mirror)                          farthest PE -> J+1 (new ATM)

    The put compared with the calls sits at the 1st CALL's strike (and the call at the 1st PUT's strike): the
    owner's examples are a balanced book where both are the ATM strike. Comparing with the literally held 1st
    put instead made V2 push calls out twice in a row right after a call out (that put is then one strike behind).
    So on smooth prices: call out at K + half a strike, put in at J + one strike - V1 with no buffer, read from
    the option prices. Outs before ins. Backtest / replay only until the owner approves it for live."""
    params = {**SynToFro.params, "buffer": 0.0}   # shape (gap / strikes / Start OTM / grid): in SynToFro since 1-Dec

    def _px(self, ctx, kind, k):
        return self._ltp(ctx, ctx.contract(k, kind))

    def triggers(self, ctx, legs=None):
        """[(move, (label, ltp), op, (label, ltp), due)] for the held book - for the screen and the rules."""
        legs = legs or self.legs(ctx)
        ce, pe = legs["CE"], legs["PE"]
        if not ce and not pe:
            return []
        sh = self.shape(ctx)
        s, w = sh["gap"], 2 * sh["otm"] * sh["grid"]            # s = one gap, w = CE->PE distance across the centre
        K, J = (min(ce) if ce else None), (max(pe) if pe else None)   # owner 2-Dec: one side may be empty
        rows = []

        def row(move, ak, aK, op, bk, bK):
            a, b = self._px(ctx, ak, aK), self._px(ctx, bk, bK)
            # owner 1-Dec: strictly past, never on a tie. On expiry afternoons far-OTM strikes sit at the same
            # floor price (0.15 = 0.15): with >= / <= "out" and "in" were both true and the book rolled out and
            # straight back several times a second (17-Nov OTM 5 replay: 325 instant reversals, Rs 26k charges).
            due = a is not None and b is not None and (a > b if op == ">" else a < b)
            rows.append((move, (f"{aK:g} {ak}", a), op, (f"{bK:g} {bk}", b), due))
        if ce:
            row("call out", "CE", K + s, ">", "PE", K - w)
        if pe:
            row("put out", "PE", J - s, ">", "CE", J + w)
        if ce:
            row("call in", "CE", K - s, "<", "PE", K - s - w)
        if pe:
            row("put in", "PE", J + s, "<", "CE", J + s + w)
        return rows

    def levels(self, ctx, legs=None):
        return {"call_out": None, "call_in": None, "put_in": None, "put_out": None}

    def candidates(self, ctx, atm):
        legs, s = self.legs(ctx), self.shape(ctx)["gap"]
        ce, pe = legs["CE"], legs["PE"]
        if not ce and not pe:
            return
        no = (None, (None, None), None, (None, None), False)      # owner 2-Dec: a side emptied -> its rows absent
        trig = {t[0]: t for t in self.triggers(ctx, legs)}
        missing = [f"{t[1][0]} / {t[3][0]}" for t in trig.values() if t[1][1] is None or t[3][1] is None]
        if missing:
            self.blocked(ctx, "V2 waiting for LTP of " + ", ".join(missing), key="v2 ltp")
        kc, kp = (min(ce) if ce else None), (max(pe) if pe else None)
        trig = {m: trig.get(m, no) for m in ("call out", "put out", "call in", "put in")}
        desc = lambda t: f"{t[1][0]} {t[1][1]:g} {t[2]} {t[3][0]} {t[3][1]:g}"
        outs = []
        if trig["call out"][4]:
            outs.append((self._roll("CE", kc, max(ce) + s, ce[kc]),
                         f"call out ({kc:g} CE -> {max(ce) + s:g}, {desc(trig['call out'])})"))
        if trig["put out"][4]:
            outs.append((self._roll("PE", kp, min(pe) - s, pe[kp]),
                         f"put out ({kp:g} PE -> {min(pe) - s:g}, {desc(trig['put out'])})"))
        if outs:
            yield from outs
            return
        if trig["put in"][4]:
            yield (self._roll("PE", min(pe), kp + s, pe[min(pe)]),
                   f"put in ({min(pe):g} PE -> {kp + s:g}, {desc(trig['put in'])})")
        if trig["call in"][4]:
            yield (self._roll("CE", max(ce), kc - s, ce[max(ce)]),
                   f"call in ({max(ce):g} CE -> {kc - s:g}, {desc(trig['call in'])})")

    def view(self, ctx) -> dict:
        v = super().view(ctx)
        v["version"] = 2
        v["shape"], v["shape_wanted"] = self.shape(ctx), self.want_shape(ctx)
        v["triggers"] = [{"move": t[0], "a": t[1][0], "a_ltp": t[1][1], "op": t[2], "b": t[3][0], "b_ltp": t[3][1],
                          "due": t[4]} for t in self.triggers(ctx)]
        return v
