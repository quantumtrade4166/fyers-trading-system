"""
live/hedge.py — day-long protective HEDGE umbrella for the live strangle.
========================================================================

Before the strategy's FIRST live short of the day, the controller asks this module
to BUY a far-OTM CE and a far-OTM PE, each trading NEAREST the hedge premium the
user typed (same expiry + lots as the strategy). Those long wings:
  * free the naked-short SPAN/exposure margin (so the shorts fit), and
  * cap tail risk for the whole session.

They are a DAY UMBRELLA: bought once, held all day, squared off at EOD only AFTER
the strategy's shorts are flat — a short is NEVER left without its wing.

This module is deliberately thin and side-effect-free: it only *chooses* the wings
(via the live Fyers quotes already used for strike selection) and exposes the pure
helpers the controller needs. The actual order placement / fill-confirm / state lives
in the controller, which owns the Kite client and the hardened order primitives.

Nothing here places an order, so it is safe to import and unit-test offline.
"""

from __future__ import annotations

import sys

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

import datetime as dt

from core import symbol_master
from core.strike_selector import (
    INDEX_SYMBOL, STRIKE_INTERVAL, MAX_OTM_SCAN, atm_strike, _batch_quotes,
)


# ────────────────────────────────────────────────────────────────────────────
# Pure helpers (no network / no broker) — unit-testable on their own.
# ────────────────────────────────────────────────────────────────────────────
def nearest_by_premium(candidates: list[tuple[int, float]], premium: float):
    """From [(strike, ltp), ...] pick the strike whose LTP is NEAREST `premium`.

    Tie-break prefers the CHEAPER wing (lower ltp) so we never knowingly overpay
    for the umbrella. Returns (strike, ltp) or None when no candidate has a price.
    """
    usable = [(s, l) for s, l in candidates if l is not None and l > 0]
    if not usable:
        return None
    return min(usable, key=lambda sl: (abs(sl[1] - premium), sl[1]))


def balanced_lot_sequence(start_lots: int) -> list[int]:
    """Lot counts to try on a MARGIN rejection, high → low, both legs kept equal.

    [start, start-1, ..., 1]. The controller resizes BOTH short legs to the same
    count each step, so the strangle can never go lopsided while stepping down.
    """
    n = int(start_lots)
    if n < 1:
        return []
    return list(range(n, 0, -1))


# ────────────────────────────────────────────────────────────────────────────
# Wing selection (uses the SAME live Fyers quotes as 9:20 strike selection).
# ────────────────────────────────────────────────────────────────────────────
def pick_hedge_strikes(client, index: str, expiry, premium: float,
                       *, beyond_ce: int | None = None,
                       beyond_pe: int | None = None) -> dict:
    """Choose the CE (above spot) and PE (below spot) wing each trading nearest
    `premium`, using real-time Fyers quotes.

    A wing is ALWAYS forced strictly further OTM than the strategy's own short
    strike (`beyond_ce` / `beyond_pe`) so the long leg can never sit inside the
    short it is meant to protect.

    Returns {ce_symbol, pe_symbol, ce_strike, pe_strike, ce_ltp, pe_ltp, spot,
    atm, expiry}. Raises RuntimeError if either side cannot be priced.
    """
    if isinstance(expiry, str):
        expiry = dt.date.fromisoformat(expiry)
    idx_sym = INDEX_SYMBOL[index]
    spot = _batch_quotes(client, [idx_sym]).get(idx_sym)
    if not spot:
        raise RuntimeError(f"hedge: no live spot quote for {index}")
    atm = atm_strike(spot, index)
    iv = STRIKE_INTERVAL[index]

    ce_cands: list[tuple[int, str]] = []
    pe_cands: list[tuple[int, str]] = []
    for n in range(1, MAX_OTM_SCAN + 1):
        cs, ps = atm + n * iv, atm - n * iv
        if beyond_ce is None or cs > beyond_ce:
            ce = symbol_master.find_symbol(index, expiry, cs, "CE")
            if ce:
                ce_cands.append((cs, ce))
        if beyond_pe is None or ps < beyond_pe:
            pe = symbol_master.find_symbol(index, expiry, ps, "PE")
            if pe:
                pe_cands.append((ps, pe))

    syms = [s for _, s in ce_cands] + [s for _, s in pe_cands]
    ltps = _batch_quotes(client, syms)

    ce_pick = nearest_by_premium([(cs, ltps.get(sym)) for cs, sym in ce_cands], premium)
    pe_pick = nearest_by_premium([(ps, ltps.get(sym)) for ps, sym in pe_cands], premium)
    if ce_pick is None or pe_pick is None:
        raise RuntimeError(f"hedge: could not price a wing near ₹{premium} for {index} "
                           f"(ce={ce_pick}, pe={pe_pick})")

    ce_strike, ce_ltp = ce_pick
    pe_strike, pe_ltp = pe_pick
    ce_sym = dict(ce_cands)[ce_strike]
    pe_sym = dict(pe_cands)[pe_strike]
    return {
        "index": index, "expiry": expiry.isoformat(),
        "ce_symbol": ce_sym, "pe_symbol": pe_sym,
        "ce_strike": ce_strike, "pe_strike": pe_strike,
        "ce_ltp": round(ce_ltp, 2), "pe_ltp": round(pe_ltp, 2),
        "spot": round(spot, 2), "atm": atm, "premium": premium,
    }
