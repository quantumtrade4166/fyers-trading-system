"""Paper-dip entry test (owner 15-Dec-2026).

Idea: run LIVE only after the PAPER Premium book is down Rs 20k / 30k / 40k / 50k, betting the day recovers.
Data: Breeze 1-second NIFTY days, Jan-2026 -> 2-Aug-2026 (before the closing auction), all DTEs we have.

  * SIGNAL  = the paper book: 7-Dec morning grid (gap 50, 4 strikes, start_otm 1, step 50) at 10 lots,
              NO stop / target / lock (how paper runs), 09:15:02 -> 15:29.
  * LIVE    = a fresh Premium book entered the second paper first hits the trigger, with the full 7-Dec morning
              settings at 5 lots: mtm_stop 25k, profit_target 26k, lock_start 20k keep 50%, exit_leg_below 0.5.
  * BASE    = the same LIVE settings entered at 09:15:02 every day (what we do now).
Costs: statutory charges, Kotak no brokerage. Fills at bid/ask (spread paid).

    .venv\\Scripts\\python.exe -m backtesting.syn_tofro_1s.paper_dip_entry [workers]
"""
import sys, json, time
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor

ROOT = Path(__file__).resolve().parents[2]
BZ = ROOT / "data" / "quotes_breeze"
META = ROOT / "data" / "BREEZE_OPTIONS" / "NIFTY_1S"
OUT = Path(__file__).parent / "results" / "paper_dip_entry.json"
LAST_DAY = "2026-08-02"
TRIGGERS = [20000, 30000, 40000, 50000]
LATEST_ENTRY = "15:00:00"
EXIT = "15:29:00"
GRID = {"strike_gap": 50, "strikes": 4, "start_otm": 1, "step": 50, "exit_leg_below": 0.5}
PAPER = dict(GRID, lots=10, mtm_stop=0, profit_target=0, lock_start=0, lock_gap=0, keep_pct=0, profit_floor=0)
LIVE = dict(GRID, lots=5, mtm_stop=25000, profit_target=26000, lock_start=20000, lock_gap=0, keep_pct=50, profit_floor=0)


def _setup():
    import backtesting.options_pivot_intraday.costs as costs
    costs.BROKERAGE_PER_ORDER = 0.0
    from live_trading_options.cepe_imbalance import replay_syn as RS
    RS.PATH_EVERY_S = 1
    if getattr(RS, "_dip1", False):          # wrap ONCE per process (re-wrapping stacked the -Rs 20 fix every day)
        return RS
    RS._dip1 = True
    orig = RS.charges

    def ch(trades, lot, date):
        by = {}
        for t in trades:
            by[t["symbol"]] = by.get(t["symbol"], 0) + 1
        return orig(trades, lot, date) - 20.0 * sum(max(0, n - 2) for n in by.values())
    RS.charges = ch
    return RS


def run(RS, d, params, entry):
    r = RS.run_day("NIFTY", d, lots=params["lots"], folder=BZ, rules="syn2", params=dict(params), entry=entry, exit_=EXIT)
    return r


def day(d):
    RS = _setup()
    t0 = time.time()
    dte = json.load(open(META / d / "meta.json"))["dte"]
    out = {"date": d, "dte": dte}
    try:
        p = run(RS, d, PAPER, "09:15:02")
        out["paper"] = {k: p[k] for k in ("gross", "net", "mtm_low", "mtm_low_at", "mtm_high")}
        trig = {}
        for th in TRIGGERS:
            hit = next((tm for tm, mtm, _ in p["path"] if mtm <= -th), None)
            trig[th] = hit
        out["paper"]["hits"] = trig
        b = run(RS, d, LIVE, "09:15:02")
        out["base"] = {k: b[k] for k in ("gross", "net", "mtm_low", "mtm_high")}
        out["live"] = {}
        done = {}
        for th, hit in trig.items():
            if not hit:
                continue
            h, m = map(int, hit.split(":"))          # path is minute-stamped -> enter at the START of the NEXT minute
            h, m = (h + 1, 0) if m == 59 else (h, m + 1)   # (never before paper actually hit: no look-ahead)
            ent = f"{h:02d}:{m:02d}:00"
            if ent > LATEST_ENTRY:
                continue
            if ent not in done:
                lv = run(RS, d, LIVE, ent)
                done[ent] = {k: lv[k] for k in ("entry_time", "gross", "net", "mtm_low", "mtm_high")}
            out["live"][str(th)] = dict(done[ent], trigger_at=ent)
    except Exception as e:
        out["error"] = repr(e)
    out["secs"] = round(time.time() - t0)
    return out


if __name__ == "__main__":
    workers = int(sys.argv[1]) if len(sys.argv) > 1 else 8
    days = sorted(p.parent.name for p in BZ.glob("*/NIFTY.qrec") if p.parent.name <= LAST_DAY and (META / p.parent.name / "meta.json").exists())
    print(len(days), "days", days[0], "->", days[-1], flush=True)
    res = []
    with ProcessPoolExecutor(workers) as ex:
        for r in ex.map(day, days):
            res.append(r)
            print(r["date"], "dte", r["dte"], "paper", r.get("paper", {}).get("net"), "low", r.get("paper", {}).get("mtm_low"),
                  "hits", r.get("paper", {}).get("hits"), "base", r.get("base", {}).get("net"),
                  {k: v["net"] for k, v in r.get("live", {}).items()}, r.get("error", ""), f'{r["secs"]}s', flush=True)
    OUT.parent.mkdir(exist_ok=True)
    json.dump(res, open(OUT, "w"), indent=1, default=str)
    print("saved", OUT)
