r"""
cepe_imbalance/test_stress.py — owner 11-Dec-2026: "test all scenarios ... like a senior quant".
Live Synthetic/Premium book (NIFTY_SYN2_LIVE) against a fake Kotak that can refuse for margin, refuse for other
reasons, leave orders unfilled, part-fill, and answer "time out". After EVERY tick the invariants are checked:

  I1  the book's positions == what Kotak holds (no drift, no unknown longs/shorts)
  I2  calls lots == puts lots (never one-sided), unless the book is flat / halted with a reason
  I3  never a long position
  I4  no order storm: orders per tick bounded

    .venv\Scripts\python.exe -m pytest live_trading_options/cepe_imbalance/test_stress.py -q
"""
import random

import pytest

from live_trading_options.cepe_imbalance import test_live as TL
from live_trading_options.cepe_imbalance.strategy import CePeImbalance
from live_trading_options.cepe_imbalance.test_live import universe  # noqa: F401  (fixture)

NAME = "NIFTY_SYN2_LIVE"
LOT = 65


_Base = TL.FakeKotak


class StressKotak(_Base):
    """+ part fills (symbol -> units filled, rest rests), + 'time out' replies (order taken or not)."""

    def __init__(self, universe):
        super().__init__(universe)
        self.partial = {}            # symbol -> units that fill, the rest rests unfilled
        self.timeout_taken = set()   # symbol: reply "time out" but Kotak DID take (and fill) the order
        self.timeout_lost = set()    # symbol: reply "time out" and Kotak never got it

    def place_order(self, **kw):
        sym = kw["trading_symbol"]
        if sym in self.timeout_lost:
            self.calls.append(("place", kw))
            return {"stat": "Not_Ok", "errMsg": "Read timed out. (read timeout=10)"}
        r = super().place_order(**kw)
        row = self.orders[r["nOrdNo"]]
        if sym in self.partial and row["ordSt"] == "complete":
            q = min(int(row["qty"]), self.partial[sym])
            row.update(ordSt="open" if q < int(row["qty"]) else "complete", fldQty=str(q))
        if sym in self.timeout_taken:
            return {"stat": "Not_Ok", "errMsg": "time out"}
        return r


def rig(universe, lots=2, strikes=3, leg_exit=0.0):
    TL.LV.WAIT_FIRST_S = TL.LV.WAIT_RETRY_S = TL.LV.CONFIRM_S = TL.LV.WAIT_FAST_S = 0.01
    TL.LV.POLL_S = TL.LV.POS_AFTER_FILL_S = TL.LV.EXIT_RETRY_S = 0.0
    TL.LV.LOST_WAIT_S = 0.05
    real, TL.FakeKotak = TL.FakeKotak, StressKotak
    try:
        g = TL.Rig(universe)
    finally:
        TL.FakeKotak = real
    g.r = g.eng.runners[NAME]
    g.r.ctx.in_session = lambda now=None: True
    g.r.params.update(exit_time="", mtm_stop=10 ** 7, lots=lots, strikes=strikes, exit_leg_below=leg_exit,
                      profit_target=0, lock_start=0)
    g.ctx.control.set(NAME, True)
    return g


def sides(g):
    lg = CePeImbalance.legs(g.r.ctx)
    return sum(lg["CE"].values()), sum(lg["PE"].values())


def check(g, where, allow_uneven=False):
    b = g.r.book
    book = {k: round(p.lots * g.m.u.by_key[k].lot) for k, p in b.positions.items() if p.lots}
    kot = g.broker_net()
    assert book == kot, f"{where}: I1 book {book} != Kotak {kot}"
    assert all(v < 0 for v in kot.values()), f"{where}: I3 long at Kotak {kot}"
    ce, pe = sides(g)
    if not allow_uneven and not b.fault and not b.pending_exit:
        tail = [{k: v for k, v in e.items() if k not in ("ts",)} for e in g.r.events[-8:]]
        blk = g.r.state.get('blocked')
        if ce != pe and "balance guard" in str(blk) and "held - BUY" in str(blk):
            return                      # the only legs to buy back are ones Kotak is refusing right now: retried in 2 s
        assert ce == pe, f"{where}: I2 calls {ce} vs puts {pe} {CePeImbalance.legs(g.r.ctx)} BLOCKED {blk} EVENTS {tail[-2:]}"


def tick(g, f, where, cap=40, **kw):
    n0 = sum(1 for t, _ in g.k.calls if t == "place")
    g.move(f)
    n = sum(1 for t, _ in g.k.calls if t == "place") - n0
    assert n <= cap, f"{where}: I4 {n} orders in one tick"
    check(g, where, **kw)


def sym(g, k, kind):
    return g.m.contract("NIFTY", g.e, float(k), kind).symbol


def start(g):
    assert g.eng.start(NAME)["ok"]
    check(g, "start")
    assert sides(g) == (3 * g.r.params["lots"],) * 2


# ── rolls ───────────────────────────────────────────────────────────────────────────────────────────────────
def test_roll_sell_never_fills(universe):
    g = rig(universe)
    start(g)
    g.k.no_fill.add(sym(g, 25750, "CE"))          # call out's new leg: nobody takes our price
    tick(g, 25650, "roll sell unfilled")
    assert g.r.book.fault is None, g.r.book.fault


def test_roll_sell_rejected_not_margin(universe):
    g = rig(universe)
    start(g)
    g.k.reject[sym(g, 25750, "CE")] = "Order price is out of the day's price range"
    tick(g, 25650, "roll sell refused (price band)")


def test_roll_sell_part_filled_then_rest_unfilled(universe):
    g = rig(universe)
    start(g)
    g.k.partial[sym(g, 25750, "CE")] = LOT          # 1 of 2 lots
    tick(g, 25650, "roll sell part fill")


def test_roll_sell_time_out_but_taken(universe):
    g = rig(universe)
    start(g)
    g.k.timeout_taken.add(sym(g, 25750, "CE"))
    tick(g, 25650, "roll sell time out (taken)")
    assert g.r.book.fault is None, g.r.book.fault


def test_roll_sell_time_out_never_arrived(universe):
    g = rig(universe)
    start(g)
    g.k.timeout_lost.add(sym(g, 25750, "CE"))
    tick(g, 25650, "roll sell time out (lost)", allow_uneven=True)
    g.k.timeout_lost.clear()
    for i in range(5):
        tick(g, 25650, f"after lost sell #{i}")


def test_roll_buy_rejected_sells_nothing_and_no_storm(universe):
    g = rig(universe)
    start(g)
    g.k.reject[sym(g, 25600, "CE")] = "RMS: some broker error"
    for i in range(20):
        tick(g, 25650, f"buy refused tick {i}", cap=10)


def test_roll_buy_never_fills(universe):
    g = rig(universe)
    start(g)
    g.k.no_fill.add(sym(g, 25600, "CE"))
    for i in range(10):
        tick(g, 25650, f"buy unfilled tick {i}", cap=12)


def test_roll_margin_tight_for_many_ticks_no_churn(universe):
    g = rig(universe)
    start(g)
    g.k.max_short = 11 * LOT
    path = [25650, 25600, 25700, 25650, 25550, 25600, 25700, 25750, 25650, 25600] * 3
    for i, f in enumerate(path):
        tick(g, f, f"tight margin tick {i} @ {f}")
    ce, pe = sides(g)
    assert ce >= 3, f"book bled away under tight margin: calls {ce} puts {pe}"


# ── lots / shape changes ───────────────────────────────────────────────────────────────────────────────────
def test_lots_raise_part_fits(universe):
    g = rig(universe)
    start(g)
    g.k.max_short = 21 * LOT
    g.eng.set_params(NAME, {"lots": 5})
    tick(g, 25600, "raise 2->5 with room for 3")
    assert sides(g)[0] == 3 * g.r.params["lots"]


def test_lots_raise_one_new_sell_unfilled(universe):
    g = rig(universe)
    start(g)
    g.k.no_fill.add(sym(g, 25500, "PE"))
    g.eng.set_params(NAME, {"lots": 3})
    for i in range(5):
        tick(g, 25600, f"raise with an unfilled leg #{i}")


def test_lots_raise_one_new_sell_refused_other_reason(universe):
    g = rig(universe)
    start(g)
    g.k.reject[sym(g, 25500, "PE")] = "Order price is out of the day's price range"
    g.eng.set_params(NAME, {"lots": 3})
    for i in range(5):
        tick(g, 25600, f"raise with a refused leg #{i}")


def test_strikes_3_to_4_margin_short(universe):
    g = rig(universe)
    start(g)
    g.k.max_short = 13 * LOT
    g.eng.set_params(NAME, {"strikes": 4})
    tick(g, 25600, "strikes 3->4 short of margin")


def test_resize_with_one_side_below_leg_exit_price(universe):
    """10-Dec 15:09:40: a 22-lot reshape dropped the cheap 83800 PE sell ('not sold, below 4') but still sent the
    CE sell - had Kotak taken it, the book would have been 22 lots heavier on calls."""
    g = rig(universe, leg_exit=0.0)
    start(g)
    g.r.params["exit_leg_below"] = 5.0
    over = {(25500, "PE"): 3.0}                     # the farthest put is nearly worthless
    g.eng.set_params(NAME, {"lots": 4})
    tick_over(g, 25600, over, "raise with a put below the leg-exit price", allow_uneven=True)
    lg = CePeImbalance.legs(g.r.ctx)
    ce, pe = sides(g)
    leg_exited = any(e.get("event") == "adjust" and str(e.get("action", "")).startswith("leg exit")
                     for e in g.r.events)
    assert ce == pe or leg_exited, f"resize left calls {ce} vs puts {pe}: {lg}"


def tick_over(g, f, over, where, **kw):
    g.move(f, override=over)
    check(g, where, **kw)


def test_mtm_stop_mid_roll(universe):
    g = rig(universe)
    start(g)
    g.r.params["mtm_stop"] = 1                      # any loss: the watchdog fires during the roll
    g.k.no_fill.add(sym(g, 25750, "CE"))
    g.move(25650)
    for _ in range(20):
        g.move(25650)
        if not g.r.book.pending_exit:
            break
    assert g.broker_net() == {}, g.broker_net()


# ── random fuzz ────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("seed", range(int(__import__("os").environ.get("FUZZ_N", 60))))
def test_fuzz(universe, seed):
    rnd = random.Random(seed)
    g = rig(universe, lots=rnd.choice([1, 2, 3]))
    start(g)
    f = 25600
    for i in range(40):
        g.k.no_fill.clear(); g.k.reject.clear(); g.k.partial.clear()
        g.k.timeout_taken.clear()
        f = max(24600, min(26600, f + rnd.choice([-100, -50, -50, 0, 50, 50, 100])))
        ev = rnd.random()
        strikes = [f + d for d in range(-300, 301, 50)]
        k, kind = rnd.choice(strikes), rnd.choice(["CE", "PE"])
        s = sym(g, k, kind)
        if ev < 0.15:
            g.k.max_short = rnd.randint(4, 20) * LOT
        elif ev < 0.25:
            g.k.max_short = None
        elif ev < 0.35:
            g.k.no_fill.add(s)
        elif ev < 0.42:
            g.k.reject[s] = "Order price is out of the day's price range"
        elif ev < 0.50:
            g.k.partial[s] = LOT
        elif ev < 0.55:
            g.k.timeout_taken.add(s)
        elif ev < 0.62:
            g.eng.set_params(NAME, {"lots": rnd.randint(1, 5)})
        where = f"seed {seed} step {i} f {f} ev {ev:.2f} {s}"
        tick(g, f, where, cap=60)
        if g.r.book.fault:
            pytest.fail(f"{where}: book halted: {g.r.book.fault}")


@pytest.mark.parametrize("seed", range(int(__import__("os").environ.get("FUZZ_M", 200))))
def test_fuzz_margin_partial_timeout_lots(universe, seed):
    """Everything except unfillable / refused-for-other-reasons orders (those halt by design today)."""
    rnd = random.Random(1000 + seed)
    g = rig(universe, lots=rnd.choice([1, 2, 3]), strikes=rnd.choice([2, 3]))
    start(g) if g.r.params["strikes"] == 3 else (g.eng.start(NAME), check(g, "start"))
    f = 25600
    for i in range(50):
        g.k.partial.clear(); g.k.timeout_taken.clear()
        f = max(24600, min(26600, f + rnd.choice([-150, -100, -50, -50, 0, 50, 50, 100, 150])))
        ev = rnd.random()
        s = sym(g, rnd.choice([f + d for d in range(-300, 301, 50)]), rnd.choice(["CE", "PE"]))
        if ev < 0.25:
            g.k.max_short = rnd.randint(2, 24) * LOT
        elif ev < 0.35:
            g.k.max_short = None
        elif ev < 0.50:
            g.k.partial[s] = LOT
        elif ev < 0.58:
            g.k.timeout_taken.add(s)
        elif ev < 0.70:
            g.eng.set_params(NAME, {"lots": rnd.randint(1, 6)})
        elif ev < 0.75:
            g.eng.set_params(NAME, {"strikes": rnd.choice([2, 3, 4])})
        where = f"seed {seed} step {i} f {f} ev {ev:.2f} {s}"
        tick(g, f, where, cap=60)
        if g.r.book.fault:
            pytest.fail(f"{where}: book halted: {g.r.book.fault}")
    assert g.r.state.get("phase") == "in", (g.r.state.get("phase"), g.r.state.get("blocked"))


def test_add_strike_when_new_put_is_below_leg_exit_price(universe):
    """strikes 3 -> 4: the new far PE is below the leg-exit price (not sold, owner rule) - is the new far CE
    still sold alone, leaving calls heavier than puts?"""
    g = rig(universe)
    start(g)
    g.r.params["exit_leg_below"] = 5.0
    over = {(25450, "PE"): 3.0}
    g.move(25600, override=over)
    g.eng.set_params(NAME, {"strikes": 4})
    g.move(25600, override=over)
    check(g, "add strike, cheap new put", allow_uneven=True)
    ce, pe = sides(g)
    assert ce == pe, f"calls {ce} vs puts {pe}: {CePeImbalance.legs(g.r.ctx)}"
