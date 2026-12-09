"""Synthetic To-and-Fro on Breeze 1-second days for any index / DTE (real rules via replay_syn).
    python -m backtesting.syn_tofro_1s.run_idx NIFTY 1 <rules> '<params json>' <tag> [entry] [exit] [from] [to]
Owner 6-Dec: NIFTY 1 DTE, Jan-2026 -> 2-Aug-2026 (closing auction from 3-Aug changes the close)."""
import sys, json, time
sys.stdout.reconfigure(encoding="utf-8")
from pathlib import Path
from live_trading_options.cepe_imbalance import replay_syn as RS
ROOT = Path(__file__).resolve().parents[2]
BZ = ROOT / "data" / "quotes_breeze"
idx, dte, rules, params, tag = sys.argv[1], int(sys.argv[2]), sys.argv[3], json.loads(sys.argv[4]), sys.argv[5]
entry = sys.argv[6] if len(sys.argv) > 6 else "09:20"
exit_ = sys.argv[7] if len(sys.argv) > 7 else "15:15"
d0 = sys.argv[8] if len(sys.argv) > 8 else "2000-01-01"
d1 = sys.argv[9] if len(sys.argv) > 9 else "2099-01-01"
DAYS = sorted(p.parent.name for p in BZ.glob(f"*/{idx}.qrec")
              if d0 <= p.parent.name <= d1
              and json.load(open(ROOT / "data" / "BREEZE_OPTIONS" / f"{idx}_1S" / p.parent.name / "meta.json"))["dte"] == dte)
# owner 3-Dec: Kotak charges NO brokerage -> statutory charges only
import backtesting.options_pivot_intraday.costs as _costs
_costs.BROKERAGE_PER_ORDER = 0.0
_orig = RS.charges
def _extra_orders(trades):
    by = {}
    for t in trades:
        by[t["symbol"]] = by.get(t["symbol"], 0) + 1
    return sum(max(0, n - 2) for n in by.values())
_LAST = {}
def _charges(trades, lot, date):
    _LAST["exit"] = (trades[-1].get("time"), trades[-1].get("reason")) if trades else (None, None)   # owner 9-Dec: exact exit second
    return _orig(trades, lot, date) - 20.0 * _extra_orders(trades)
RS.charges = _charges
# owner 8-Dec: BACKTEST-ONLY trail - once MTM reaches "_trail_arm" (at/after "_trail_from"), exit all if MTM <= "_trail_floor"
TA, TF, TFROM = params.pop("_trail_arm", 0), params.pop("_trail_floor", 0), params.pop("_trail_from", "09:16:00")
if TA:
    import datetime as _dt
    from live_trading_options.cepe_imbalance import strategy as _S
    _IST = _dt.timezone(_dt.timedelta(hours=5, minutes=30))
    _orig_me = _S.CePeImbalance.money_exit
    def _me(self, ctx):
        m = float(ctx.book.mtm()["total"])
        if ctx.now.astimezone(_IST).strftime("%H:%M:%S") >= TFROM and m >= TA:
            ctx.state["trail_armed"] = True
        if ctx.state.get("trail_armed") and m <= TF:
            why = f"trail: MTM {m:,.0f} <= {TF:,.0f} after reaching {TA:,.0f}"
            ctx.book.exit_all(why)
            ctx.state["phase"] = "stopped"
            ctx.log("profit_exit", why=why, mtm=ctx.book.mtm()["total"], exits=0)
            ctx.save()
            return True
        return _orig_me(self, ctx)
    _S.CePeImbalance.money_exit = _me
out = []
# owner 7-Dec: stop / target as a % of MARGIN USED. "_stop_pct" / "_target_pct" (e.g. 0.5) -> rupees per day from an
# estimated margin: each CE+PE lot pair ~= "_margin_frac" (default 10%) of the index notional (index x lot size).
SP, TP, MF = params.pop("_stop_pct", 0), params.pop("_target_pct", 0), params.pop("_margin_frac", 0.10)
for d in DAYS:
    t = time.time()
    p = dict(params)
    if SP or TP:
        m = json.load(open(ROOT / "data" / "BREEZE_OPTIONS" / f"{idx}_1S" / d / "meta.json"))
        lvl = (m["index_low"] + m["index_high"]) / 2
        margin = MF * lvl * RS.LOT_FALLBACK[idx] * p.get("lots", 1) * p.get("strikes", 3)
        if SP: p["mtm_stop"] = round(margin * SP / 100)
        if TP: p["profit_target"] = round(margin * TP / 100)
    try:
        r = RS.run_day(idx, d, lots=1, folder=BZ, rules=rules, params=p, entry=entry, exit_=exit_)
        r["stop_rs"], r["target_rs"] = p.get("mtm_stop"), p.get("profit_target")
        r["exit_at"], r["exit_reason"] = _LAST.pop("exit", (None, None))
    except Exception as e:
        r = {"date": d, "error": repr(e)}
    r["src"] = "breeze"
    out.append(r)
    print(d, {k: r.get(k) for k in ("entry_time", "adjustments", "gross", "charges", "net", "mtm_low", "mtm_high", "error")},
          f"{time.time()-t:.0f}s", flush=True)
res = Path(__file__).parent / "results"; res.mkdir(exist_ok=True)
json.dump(out, open(res / f"{idx.lower()}{dte}_{tag}.json", "w"), indent=1, default=str)
