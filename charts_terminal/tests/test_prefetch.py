"""Nightly hourly-candle download (prefetch.py) and the Kite login window."""
import datetime as dt
import json
import os
import time
from types import SimpleNamespace as NS

from charts_terminal import prefetch as P
from charts_terminal.config import IST
from charts_terminal.history import KiteSource


def at(y, m, d, hh, mm=0):
    return dt.datetime(y, m, d, hh, mm, tzinfo=IST)


def test_kite_login_lasts_until_six_next_morning():
    v = KiteSource.token_valid
    assert v("2026-12-14", at(2026, 12, 14, 9, 5))
    assert v("2026-12-14", at(2026, 12, 15, 0, 10))          # after midnight: still good
    assert v("2026-12-14", at(2026, 12, 15, 5, 59))
    assert not v("2026-12-14", at(2026, 12, 15, 6, 0))        # expired
    assert not v("2026-12-12", at(2026, 12, 14, 5, 30))       # Saturday's login on Monday
    assert not v("2026-12-15", at(2026, 12, 14, 12, 0))       # a date in the future
    assert not v(None, at(2026, 12, 14, 12, 0)) and not v("junk", at(2026, 12, 14, 12, 0))


def _inst(tok, sym, kind, exp, strike=None, exch="NFO"):
    return NS(token=tok, symbol=sym, kind=kind, expiry=exp, strike=strike, exchange=exch)


def _master():
    opt = lambda root, exp, base, n, step, tok0: {
        base + i * step: {"CE": _inst(tok0 + 2 * i, f"{root}{base + i * step}CE", "CE", exp, base + i * step),
                          "PE": _inst(tok0 + 2 * i + 1, f"{root}{base + i * step}PE", "PE", exp, base + i * step)}
        for i in range(n)}
    derivs = {
        "ABC": {"fut": [_inst(1, "ABCFUT1", "FUT", "2026-12-29"), _inst(2, "ABCFUT2", "FUT", "2027-01-25"),
                        _inst(3, "ABCFUT3", "FUT", "2027-02-23"), _inst(4, "ABCOLD", "FUT", "2026-11-26")],
                "opt": {"2026-11-26": opt("ABC", "2026-11-26", 900, 40, 10, 100),
                        "2026-12-29": opt("ABC", "2026-12-29", 900, 40, 10, 200),
                        "2027-01-25": opt("ABC", "2027-01-25", 900, 40, 10, 300),
                        "2027-02-23": opt("ABC", "2027-02-23", 900, 40, 10, 400)}},
        "NIFTY": {"fut": [], "opt": {"2026-12-15": opt("NIFTY", "2026-12-15", 25000, 60, 50, 1000)}},
        "CRUDEOIL": {"fut": [_inst(9, "CRUDEFUT", "FUT", "2026-12-18", exch="MCX")], "opt": {}},
    }
    return NS(derivs=derivs, equity={"ABC": object()}, by_token={})


def test_pick_near_strikes_two_expiries_indices_first():
    todo = P.pick(_master(), {"ABC": 1101, "NIFTY": 26012}, dt.date(2026, 12, 14))
    roots = [r for r, _ in todo]
    assert roots[0] == "NIFTY" and set(roots) == {"NIFTY", "ABC"}           # index first; MCX left out
    nifty = [i for r, i in todo if r == "NIFTY"]
    assert len(nifty) == 21 * 2                                               # ATM 26000 +-10 strikes, CE + PE
    assert {i.strike for i in nifty} == {25500 + 50 * k for k in range(21)}
    abc = [i for r, i in todo if r == "ABC"]
    assert [i.symbol for i in abc if i.kind == "FUT"] == ["ABCFUT1", "ABCFUT2"]   # two live futures
    assert {i.expiry for i in abc if i.kind != "FUT"} == {"2026-12-29", "2027-01-25"}  # not expired, two only
    assert len([i for i in abc if i.kind != "FUT"]) == 2 * 21 * 2
    nopx = P.pick(_master(), {}, dt.date(2026, 12, 14))
    assert nopx and all(i.kind == "FUT" for _, i in nopx)                    # no price: futures only


class FakeHist:
    def __init__(self, tmp, saved):
        self.tmp, self.calls = tmp, []
        self.kite = NS(available=lambda: True, error="", pace=1.0, client=lambda: None)
        self.eod = NS(latest=lambda seg: None)
        for tok, to in saved.items():
            _, meta = self._paths(tok, P.INTERVAL)
            meta.write_text(json.dumps({"from": "2026-09-01", "to": to}))

    def _paths(self, token, interval):
        d = self.tmp / str(token)
        d.mkdir(parents=True, exist_ok=True)
        return d / f"{interval}.parquet", d / f"{interval}.json"

    def _kite_range(self, token, interval, start, end, continuous):
        self.calls.append((token, interval, start, end, self.kite.pace))


def test_night_run_fetches_only_missing_days(tmp_path, monkeypatch):
    master = _master()
    inst = NS(master=lambda: master, underlying_of=lambda i: None)
    nifty = [i for r, i in P.pick(master, {"NIFTY": 26012, "ABC": 1101}, dt.date(2026, 12, 15))]
    saved = {nifty[0].token: "2026-12-14", nifty[1].token: "2026-12-10"}      # one up to date, one behind
    hist = FakeHist(tmp_path, saved)
    nf = P.NightPrefetch(hist, inst)
    monkeypatch.setattr(nf, "spots", lambda: {"NIFTY": 26012, "ABC": 1101})
    monkeypatch.setattr(P, "ist_now", lambda: at(2026, 12, 15, 0, 1))
    rep = nf.run_once(now=at(2026, 12, 15, 0, 0), sleep=lambda s: None)
    assert rep["contracts"] == len(nifty) and rep["up_to_date"] == 1 and rep["fetched"] == len(nifty) - 1
    first = {c[0]: c for c in hist.calls}
    assert first[nifty[1].token][2:4] == (dt.date(2026, 12, 11), dt.date(2026, 12, 14))      # only the gap
    assert first[nifty[2].token][2] == dt.date(2026, 12, 14) - dt.timedelta(days=P.FIRST_DAYS)  # new: 100 days
    assert all(c[1] == "60minute" and c[4] == P.PACE_S for c in hist.calls)               # night pace
    assert hist.kite.pace == 1.0                                                           # daytime pace back
    assert nf.status["state"] == "waiting" and rep["finished"]


def test_night_run_stops_before_login_expires(tmp_path, monkeypatch):
    master = _master()
    hist = FakeHist(tmp_path, {})
    nf = P.NightPrefetch(hist, NS(master=lambda: master, underlying_of=lambda i: None))
    monkeypatch.setattr(nf, "spots", lambda: {"NIFTY": 26012})
    monkeypatch.setattr(P, "ist_now", lambda: at(2026, 12, 15, 5, 31))
    rep = nf.run_once(now=at(2026, 12, 15, 0, 0), sleep=lambda s: None)
    assert hist.calls == [] and "05:31" in rep["stopped"]
    hist.kite.available = lambda: False
    hist.kite.error = "Kite token is from 2026-12-12"
    rep = nf.run_once(now=at(2026, 12, 15, 0, 0), sleep=lambda s: None)
    assert rep["stopped"].startswith("Kite off") and hist.calls == []


def test_next_run_and_prune(tmp_path):
    nf = P.NightPrefetch(None, NS(master=lambda: NS(by_token={5: object()})))
    assert nf.next_run(at(2026, 12, 14, 23, 59)) == at(2026, 12, 15, 0, 0)
    assert nf.next_run(at(2026, 12, 15, 0, 0, )) == at(2026, 12, 16, 0, 0)
    for tok, age_days in ((5, 90), (6, 90), (7, 2)):           # 5 still listed, 6 expired + old, 7 expired + recent
        d = tmp_path / str(tok)
        d.mkdir()
        f = d / "60minute.parquet"
        f.write_text("x")
        old = time.time() - age_days * 86400
        os.utime(f, (old, old))
    assert nf.prune(tmp_path) == 1
    assert sorted(p.name for p in tmp_path.iterdir()) == ["5", "7"]
