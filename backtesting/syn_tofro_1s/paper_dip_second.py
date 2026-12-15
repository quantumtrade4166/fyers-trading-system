"""Morning entry + paper-dip SECOND entry (owner 15-Dec-2026).

  1. MORNING : enter 09:15:02 with the 7-Dec morning settings at 5 lots (stop 25k, target 26k, lock 20k keep 50%).
  2. If the morning trade has EXITED IN PROFIT (target / lock), wait for the PAPER book (10 lots, no stop, from
     09:15) to be at or below -X  (X = 20k / 30k / 40k / 50k) at or after the morning exit, then enter a fresh
     Premium book (same settings, 5 lots) at the start of the next minute, not after 15:00.
  3. Max loss for the DAY = Rs 50k: the second entry's mtm_stop = morning profit + 50k  (variant "wide"),
     or the normal 25k stop (variant "std") for comparison.
Data: Breeze 1-second NIFTY days Jan -> 2-Aug-2026 (before the closing auction). Costs: statutory, no brokerage.

    .venv\\Scripts\\python.exe -m backtesting.syn_tofro_1s.paper_dip_second [workers]
"""
import sys, json, time
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor
from backtesting.syn_tofro_1s.paper_dip_entry import BZ, META, LAST_DAY, EXIT, PAPER, LIVE, TRIGGERS, LATEST_ENTRY

import os
LOTS = int(os.environ.get("DIP_LOTS", "5")); SCALE = float(os.environ.get("DIP_SCALE", "1"))
LIVE = dict(LIVE, lots=LOTS, mtm_stop=round(LIVE["mtm_stop"] * SCALE), profit_target=round(LIVE["profit_target"] * SCALE),
            lock_start=round(LIVE["lock_start"] * SCALE))
TAG = os.environ.get("DIP_TAG", "")
OUT = Path(__file__).parent / "results" / f"paper_dip_second{TAG}.json"
DAY_MAX_LOSS = 50000
_LAST = {}


def _setup():
    import backtesting.options_pivot_intraday.costs as costs
    costs.BROKERAGE_PER_ORDER = 0.0
    from live_trading_options.cepe_imbalance import replay_syn as RS
    RS.PATH_EVERY_S = 1
    if getattr(RS, "_dip2", False):
        return RS
    orig = RS.charges

    def ch(trades, lot, date):
        _LAST["exit"] = (trades[-1].get("time"), trades[-1].get("reason")) if trades else (None, None)
        by = {}
        for t in trades:
            by[t["symbol"]] = by.get(t["symbol"], 0) + 1
        return orig(trades, lot, date) - 20.0 * sum(max(0, n - 2) for n in by.values())
    RS.charges, RS._dip2 = ch, True
    return RS


def run(RS, d, params, entry):
    r = RS.run_day("NIFTY", d, lots=params["lots"], folder=BZ, rules="syn2", params=dict(params), entry=entry, exit_=EXIT)
    r["exit_at"], r["exit_reason"] = _LAST.pop("exit", (None, None))
    return r


def next_min(hhmm):
    h, m = map(int, hhmm[:5].split(":"))
    h, m = (h + 1, 0) if m == 59 else (h, m + 1)
    return f"{h:02d}:{m:02d}:00"


def day(d):
    RS = _setup()
    t0 = time.time()
    out = {"date": d, "dte": json.load(open(META / d / "meta.json"))["dte"]}
    try:
        mo = run(RS, d, LIVE, "09:15:02")
        ex_at = (mo["exit_at"] or "")[:8]
        early = mo["exit_reason"] not in (None, "exit time") and ex_at and ex_at < LATEST_ENTRY
        out["morning"] = {"net": mo["net"], "exit_at": ex_at, "exit_reason": mo["exit_reason"], "early_exit": bool(early)}
        out["second"] = {}
        if not (early and mo["net"] > 0):
            return out
        p = run(RS, d, PAPER, "09:15:02")
        out["paper_net"] = p["net"]
        done = {}
        for th in TRIGGERS:
            hit = next((tm for tm, mtm, _ in p["path"] if tm >= ex_at[:5] and mtm <= -th), None)
            if not hit:
                continue
            ent = max(next_min(hit), next_min(ex_at))
            if ent > LATEST_ENTRY:
                continue
            res = {"trigger_at": ent}
            for var, stop in (("std", LIVE["mtm_stop"]), ("wide", round(mo["net"] + DAY_MAX_LOSS))):
                key = (ent, stop)
                if key not in done:
                    s = run(RS, d, dict(LIVE, mtm_stop=stop), ent)
                    done[key] = {"net": s["net"], "stop": stop, "exit_at": s["exit_at"], "exit_reason": s["exit_reason"], "low": s["mtm_low"]}
                res[var] = done[key]
            out["second"][str(th)] = res
    except Exception as e:
        out["error"] = repr(e)
    finally:
        out["secs"] = round(time.time() - t0)
    return out


if __name__ == "__main__":
    workers = int(sys.argv[1]) if len(sys.argv) > 1 else 8
    days = sorted(p.parent.name for p in BZ.glob("*/NIFTY.qrec") if p.parent.name <= LAST_DAY and (META / p.parent.name / "meta.json").exists())
    print(len(days), "days", flush=True)
    res = []
    with ProcessPoolExecutor(workers) as ex:
        for r in ex.map(day, days):
            res.append(r)
            print(r["date"], r["dte"], r.get("morning"), {k: (v["trigger_at"], v["std"]["net"], v["wide"]["net"]) for k, v in r.get("second", {}).items()},
                  r.get("error", ""), f'{r["secs"]}s', flush=True)
    json.dump(res, open(OUT, "w"), indent=1, default=str)
    print("saved", OUT)
