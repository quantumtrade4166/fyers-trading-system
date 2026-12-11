r"""
cepe_imbalance/test_synthetic.py — owner's SYNTHETIC TO-AND-FRO rules (synthetic.py), offline, NIFTY toy chain.

    .venv\Scripts\python.exe -m pytest live_trading_options/cepe_imbalance/test_synthetic.py -q
"""
import datetime as dt
import math

import pytest

from live_trading_options.cepe_imbalance import config as C
from live_trading_options.cepe_imbalance.engine import Engine, Runner
from live_trading_options.cepe_imbalance.feed import Tick
from live_trading_options.cepe_imbalance.market import Market
from live_trading_options.cepe_imbalance.strategy import CePeImbalance
from live_trading_options.cepe_imbalance.test_strategy import universe  # noqa: F401  (fixture)

N = "NIFTY_SYN"


def model(k, kind, f):
    """Put-call parity holds exactly: CE - PE = f - k, so the synthetic = f."""
    intr = max(f - k, 0) if kind == "CE" else max(k - f, 0)
    return round(intr + 60 * math.exp(-((k - f) / 300) ** 2) + 5, 2)


class Rig:
    def __init__(self, universe, f, name=N, spot=None):
        self.m = Market(universe)
        self.eng = Engine(universe, self.m, persist=False)
        self.r = self.eng.runners[name]
        self.r.ctx.in_session = lambda now=None: True
        self.r.params["exit_time"] = ""                   # tests run at any clock time
        self.und = C.und_of(name)
        self.e = self.m.expiry(self.und)
        self.spot_key = universe.underlyings[self.und].spot_key
        self.move(f, spot=spot, run=False)
        self.eng.refresh_subscriptions()

    def move(self, f, spot=None, run=True, override=None):
        override = override or {}
        ticks = [Tick(self.spot_key, spot if spot is not None else f, 0, 0, 0, 0, 0, 0, 0, 0.0)]
        step = C.STRIKE_STEP[self.und]
        lo, hi = int(f - 30 * step), int(f + 30 * step)
        for k in range(lo - lo % step, hi, step):
            for kind in ("CE", "PE"):
                c = self.m.contract(self.und, self.e, k, kind)
                if c:
                    px = override.get((k, kind), model(k, kind, f))
                    ticks.append(Tick(c.key, px, px - 0.05, px + 0.05, 1, 1, 0, 0, 0, 0.0))
        if run:
            self.eng.on_ticks(ticks)
        else:
            self.m.apply(ticks)

    def start(self):
        out = self.eng.start(self.r.name)
        assert out.get("ok", True), out
        return out

    def legs(self):
        lg = CePeImbalance.legs(self.r.ctx)
        return {k: sorted(v) for k, v in lg.items()}

    def lots(self):
        return CePeImbalance.legs(self.r.ctx)

    def actions(self):
        return [e["action"] for e in self.r.events if e["event"] == "adjust" and not e["action"].startswith("entry")]


def test_books_and_strategy(universe):
    m = Market(universe)
    for n in ("NIFTY_SYN", "SENSEX_SYN", "NIFTY_SYN_LIVE", "SENSEX_SYN_LIVE"):
        assert Runner(n, m, persist=False).strategy_name == "syn_tofro", n
        assert C.is_syn(n) and C.und_of(n) in ("NIFTY", "SENSEX") and not C.is_flex(n)
    assert Runner("NIFTY", m, persist=False).strategy_name == "cepe_flex"       # CE/PE books untouched
    assert Runner("NIFTY_LIVE", m, persist=False).strategy_name == "cepe_flex"
    assert C.book_in_role("NIFTY_SYN", "paper") and not C.book_in_role("NIFTY_SYN", "live")
    assert C.book_in_role("NIFTY_SYN_LIVE", "live") and not C.book_in_role("NIFTY_SYN_LIVE", "paper")


def test_synthetic_price(universe):
    g = Rig(universe, 25012, spot=25040)                  # spot off; options say 25012
    syn, k = g.r.strategy.synthetic(g.r.ctx)
    assert abs(syn - 25012) < 0.01 and k == 25000


def test_owner_example_up_and_back(universe):
    """Owner 23-Nov: 25000 -> 25030 call out, 25055 put in, then back down = the starting book."""
    g = Rig(universe, 25000)
    g.start()
    assert g.legs() == {"CE": [25000, 25050, 25100], "PE": [24900, 24950, 25000]}
    g.move(25029)
    assert g.legs()["CE"] == [25000, 25050, 25100]        # 29 < 25 + 5: nothing yet
    g.move(25030)
    assert g.legs() == {"CE": [25050, 25100, 25150], "PE": [24900, 24950, 25000]}, g.actions()
    assert g.actions()[-1].startswith("call out")
    g.move(25054)
    assert g.legs()["PE"] == [24900, 24950, 25000]
    g.move(25055)
    assert g.legs() == {"CE": [25050, 25100, 25150], "PE": [24950, 25000, 25050]}, g.actions()
    assert g.actions()[-1].startswith("put in")
    # reversal (mirror from the current book)
    g.move(25020)
    assert g.legs() == {"CE": [25050, 25100, 25150], "PE": [24900, 24950, 25000]}, g.actions()
    assert g.actions()[-1].startswith("put out")
    g.move(24995)
    assert g.legs() == {"CE": [25000, 25050, 25100], "PE": [24900, 24950, 25000]}, g.actions()
    assert g.actions()[-1].startswith("call in")
    assert len(g.actions()) == 4


def test_keeps_going_up(universe):
    g = Rig(universe, 25000)
    g.start()
    for f, want in ((25080, {"CE": [25100, 25150, 25200], "PE": [24950, 25000, 25050]}),
                    (25105, {"CE": [25100, 25150, 25200], "PE": [25000, 25050, 25100]})):
        g.move(f)
        assert g.legs() == want, (f, g.actions())


def test_down_mirror(universe):
    g = Rig(universe, 25000)
    g.start()
    g.move(24970)
    assert g.legs() == {"CE": [25000, 25050, 25100], "PE": [24850, 24900, 24950]}, g.actions()
    g.move(24945)
    assert g.legs() == {"CE": [24950, 25000, 25050], "PE": [24850, 24900, 24950]}, g.actions()


def test_big_jump_repeats_steps(universe):
    """A 160-pt jump: every trigger crossed is worked off one strike at a time, outs before ins."""
    g = Rig(universe, 25000)
    g.start()
    g.move(25160)
    lg = g.legs()
    # calls: 25000 out (>=25030), 25050 out (>=25080), 25100 out (>=25130); next 25150 needs 25180
    assert lg["CE"] == [25150, 25200, 25250], g.actions()
    # puts: in at 25055 (->25050), 25105 (->25100), 25155 (->25150); next needs 25205
    assert lg["PE"] == [25050, 25100, 25150], g.actions()
    lots = g.lots()
    assert sum(lots["CE"].values()) == sum(lots["PE"].values()) == 3


def test_no_ping_pong_inside_hysteresis(universe):
    g = Rig(universe, 25000)
    g.start()
    for f in (25010, 24990, 25025, 24975, 25000, 25028, 24972):
        g.move(f)
    assert g.actions() == [], g.actions()


def test_lots_and_buffer_editable(universe):
    g = Rig(universe, 25000)
    g.eng.set_params(N, {"lots": 2, "buffer": 10})
    g.start()
    assert all(v == 2 for side in g.lots().values() for v in side.values())
    g.move(25030)
    assert g.actions() == []                              # 25 + 10 = 35 now
    g.move(25035)
    assert g.legs()["CE"] == [25050, 25100, 25150] and g.lots()["CE"][25150] == 2


def test_sensex_uses_100_grid(universe):
    k0 = 78000
    g = Rig(universe, k0, name="SENSEX_SYN")
    g.start()
    assert g.legs() == {"CE": [k0, k0 + 100, k0 + 200], "PE": [k0 - 200, k0 - 100, k0]}
    g.move(k0 + 54)
    assert g.actions() == []
    g.move(k0 + 55)                                       # 50 + 5
    assert g.legs()["CE"] == [k0 + 100, k0 + 200, k0 + 300]
    g.move(k0 + 105)                                      # 100 + 5
    assert g.legs()["PE"] == [k0 - 100, k0, k0 + 100]


def test_exit_time(universe):
    g = Rig(universe, 25000)
    g.start()
    g.r.params["exit_time"] = "00:00"                     # already past
    g.move(25001)
    assert g.r.state["phase"] == "done"
    assert not any(p.lots for p in g.r.book.positions.values())


def test_mtm_stop(universe):
    g = Rig(universe, 25000)
    g.r.params["mtm_stop"] = 500.0
    g.start()
    g.move(25000, override={(25000, "CE"): 200.0})        # one CE spikes: loss > 500 on 65 qty
    assert g.r.state["phase"] == "stopped"


def test_waits_without_synthetic(universe):
    g = Rig(universe, 25000)
    g.m.quotes.pop(g.m.contract("NIFTY", g.e, 25000, "PE").key)
    g.start()
    assert not g.r.book.trades
    assert "synthetic" in (g.r.state.get("blocked") or "")


def test_view(universe):
    g = Rig(universe, 25000)
    g.start()
    v = g.eng.summary()["underlyings"]
    row = next(u for u in v if u["name"] == N)
    assert row["variant"] == "syn"
    assert row["syn"]["levels"] == {"call_out": 25030, "call_in": 24945, "put_in": 25055, "put_out": 24970}
    assert row["imbalance"]["pct"] is not None            # shown for viewing only


# ── LIVE book (fake Kotak, offline) ─────────────────────────────────────────
def test_live_book_rolls_with_real_orders(universe):
    from live_trading_options.cepe_imbalance import test_live as TL
    TL.LV.WAIT_FIRST_S = TL.LV.WAIT_RETRY_S = TL.LV.CONFIRM_S = 0.05
    TL.LV.POLL_S = TL.LV.POS_AFTER_FILL_S = TL.LV.EXIT_RETRY_S = 0.0
    g = TL.Rig(universe)
    name = "NIFTY_SYN_LIVE"
    g.r = g.eng.runners[name]
    g.r.ctx.in_session = lambda now=None: True
    g.r.params["exit_time"] = ""
    assert g.r.live and g.r.strategy_name == "syn_tofro"
    assert g.r.params["lots"] == 1 and g.r.params["mtm_stop"] == 5000      # live defaults
    assert not g.eng.start(name)["ok"]                                      # not armed -> refused
    g.ctx.control.set(name, True)
    assert g.eng.start(name)["ok"]
    assert g.legs() == {"CE": {25600: 1, 25650: 1, 25700: 1}, "PE": {25500: 1, 25550: 1, 25600: 1}}
    n = len(g.k.orders)
    g.move(25650)              # call out (trigger 25630; the test_live rig only re-prices whole 50s)
    assert g.legs()["CE"] == {25650: 1, 25700: 1, 25750: 1}
    placed = [kw for t, kw in g.k.calls if t == "place"][-2:]
    assert [kw["transaction_type"] for kw in placed] == ["B", "S"]          # buy back first, then sell
    assert len(g.k.orders) == n + 2
    assert g.broker_net() == {k: -65 for k, p in g.r.book.positions.items() if p.lots}


# ── V2: option-price triggers (owner 25-Nov-2026) ───────────────────────────
def v2(g):
    from live_trading_options.cepe_imbalance.synthetic import SynToFroV2
    g.r.strategy, g.r.strategy_name = SynToFroV2(), "syn_tofro_v2"
    g.r.params = {**SynToFroV2.params, "exit_time": ""}
    return g


def test_v2_up_and_back(universe):
    """Toy prices: CE(k+50) = PE(k) exactly at k+25, CE(k) = PE(k) at k. So V2 fires at the half-way / ATM
    points (no buffer): call out 25025, put in 25050, back down put out 25025->..., call in at the ATM."""
    g = v2(Rig(universe, 25000))
    g.start()
    assert g.legs() == {"CE": [25000, 25050, 25100], "PE": [24900, 24950, 25000]}
    g.move(25024)
    assert g.actions() == []                                   # 25050 CE still cheaper than 25000 PE
    g.move(25026)
    assert g.legs() == {"CE": [25050, 25100, 25150], "PE": [24900, 24950, 25000]}, g.actions()
    assert g.actions()[-1].startswith("call out")
    g.move(25049)
    assert g.legs()["PE"] == [24900, 24950, 25000]             # 25050 PE still dearer than 25050 CE
    g.move(25051)
    assert g.legs() == {"CE": [25050, 25100, 25150], "PE": [24950, 25000, 25050]}, g.actions()
    assert g.actions()[-1].startswith("put in")
    g.move(25074)
    assert len(g.actions()) == 2                               # next call out only at 25075
    g.move(25024)                                              # PE 25000 >= CE 25050 -> put out
    assert g.legs()["PE"] == [24900, 24950, 25000], g.actions()
    assert g.actions()[-1].startswith("put out")
    g.move(25001)
    assert g.legs()["CE"] == [25050, 25100, 25150]
    g.move(24999)                                              # CE 25000 <= PE 25000 -> call in
    assert g.legs() == {"CE": [25000, 25050, 25100], "PE": [24900, 24950, 25000]}, g.actions()
    assert g.actions()[-1].startswith("call in")
    assert len(g.actions()) == 4


def test_v2_no_roll_on_an_exact_tie(universe):
    """Owner 1-Dec: expiry afternoon, far strikes all at the floor price. Out and in rules on an exact tie
    (0.15 = 0.15) made the book roll out and straight back several times a second. A tie now does nothing."""
    g = v2(Rig(universe, 25000))
    g.start()
    book = g.legs()
    n = len(g.actions())
    floor = {(k, kind): 5.0 for k in range(24000, 26050, 50) for kind in ("CE", "PE")}   # tight quote, so not the spread guard
    for _ in range(5):
        g.move(25000, override=floor)
    assert g.legs() == book and len(g.actions()) == n, g.actions()[n:]


def test_leg_exit_buys_back_only_that_leg(universe):
    """Owner 2-Dec: "keep the lower price to 0.5 and we will exit that leg only" - default 0.5; a sold leg
    under it is bought back alone, the rest keep running; a leg under it is never sold (a roll into one = buy only)."""
    g = v2(Rig(universe, 25000))
    assert g.r.params["exit_leg_below"] == 0.5
    g.start()
    assert g.legs()["CE"] == [25000, 25050, 25100]
    g.move(25000, override={(25100, "CE"): 0.55})
    assert g.legs()["CE"] == [25000, 25050, 25100]                  # 0.55 is not below 0.5
    cheap = {(25100, "CE"): 0.45}
    g.move(25000, override=cheap)
    assert g.legs() == {"CE": [25000, 25050], "PE": [24900, 24950, 25000]}, g.actions()
    assert g.r.state["phase"] == "in"
    assert g.actions()[-1].startswith("leg exit: 25100 CE at 0.45")
    g.move(25026, override=cheap)                                    # call out: 25000 CE -> 25100 CE (0.45: not sold)
    assert g.legs()["CE"] == [25050], g.actions()
    assert "not sold, below 0.5" in g.actions()[-1]
    g.move(25026, override={(25100, "CE"): 0.45, (25050, "CE"): 0.4, (25150, "CE"): 0.3})
    assert g.legs()["CE"] == [] and g.legs()["PE"], g.legs()        # calls gone, puts keep running
    assert g.r.state["phase"] == "in"


def test_leg_exit_one_side_empty_other_side_still_rolls(universe):
    g = v2(Rig(universe, 25000))
    g.start()
    allce = {(k, "CE"): 0.3 for k in range(24000, 26000, 50)}
    g.move(25000, override=allce)
    g.move(25000, override=allce)
    g.move(25000, override=allce)
    assert g.legs()["CE"] == [], g.legs()
    n = len(g.actions())
    g.move(24974)                                                    # falling: put out still fires
    assert any(a.startswith("put out") for a in g.actions()[n:]), g.actions()[n:]


def test_leg_exit_off_and_no_price_never_fires(universe):
    g = v2(Rig(universe, 25000))
    g.start()
    g.move(25000, override={(25100, "CE"): 0.0})                     # no price (e.g. just restarted): nothing
    assert g.legs()["CE"] == [25000, 25050, 25100]
    g.eng.set_params(N, {"exit_leg_below": 0})
    g.move(25000, override={(25100, "CE"): 0.2})                     # 0 = off
    assert g.legs()["CE"] == [25000, 25050, 25100]


def test_v2_down_mirror_and_no_early_call_in(universe):
    """Falling from the start: put out at 24975 (half way), call in only once 24950 is the ATM."""
    g = v2(Rig(universe, 25000))
    g.start()
    g.move(24974)
    assert g.legs() == {"CE": [25000, 25050, 25100], "PE": [24850, 24900, 24950]}, g.actions()
    assert [a.split(" (")[0] for a in g.actions()] == ["put out"]
    g.move(24951)
    assert len(g.actions()) == 1
    g.move(24949)
    assert g.legs() == {"CE": [24950, 25000, 25050], "PE": [24850, 24900, 24950]}, g.actions()
    g.move(24924)                                              # next put out half way below 24950
    assert g.legs()["PE"] == [24800, 24850, 24900], g.actions()


def test_v2_waits_without_ltp(universe):
    g = v2(Rig(universe, 25000))
    g.start()
    g.m.quotes.pop(g.m.contract("NIFTY", g.e, 25050, "CE").key)
    g.r.strategy.evaluate(g.r.ctx)
    assert "V2 waiting for LTP" in (g.r.state.get("blocked") or "")


# ── Premium (V2) books, live (owner 25-Nov-2026) ────────────────────────────
def test_premium_books_use_v2(universe):
    m = Market(universe)
    for n in ("NIFTY_SYN2", "SENSEX_SYN2", "NIFTY_SYN2_LIVE", "SENSEX_SYN2_LIVE"):
        assert Runner(n, m, persist=False).strategy_name == "syn_tofro_v2", n
        assert C.syn_version(n) == 2 and C.und_of(n) in ("NIFTY", "SENSEX") and "Premium" in C.label_of(n)
    assert Runner("NIFTY_SYN", m, persist=False).strategy_name == "syn_tofro"


def _live_rig(universe, name):
    from live_trading_options.cepe_imbalance import test_live as TL
    TL.LV.WAIT_FIRST_S = TL.LV.WAIT_RETRY_S = TL.LV.CONFIRM_S = 0.05
    TL.LV.POLL_S = TL.LV.POS_AFTER_FILL_S = TL.LV.EXIT_RETRY_S = 0.0
    g = TL.Rig(universe)
    g.r = g.eng.runners[name]
    g.r.ctx.in_session = lambda now=None: True
    g.r.params["exit_time"] = ""
    g.ctx.control.set(name, True)
    return g


def test_premium_live_rolls_on_option_prices(universe):
    g = _live_rig(universe, "NIFTY_SYN2_LIVE")
    assert g.eng.start("NIFTY_SYN2_LIVE")["ok"]
    assert g.legs() == {"CE": {25600: 1, 25650: 1, 25700: 1}, "PE": {25500: 1, 25550: 1, 25600: 1}}
    g.move(25650)                         # 25650 CE >= 25600 PE -> call out (fires half way, test rig moves in 50s)
    lg = g.legs()
    assert 25600 not in lg["CE"] and len(lg["CE"]) == 3, lg
    placed = [kw for t, kw in g.k.calls if t == "place"]
    assert [kw["transaction_type"] for kw in placed[6:8]] == ["B", "S"]     # buy back first, then sell
    assert g.broker_net() == {k: -65 for k, p in g.r.book.positions.items() if p.lots}


def test_premium_live_restart_mid_trade_resumes_seamlessly(universe, tmp_path, monkeypatch):
    """Owner 30-Nov: deploy while NIFTY Premium live is IN TRADE - the new engine must pick up the same legs,
    stay running, send NO orders on its own, then keep rolling + resizing as before."""
    from live_trading_options.cepe_imbalance import test_live as TL
    from live_trading_options.cepe_imbalance import config as C
    monkeypatch.setattr(C, "DATA", tmp_path)
    for k in ("WAIT_FIRST_S", "WAIT_RETRY_S", "CONFIRM_S"):
        monkeypatch.setattr(TL.LV, k, 0.05)
    for k in ("POLL_S", "POS_AFTER_FILL_S", "EXIT_RETRY_S"):
        monkeypatch.setattr(TL.LV, k, 0.0)
    name = "NIFTY_SYN2_LIVE"
    g = TL.Rig(universe, persist=True, tmp=tmp_path)
    g.r = g.eng.runners[name]
    g.r.ctx.in_session = lambda now=None: True
    g.ctx.control.set(name, True)
    g.eng.set_params(name, {"exit_time": "23:59:59", "mtm_stop": 20000.0})   # not clock-bound (failed after 15:29 IST)
    assert g.eng.start(name)["ok"]
    g.move(25650)                                                  # one roll before the restart
    legs = g.legs()
    held = {k: p.lots for k, p in g.r.book.positions.items() if p.lots}
    n_orders, state = len(g.r.book.orders), dict(g.r.state)

    # ── the deploy: a brand-new engine on the same files, same Kotak, same arm switch ──
    eng2 = Engine(universe, g.m, persist=True, live=g.ctx)
    r2 = eng2.runners[name]
    r2.ctx.in_session = lambda now=None: True
    assert r2.running and r2.state["phase"] == "in"
    assert {k: p.lots for k, p in r2.book.positions.items() if p.lots} == held
    assert r2.params["mtm_stop"] == 20000.0 and r2.params["exit_time"] == "23:59:59"
    assert r2.state.get("money_base") == state.get("money_base")
    assert len(r2.book.orders) == n_orders and not r2.book.fault and not r2.book.pending_exit
    eng2.refresh_subscriptions()
    places = sum(1 for t, _ in g.k.calls if t == "place")
    g.eng, g.r = eng2, r2
    g.move(25650)                                                  # same prices after restart -> nothing to do
    assert sum(1 for t, _ in g.k.calls if t == "place") == places, "restart sent orders on its own"
    assert g.legs() == legs
    g.move(25700)                                                  # and it keeps rolling normally
    assert sum(1 for t, _ in g.k.calls if t == "place") > places
    assert sum(g.legs()["CE"].values()) == sum(g.legs()["PE"].values()) == 3
    assert g.broker_net() == {k: -65 for k, p in r2.book.positions.items() if p.lots}
    out = eng2.set_params(name, {"lots": 2})                       # 30-Nov bug: resize after restart goes through
    assert out["ok"] and out.get("resize"), out
    r2.strategy.evaluate(r2.ctx)
    assert all(v == 2 for side in g.legs().values() for v in side.values()), (g.legs(), r2.state.get("blocked"))


def test_lots_change_in_trade_resizes_live_book(universe):
    """Owner: lots editable in the live market - 1 -> 2 lots adds on every strike (CE/PE pairs), 2 -> 1 buys back."""
    g = _live_rig(universe, "NIFTY_SYN_LIVE")
    g.eng.start("NIFTY_SYN_LIVE")
    out = g.eng.set_params("NIFTY_SYN_LIVE", {"lots": 2})
    assert out["ok"] and out.get("resize"), out
    g.r.strategy.evaluate(g.r.ctx)
    assert all(v == 2 for side in g.legs().values() for v in side.values()), g.legs()
    assert g.broker_net() == {k: -130 for k, p in g.r.book.positions.items() if p.lots}
    g.eng.set_params("NIFTY_SYN_LIVE", {"lots": 1})
    g.r.strategy.evaluate(g.r.ctx)
    assert all(v == 1 for side in g.legs().values() for v in side.values()), g.legs()
    g.move(25650)                         # rolls after a resize move the whole strike (1 lot)
    assert sum(g.legs()["CE"].values()) == sum(g.legs()["PE"].values()) == 3


def test_lots_raise_rejected_for_margin_keeps_the_book(universe):
    """Owner 9-Dec-2026 (8-Dec 15:12 NIFTY_SYN2_LIVE: 15 lots rejected for margin -> whole book squared off): the
    open book stays exactly as it was, the new lots already sold are bought back, no halt, no exit-all."""
    g = _live_rig(universe, "NIFTY_SYN_LIVE")
    g.eng.start("NIFTY_SYN_LIVE")
    held = g.legs()
    pes = sorted(p.symbol for p in g.r.book.positions.values() if p.lots and p.symbol.endswith("PE"))
    g.k.reject[pes[-1]] = "RMS:Margin Exceeds,Cash Available:5538842.36,Additional margin required:1696156.44"
    g.eng.set_params("NIFTY_SYN_LIVE", {"lots": 2})
    g.r.strategy.evaluate(g.r.ctx)
    assert g.r.book.fault is None and g.r.state["phase"] == "in" and not g.r.book.pending_exit
    assert g.legs() == held, g.legs()
    assert g.broker_net() == {k: -65 for k, p in g.r.book.positions.items() if p.lots}
    assert "margin" in (g.r.state.get("blocked") or "").lower()
    assert any(o["side"] == "BUY" and "undo" in (o.get("reason") or "") for o in g.r.book.orders)


# ── 26-Nov-2026: entry fixes (stale opening prices, slow fills, market moving during the entry) ──────────────

def test_entry_waits_until_synthetic_agrees_with_index(universe, monkeypatch):
    """09:15:10 SENSEX: option LTPs still said 83,932 while the index was 84,030 -> sold the wrong ATM."""
    from live_trading_options.cepe_imbalance.synthetic import SynToFro
    monkeypatch.setattr(SynToFro, "ENTRY_GAP_UNTIL", dt.time(23, 59, 59))   # as if at the opening
    g = Rig(universe, 25000, spot=25120)                 # options stale (25000), index already 25120
    g.start()
    assert g.legs() == {"CE": [], "PE": []}
    assert "entry: waiting" in (g.r.state.get("blocked") or ""), g.r.state.get("blocked")
    g.move(25120)                                        # option prices catch up
    assert g.legs() == {"CE": [25100, 25150, 25200], "PE": [25000, 25050, 25100]}, g.r.events[-3:]


def test_entry_gap_check_only_at_the_opening(universe, monkeypatch):
    """Owner 1-Dec: after the opening the book enters at once even if the options sit away from the index."""
    from live_trading_options.cepe_imbalance.synthetic import SynToFro
    monkeypatch.setattr(SynToFro, "ENTRY_GAP_UNTIL", dt.time(0, 0))         # as if mid-day
    g = Rig(universe, 25000, spot=25120)
    g.start()
    assert g.legs()["CE"] and g.legs()["PE"], g.r.state.get("blocked")


def test_entry_gap_tolerance_is_50_points(universe, monkeypatch):
    """Owner 1-Dec: at the opening a gap up to 50 pts is fine; more than that waits."""
    from live_trading_options.cepe_imbalance.synthetic import SynToFro
    monkeypatch.setattr(SynToFro, "ENTRY_GAP_UNTIL", dt.time(23, 59, 59))
    g = Rig(universe, 25000, spot=25040)                 # 40 pts off -> enters
    g.start()
    assert g.legs()["CE"], g.r.state.get("blocked")
    g2 = Rig(universe, 25000, spot=25070)                # 70 pts off -> waits
    g2.start()
    assert g2.legs() == {"CE": [], "PE": []}


def test_entry_recentres_when_the_market_moves_mid_entry(universe):
    """Remaining entry legs go around the NEW ATM if the market moved a strike while earlier pairs filled."""
    g = Rig(universe, 25000)
    st = g.r.strategy
    real = st.execute
    calls = []

    def execute(ctx, ops, reason):
        ok = real(ctx, ops, reason)
        calls.append(reason)
        if len(calls) == 1:                              # market runs 100 points while pair 1 fills
            g.move(25100, run=False)
        return ok
    st.execute = execute
    g.start()
    assert g.legs() == {"CE": [25000, 25150, 25200], "PE": [24950, 25000, 25050]}, (calls, g.legs())
    ev = [e for e in g.r.events if e["event"] == "entry_recentre"]
    assert ev and ev[0]["frm"] == 25000 and ev[0]["to"] == 25100
    assert g.r.state["phase"] == "in" and not g.r.state.get("entry_left")


def test_interrupted_entry_finishes_on_the_next_tick(universe):
    g = Rig(universe, 25000)
    st = g.r.strategy
    real = st.execute
    n = {"c": 0}

    def execute(ctx, ops, reason):
        n["c"] += 1
        if n["c"] == 2:                                  # pair 2 refused once (quote too wide, say)
            return False
        return real(ctx, ops, reason)
    st.execute = execute
    g.start()
    assert g.r.state["phase"] == "in" and g.r.state.get("entry_left"), g.r.state
    assert sum(len(v) for v in g.legs().values()) == 2
    g.move(25000)
    assert g.legs() == {"CE": [25000, 25050, 25100], "PE": [24900, 24950, 25000]}, g.legs()
    assert not g.r.state.get("entry_left")


def test_synthetic_books_ask_for_fast_orders(universe):
    g = Rig(universe, 25000)
    seen = []
    real = g.r.book.order

    def order(c, side, lots, reason="", **kw):
        seen.append(kw)
        return real(c, side, lots, reason, **kw)
    g.r.book.order = order
    g.start()
    assert seen and all(k.get("fast") for k in seen)


# ── Premium shape: strike gap / strikes per side / Start OTM (owner 27-Nov-2026) ──
def shaped(g, **p):
    g.r.params.update(p)
    return g


def test_v2_gap_and_strikes_entry_and_trigger(universe):
    """Gap 100, 4 strikes: legs one gap apart; call out half a GAP up (CE 25100 vs PE 25000), roll by one gap."""
    g = shaped(v2(Rig(universe, 25000)), strike_gap=100.0, strikes=4)
    g.start()
    assert g.legs() == {"CE": [25000, 25100, 25200, 25300], "PE": [24700, 24800, 24900, 25000]}
    g.move(25049)
    assert g.actions() == []
    g.move(25051)
    assert g.legs()["CE"] == [25100, 25200, 25300, 25400], g.actions()
    assert g.actions()[-1].startswith("call out")


def test_v2_start_otm_fires_like_an_atm_book(universe):
    """Start OTM 2 (NIFTY: 100 points out): calls 25100/25150/25200, puts 24900/24850/24800. Call out at the
    centre + half a gap (25025), put in at the centre + one gap (25050) - the same moments as an ATM book."""
    g = shaped(v2(Rig(universe, 25000)), start_otm=2)
    g.start()
    assert g.legs() == {"CE": [25100, 25150, 25200], "PE": [24800, 24850, 24900]}
    g.move(25024)
    assert g.actions() == []
    g.move(25026)
    assert g.legs()["CE"] == [25150, 25200, 25250], g.actions()
    g.move(25049)
    assert len(g.actions()) == 1
    g.move(25051)
    assert g.legs() == {"CE": [25150, 25200, 25250], "PE": [24850, 24900, 24950]}, g.actions()
    assert g.actions()[-1].startswith("put in")
    g.move(25026)                                     # back down: put out at the new centre - half a gap
    assert g.legs()["PE"] == [24850, 24900, 24950]
    g.move(25024)
    assert g.legs()["PE"] == [24800, 24850, 24900], g.actions()


def test_v2_reshape_in_trade(universe):
    g = v2(Rig(universe, 25000))
    g.start()
    out = g.eng.set_params(g.r.name, {"strikes": 5})
    assert "resize" in out, out
    g.move(25000)
    assert g.legs() == {"CE": [25000, 25050, 25100, 25150, 25200], "PE": [24800, 24850, 24900, 24950, 25000]}
    g.eng.set_params(g.r.name, {"strikes": 2})                   # fewer: the farthest OTM legs bought back
    g.move(25000)
    assert g.legs() == {"CE": [25000, 25050], "PE": [24950, 25000]}
    g.eng.set_params(g.r.name, {"strike_gap": 100.0})            # wider gap: nearest stays, the rest re-spaced
    g.move(25000)
    assert g.legs() == {"CE": [25000, 25100], "PE": [24900, 25000]}
    g.eng.set_params(g.r.name, {"start_otm": 1})                 # start OTM: the centre stays
    g.move(25000)
    assert g.legs() == {"CE": [25050, 25150], "PE": [24850, 24950]}
    g.eng.set_params(g.r.name, {"lots": 2})
    g.move(25000)
    assert set(g.lots()["CE"].values()) == {2} and set(g.lots()["PE"].values()) == {2}
    assert g.r.state["shape"] == {"gap": 100, "strikes": 2, "otm": 1, "grid": 50}
    assert sum(1 for e in g.r.events if e["event"] == "adjust" and e["action"].startswith("reshape")) == 5
    g.move(25101)                                    # new shape's rules: centre 25000, gap 100 -> out + in
    assert [a.split(" (")[0] for a in g.actions()[-2:]] == ["call out", "put in"], g.actions()
    assert g.legs() == {"CE": [25150, 25250], "PE": [24950, 25050]}


# ── Strike grid (owner 1-Dec-2026): NIFTY "Only 100s" = every sold strike a round 100 ──
def all_100s(legs):
    return all(k % 100 == 0 for side in legs.values() for k in side)


def test_grid_100_entry_centres_on_a_round_100(universe):
    g = shaped(v2(Rig(universe, 25040)), step=100)
    g.start()
    assert g.legs() == {"CE": [25000, 25100, 25200], "PE": [24800, 24900, 25000]}, g.legs()
    g2 = shaped(v2(Rig(universe, 25060)), step=100, strike_gap=50.0)   # gap 50 is not on the grid -> 100
    g2.start()
    assert g2.legs() == {"CE": [25100, 25200, 25300], "PE": [24900, 25000, 25100]}, g2.legs()


def test_grid_100_rolls_stay_on_round_100s(universe):
    g = shaped(v2(Rig(universe, 25000)), step=100)
    g.start()
    for f in (25049, 25051, 25120, 25160, 25080, 24990, 24930, 24870, 25010):
        g.move(f)
        assert all_100s(g.legs()), (f, g.legs(), g.actions())
    assert len(g.actions()) >= 3, g.actions()
    assert g.actions()[0].startswith("call out")


def test_grid_change_in_trade_moves_the_open_book_onto_round_100s(universe):
    g = v2(Rig(universe, 25050))
    g.start()
    assert g.legs() == {"CE": [25050, 25100, 25150], "PE": [24950, 25000, 25050]}
    g.move(25060)
    out = g.eng.set_params(g.r.name, {"step": 100})            # in the market: re-laid at once
    assert "resize" in out, out
    g.move(25060)                                              # 25,050 centre -> 25,100 (nearer the synthetic)
    assert g.legs() == {"CE": [25100, 25200, 25300], "PE": [24900, 25000, 25100]}, g.legs()
    assert g.r.state["shape"]["grid"] == 100 and g.r.state["shape"]["gap"] == 100
    g.eng.set_params(g.r.name, {"lots": 2})                    # lots on the new grid stay on 100s
    g.move(25060)
    assert all_100s(g.legs()) and set(g.lots()["CE"].values()) == {2}
    g.eng.set_params(g.r.name, {"step": 50, "strike_gap": 50.0})   # back to 50s: centre kept, gap 50
    g.move(25060)
    assert g.legs() == {"CE": [25100, 25150, 25200], "PE": [25000, 25050, 25100]}, g.legs()


def test_grid_tie_goes_to_the_side_nearer_the_synthetic(universe):
    g = v2(Rig(universe, 25050))
    g.start()
    g.move(25040)
    g.eng.set_params(g.r.name, {"step": 100})
    g.move(25040)
    assert g.legs() == {"CE": [25000, 25100, 25200], "PE": [24800, 24900, 25000]}, g.legs()


def test_grid_change_on_a_book_already_on_100s_sends_nothing_but_records_the_grid(universe):
    g = shaped(v2(Rig(universe, 25000)), strike_gap=100.0)
    g.start()
    legs, n = g.legs(), len(g.actions())
    g.eng.set_params(g.r.name, {"step": 100})
    g.move(25000)
    assert g.legs() == legs and len(g.actions()) == n
    assert g.r.state["shape"]["grid"] == 100


def test_grid_not_a_multiple_of_the_index_step_is_ignored(universe):
    g = shaped(v2(Rig(universe, 25050)), step=75)
    g.start()
    assert g.legs() == {"CE": [25050, 25100, 25150], "PE": [24950, 25000, 25050]}


def test_v2_reshape_skipped_when_margin_short(universe):
    g = v2(Rig(universe, 25000))
    g.start()
    g.r.book.margin_check = lambda sells, ctx: (False, "needs Rs 2.1L more")
    g.eng.set_params(g.r.name, {"strikes": 5})
    g.move(25000)
    assert g.legs() == {"CE": [25000, 25050, 25100], "PE": [24900, 24950, 25000]}
    assert any(e["event"] == "reshape_skipped" for e in g.r.events)
    assert "margin short" in (g.r.state.get("blocked") or "")
    assert not g.r.state.get("resize_to")


def test_v2_entry_skipped_when_margin_short(universe):
    g = v2(Rig(universe, 25000))
    g.r.book.margin_check = lambda sells, ctx: (False, "needs Rs 3L more")
    g.start()
    assert g.legs() == {"CE": [], "PE": []}
    assert "margin short" in (g.r.state.get("blocked") or "")


# ── Synthetic (V1) gets the Premium shape: grid / gap / strikes / Start OTM (owner 1-Dec-2026) ──
def test_v1_grid_100_entry_and_level_rules(universe):
    """Only 100s: centre 25,000 (synthetic 25,040), gap 100. Call out at centre + half a gap + buffer (25,055)."""
    g = shaped(Rig(universe, 25040), step=100)
    g.start()
    assert g.legs() == {"CE": [25000, 25100, 25200], "PE": [24800, 24900, 25000]}, g.legs()
    g.move(25054)
    assert g.actions() == []
    g.move(25055)
    assert g.legs()["CE"] == [25100, 25200, 25300], g.actions()
    assert g.actions()[-1].startswith("call out")
    g.move(25104)
    assert len(g.actions()) == 1
    g.move(25105)                                     # put in at centre + one gap + buffer
    assert g.legs()["PE"] == [24900, 25000, 25100], g.actions()
    assert all_100s(g.legs())


def test_v1_gap_and_strikes(universe):
    g = shaped(Rig(universe, 25000), strike_gap=100.0, strikes=4)
    g.start()
    assert g.legs() == {"CE": [25000, 25100, 25200, 25300], "PE": [24700, 24800, 24900, 25000]}
    g.move(25054)
    assert g.actions() == []
    g.move(25055)
    assert g.legs()["CE"] == [25100, 25200, 25300, 25400], g.actions()


def test_v1_start_otm_fires_like_an_atm_book(universe):
    g = shaped(Rig(universe, 25000), start_otm=1)
    g.start()
    assert g.legs() == {"CE": [25050, 25100, 25150], "PE": [24850, 24900, 24950]}
    g.move(25029)
    assert g.actions() == []
    g.move(25030)                                     # centre 25,000 + 25 + 5
    assert g.legs()["CE"] == [25100, 25150, 25200], g.actions()


def test_v1_grid_change_in_trade_moves_the_book_onto_100s(universe):
    g = Rig(universe, 25050)
    g.start()
    assert g.legs() == {"CE": [25050, 25100, 25150], "PE": [24950, 25000, 25050]}
    g.move(25060)
    out = g.eng.set_params(g.r.name, {"step": 100})
    assert "resize" in out, out
    g.move(25060)
    assert g.legs() == {"CE": [25100, 25200, 25300], "PE": [24900, 25000, 25100]}, g.legs()
    assert g.r.state["shape"]["grid"] == 100
    g.eng.set_params(g.r.name, {"lots": 2})
    g.move(25060)
    assert all_100s(g.legs()) and set(g.lots()["CE"].values()) == {2}


# ── SENSEX strike grid (owner 2-Dec-2026): "100s + 200s" or "Only 200s" ──
def test_sensex_grid_200_entry_and_rolls_stay_on_round_200s(universe):
    k0 = 78000
    g = shaped(v2(Rig(universe, k0 + 80, name="SENSEX_SYN")), step=200)
    g.start()
    assert g.legs() == {"CE": [k0, k0 + 200, k0 + 400], "PE": [k0 - 400, k0 - 200, k0]}, g.legs()
    assert g.r.state["shape"]["grid"] == 200 and g.r.state["shape"]["gap"] == 200
    for f in (k0 + 99, k0 + 101, k0 + 250, k0 + 330, k0 + 150, k0 - 20, k0 - 150, k0 + 10):
        g.move(f)
        assert all(k % 200 == 0 for side in g.legs().values() for k in side), (f, g.legs(), g.actions())
    assert g.actions() and g.actions()[0].startswith("call out")


def test_sensex_grid_change_in_trade_moves_the_book_onto_200s(universe):
    g = v2(Rig(universe, 78100, name="SENSEX_SYN"))
    g.start()
    assert g.legs()["CE"][0] == 78100
    g.eng.set_params(g.r.name, {"step": 200})
    g.move(78100)
    assert all(k % 200 == 0 for side in g.legs().values() for k in side), g.legs()
    assert g.r.state["shape"]["grid"] == 200


# ── 10-Dec-2026: SENSEX_SYN2_LIVE lost Rs 60k on a Rs 25k MTM stop ──────────────────────────────────────────
# Entry pair 3/3 was refused for margin -> 'entry (rest)' was retried every tick, and while it waited the Synthetic
# strategy returned BEFORE its MTM stop and its rolls. SENSEX ran 600 pts in 2 minutes with nothing watching.

def test_margin_short_entry_trades_the_pairs_it_got_and_keeps_the_mtm_stop(universe):
    g = _live_rig(universe, "NIFTY_SYN2_LIVE")
    bad = g.m.contract("NIFTY", g.e, 25500.0, "PE")        # the PE of entry pair 3/3
    g.k.reject[bad.symbol] = "RMS:Margin Exceeds,Cash Available:5574022.49,Additional margin required:199929.35"
    assert g.eng.start("NIFTY_SYN2_LIVE")["ok"]
    assert g.legs() == {"CE": {25600: 1, 25650: 1}, "PE": {25550: 1, 25600: 1}}, g.legs()   # 3rd CE bought back
    assert g.r.state["phase"] == "in" and not g.r.state.get("entry_left")                     # never retried
    assert g.r.book.fault is None
    assert any(e.get("event") == "entry_cut" for e in g.r.events), g.r.events[-5:]
    assert g.broker_net() == {k: -65 for k, p in g.r.book.positions.items() if p.lots}
    places = sum(1 for t, _ in g.k.calls if t == "place")
    for _ in range(20):                                      # ticks inside the margin pause: no event flood
        g.move(25600)
    assert sum(1 for e in g.r.events if e.get("event") in ("order_failed", "margin_reject")) <= 2
    assert sum(1 for t, _ in g.k.calls if t == "place") == places
    g.move(26600)                                            # a 1000-pt run: far past the Rs 5,000 live stop
    assert g.r.state["phase"] == "stopped", (g.r.state.get("phase"), g.r.book.mtm())
    assert g.open_lots() == 0 and g.broker_net() == {}


def test_engine_backstop_enforces_mtm_stop_even_if_the_strategy_never_checks(universe, monkeypatch):
    import datetime as _dt
    g = _live_rig(universe, "NIFTY_SYN2_LIVE")
    assert g.eng.start("NIFTY_SYN2_LIVE")["ok"] and g.open_lots() == 6
    monkeypatch.setattr(g.r.strategy, "_evaluate", lambda ctx: None)     # a strategy bug: no stop, no rolls
    g.r.params["mtm_stop"] = 10 ** 9                                     # breach the stop only after the move
    g.move(26600)
    assert g.open_lots() == 6                                             # the strategy did nothing
    g.r.params["mtm_stop"] = 5000
    now = _dt.datetime.now(LV_IST()).replace(hour=10, minute=0)
    g.eng.live_timer("NIFTY_SYN2_LIVE", g.r, now)                         # the 0.5 s timer check catches it too
    assert g.open_lots() == 0 and g.broker_net() == {}
    assert g.r.state["phase"] == "stopped"
    assert any(e.get("by") == "risk watchdog" for e in g.r.events)


def LV_IST():
    from live_trading_options.cepe_imbalance.book import IST
    return IST


# ── 10-Dec-2026 owner: "MTM max loss should always fire, whatever the situation, whatever the bug" ──────────
def _breach_rig(universe):
    g = _live_rig(universe, "NIFTY_SYN2_LIVE")
    assert g.eng.start("NIFTY_SYN2_LIVE")["ok"] and g.open_lots() == 6
    return g


def _assert_fired(g):
    assert g.open_lots() == 0 and g.broker_net() == {}, (g.legs(), g.r.book.mtm())
    assert g.r.book.kill and g.r.state["phase"] in ("stopped", "halted")
    assert any(e.get("by") == "risk watchdog" for e in g.r.events)


def test_watchdog_fires_when_the_strategy_never_checks(universe, monkeypatch):
    g = _breach_rig(universe)
    monkeypatch.setattr(g.r.strategy, "_evaluate", lambda ctx: None)
    g.move(26600)
    _assert_fired(g)


def test_watchdog_fires_when_the_strategy_crashes_every_tick(universe, monkeypatch):
    g = _breach_rig(universe)
    def boom(ctx):
        raise RuntimeError("strategy bug")
    monkeypatch.setattr(g.r.strategy, "_evaluate", boom)
    g.move(26600)
    _assert_fired(g)


def test_watchdog_fires_on_a_stopped_halted_or_faulted_book_still_holding(universe):
    for how in ("stopped", "halted", "fault"):
        g = _breach_rig(universe)
        if how == "fault":
            g.r.book.fault = "some earlier fault"
        g.r.running = how == "fault"
        g.r.state["phase"] = "halted" if how == "halted" else "in"
        g.move(26600)
        _assert_fired(g)


def test_watchdog_blocks_every_new_sell_until_start(universe):
    g = _breach_rig(universe)
    g.move(26600)
    _assert_fired(g)
    c = g.m.contract("NIFTY", g.e, 27000.0, "CE")
    t = g.r.book.order(c, "SELL", 1, "manual")
    assert not t["ok"] and "MTM stop" in t["error"]
    g.r.params["mtm_stop"] = 10 ** 9                  # owner raises the stop and presses Start: latch cleared
    g.r.running = False
    assert g.eng.start("NIFTY_SYN2_LIVE")["ok"] and g.r.book.kill is None


def test_sell_in_flight_is_abandoned_when_the_stop_hits(universe):
    g = _breach_rig(universe)
    g.r.book.kill = "MTM stop loss: test"
    c = g.m.contract("NIFTY", g.e, 25400.0, "PE")
    out = g.r.book._execute(c, "SELL", 65, "test")
    assert out[0] == 0 and out[2].startswith("abandoned")
    assert not [kw for t, kw in g.k.calls if t == "place" and kw["trading_symbol"] == c.symbol]


def test_watchdog_never_reads_a_missing_price_as_zero(universe, monkeypatch):
    g = _breach_rig(universe)
    g.move(26000)                                      # loss is real but below the stop? (prices recorded)
    m1, _ = g.eng.risk_mtm(g.r.book)
    monkeypatch.setattr(g.m, "mark", lambda key: None) # feed drops every price
    m2, _ = g.eng.risk_mtm(g.r.book)
    assert m2 == m1                                    # last good prices kept, the loss does not vanish


def test_watchdog_thread_exits_while_the_order_lock_is_stuck(universe, monkeypatch):
    import threading as _th, time as _t
    g = _breach_rig(universe)
    monkeypatch.setattr(g.r.strategy, "_evaluate", lambda ctx: None)
    g.eng.live_async = True
    g.eng.start_risk_watchdog()
    try:
        held = _th.Event()
        def stuck():                                   # an order sequence stuck for 1.5 s holding the book
            with g.r.book._olock:
                held.set()
                _t.sleep(1.5)
        _th.Thread(target=stuck, daemon=True).start()
        held.wait(2)
        g.move(26600)                                  # breach while stuck: latched at once
        assert g.r.book.kill
        for _ in range(60):
            if g.open_lots() == 0:
                break
            _t.sleep(0.1)
        assert g.open_lots() == 0 and g.broker_net() == {}
    finally:
        g.eng._stop.set()


# ── 10-Dec-2026 owner: margin short -> fewer lots on EVERY strike, CE = PE, keep adjusting ─────────────────────
def _balanced(g, lots):
    lg = g.legs()
    assert len(lg["CE"]) == len(lg["PE"]) == 3, lg
    assert all(v == lots for side in lg.values() for v in side.values()), lg
    assert g.broker_net() == {k: -65 * lots for k, p in g.r.book.positions.items() if p.lots}


def test_entry_short_of_margin_reduces_lots_and_completes_balanced(universe, monkeypatch):
    g = _live_rig(universe, "NIFTY_SYN2_LIVE")
    g.r.params["lots"] = 3                                  # 3 strikes x 3 lots = 9 a side; Kotak carries 13 lots
    g.r.params["mtm_stop"] = 10 ** 6                       # (the 5,000 test stop would fire on the roll at 2 lots)
    g.k.max_short = 13 * 65
    assert g.eng.start("NIFTY_SYN2_LIVE")["ok"]            # owner: instant - all done inside the Start itself
    assert g.r.params["lots"] == 2
    _balanced(g, 2)                                        # 3 strikes x 2 lots each side, all at Kotak
    assert g.r.book.fault is None and g.r.state["phase"] == "in" and not g.r.state.get("resize_to")
    assert any(e.get("event") == "lots_reduced" and e.get("to") == 2 for e in g.r.events)
    g.move(25650)                                          # and it keeps adjusting normally (a roll)
    lg = g.legs()
    assert 25600 not in lg["CE"] and len(lg["CE"]) == 3 and all(v == 2 for v in lg["CE"].values()), lg
    assert sum(lg["CE"].values()) == sum(lg["PE"].values())


def test_lots_raise_short_of_margin_settles_on_the_most_that_fits(universe, monkeypatch):
    g = _live_rig(universe, "NIFTY_SYN2_LIVE")
    assert g.eng.start("NIFTY_SYN2_LIVE")["ok"]
    _balanced(g, 1)
    g.k.max_short = 14 * 65                                # 4 lots a strike would need 24
    g.eng.set_params("NIFTY_SYN2_LIVE", {"lots": 4})
    g.move(25600)                                          # ONE tick: 4 refused -> 2 -> on, same moment
    assert g.r.params["lots"] == 2
    _balanced(g, 2)
    assert g.r.book.fault is None and g.r.state["phase"] == "in" and not g.r.book.pending_exit


def test_flat_entry_short_of_margin_goes_again_smaller(universe, monkeypatch):
    g = _live_rig(universe, "NIFTY_SYN2_LIVE")
    g.r.params["lots"] = 8
    g.k.max_short = 7 * 65                                 # not even the first pair (8 + 8) fits
    g.eng.start("NIFTY_SYN2_LIVE")                         # all inside the Start: 8 -> 4 -> 2 -> 1
    lots = g.r.params["lots"]
    assert lots == 1, lots                                 # 8 -> 4 -> 2 -> 1 (3 x 1 a side = 6 fits in 7)
    _balanced(g, 1)


# ── 10-Dec-2026 owner (SENSEX Premium live 14:57:50): a roll's sell refused for margin left calls 0 / puts 24 ────
def _sides(g):
    lg = CePeImbalance.legs(g.r.ctx)
    return sum(lg["CE"].values()), sum(lg["PE"].values())


def test_roll_sell_refused_for_margin_cuts_lots_and_stays_balanced(universe):
    g = _live_rig(universe, "NIFTY_SYN2_LIVE")
    g.r.params["lots"] = 2
    g.r.params["mtm_stop"] = 10 ** 6
    assert g.eng.start("NIFTY_SYN2_LIVE")["ok"]
    _balanced(g, 2)
    g.k.max_short = 11 * 65                         # the roll's buy-back frees 2, its new sell needs 2: 12 > 11
    g.move(25650)                                   # call out: BUY 25600 CE, SELL 25750 CE -> refused
    assert g.r.params["lots"] == 1
    lg = g.legs()
    assert lg == {"CE": {25650: 1, 25700: 1, 25750: 1}, "PE": {25500: 1, 25550: 1, 25600: 1}}, lg
    assert g.broker_net() == {k: -65 for k, p in g.r.book.positions.items() if p.lots}
    assert g.r.book.fault is None and g.r.state["phase"] == "in"
    assert any(e.get("event") == "lots_reduced" for e in g.r.events)


def test_roll_sell_refused_even_at_one_lot_buys_back_the_other_side(universe):
    g = _live_rig(universe, "NIFTY_SYN2_LIVE")
    g.r.params["mtm_stop"] = 10 ** 6
    assert g.eng.start("NIFTY_SYN2_LIVE")["ok"]
    _balanced(g, 1)
    g.k.max_short = 5 * 65                          # not even the 1-lot re-sell fits
    g.move(25650)
    ce, pe = _sides(g)
    assert ce == pe == 2, g.legs()                  # never one-sided: the farthest put bought back
    assert 25500 not in g.legs()["PE"], g.legs()
    assert g.broker_net() == {k: -65 for k, p in g.r.book.positions.items() if p.lots}
    assert any(e.get("event") == "balance_guard" for e in g.r.events)


def test_inside_the_margin_pause_a_roll_sends_nothing(universe):
    import time as _t
    g = _live_rig(universe, "NIFTY_SYN2_LIVE")
    g.r.params["mtm_stop"] = 10 ** 6
    assert g.eng.start("NIFTY_SYN2_LIVE")["ok"]
    held = CePeImbalance.legs(g.r.ctx)
    places = sum(1 for t, _ in g.k.calls if t == "place")
    g.r.book.margin_hold_until = _t.time() + 30
    g.move(25650)                                   # call out due - but its sell would be refused: no buy either
    assert sum(1 for t, _ in g.k.calls if t == "place") == places
    assert CePeImbalance.legs(g.r.ctx) == held
    g.r.book.margin_hold_until = 0.0
    g.move(25650)                                   # pause over: the roll goes whole
    assert _sides(g) == (3, 3) and 25600 not in g.legs()["CE"]


def test_balance_guard_repairs_a_one_sided_book_and_respects_leg_exits(universe):
    g = Rig(universe, 25600, name="NIFTY_SYN2")
    g.r.params["mtm_stop"] = 0
    g.start()
    assert _sides(g) == (3, 3) and g.r.state.get("side_diff") == 0
    c = g.m.contract("NIFTY", g.e, 25700.0, "CE")
    assert g.r.book.order(c, "BUY", 1, "test: a half-done step").get("ok")      # calls 2, puts 3
    g.move(25600)
    assert _sides(g) == (2, 2), g.legs()                     # the farthest put bought back at once
    assert 25500 not in g.legs()["PE"]
    assert any(e.get("event") == "balance_guard" for e in g.r.events)
    c2 = g.m.contract("NIFTY", g.e, 25650.0, "CE")
    assert g.r.book.order(c2, "BUY", 1, "test").get("ok")    # calls 1, puts 2 ...
    g.r.state["side_diff"] = -1                              # ... as a FINISHED leg exit leaves it: legitimate
    assert g.r.strategy.balance_guard(g.r.ctx) is False and _sides(g) == (1, 2)
