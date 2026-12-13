"""Open=High / Open=Low on NIFTY weekly options -- full variant grid.

Families (X = a contract CE/PE at moneyness m, opp(X) = other type, same m):
  A  X open=high  -> SELL X      stop: X above its candle high
  B  X open=low   -> BUY  X      stop: X below its candle low
  C  X open=high  -> BUY  opp(X) stop: 'sig' X above candle high | 'own' opp below its candle low
  D  X open=low   -> SELL opp(X) stop: 'sig' X below candle low  | 'own' opp above its candle high
  E1 spot O=H -> SELL CE(m)   E2 spot O=H -> BUY PE(m)
  F1 spot O=L -> SELL PE(m)   F2 spot O=L -> BUY CE(m)      stop: 'sig' spot crosses candle | 'own'
Grid: m -1..3, candle 5/15 min, tolerance tight/loose, entry close/break, conf (A/B: opposite
type shows the mirror pattern), 9 exits. 1 lot, Rs costs + 0.5 pt slippage on market fills.
    python bt.py 2026        -> results/grid_2026.csv  + results/trades_2026.pkl
"""
import sys, pickle, itertools, datetime as dt
sys.stdout.reconfigure(encoding="utf-8"); sys.stderr.reconfigure(encoding="utf-8")
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]; sys.path.insert(0, str(ROOT))
import numpy as np, pandas as pd
try:
    from numba import njit
except ImportError:                      # numba optional (VPS): plain-python fallback
    def njit(*a, **k):
        return (lambda f: f) if not (a and callable(a[0])) else a[0]
from backtesting.options_pivot_intraday import costs as C
from backtesting.options_st_directional.config import lot_size

OUT = Path(__file__).parent / "results"
SLIP = 0.5
T_EXIT = 360            # 15:15
DEADLINE = 165          # break entries only until 12:00
C.STT_SCHEDULE.append(("2026-04-01", 0.0015))   # Budget 2026: options STT 0.1% -> 0.15%

EXITS = ["time", "t1", "t2", "t3", "be", "tr5", "tr15", "ema", "vwap"]


@njit(cache=True)
def sim(yo, yh, yl, yc, eh, el, e_is_y, rh, rl, side, T, mode, trig, stop_kind, stop_lvl,
        own_ext, tgtR, be, tb, xsig, slip):
    """One trade. side +1 long / -1 short. Entry series (eh, el): break of trig.
    stop_kind 0: own Y stop at stop_lvl; 1: ref high > lvl; 2: ref low < lvl.
    Returns entry, exit, ei, xi (ei=-1 if no trade)."""
    n = yo.shape[0]
    ei = -1; ent = 0.0
    if mode == 0:
        ei = T; ent = yo[T] + side * slip
    else:
        for j in range(T, DEADLINE + 1):
            # invalidation before entry
            if stop_kind == 0:
                if (side < 0 and yh[j] >= stop_lvl) or (side > 0 and yl[j] <= stop_lvl):
                    return 0.0, 0.0, -1, -1
            elif stop_kind == 1:
                if rh[j] > stop_lvl:
                    return 0.0, 0.0, -1, -1
            else:
                if rl[j] < stop_lvl:
                    return 0.0, 0.0, -1, -1
            hit = False
            # entry direction follows the signal: short-type signals break DOWN on E
            if trig < 0:      # break below -trig
                if el[j] < -trig:
                    hit = True
            else:
                if eh[j] > trig:
                    hit = True
            if hit:
                ei = j
                if e_is_y:
                    if side < 0:
                        ent = min(-trig, yo[j]) - slip
                    else:
                        ent = max(trig, yo[j]) + slip
                else:
                    ent = yc[j] + side * slip
                break
        if ei < 0:
            return 0.0, 0.0, -1, -1
    # risk unit in Y terms
    R = abs(ent - own_ext)
    if R < 0.5:
        R = 0.5
    tgt = ent + side * tgtR * R if tgtR > 0 else 0.0
    stop = stop_lvl                 # own-type stop level (Y price) or ref level
    ystop = own_ext if stop_kind != 0 else stop_lvl   # Y-price stop used for BE/trail
    moved = False
    tstop = 1e18 if side < 0 else -1e18      # trailing (own Y extremes)
    start = ei if mode == 1 else ei
    for j in range(start, n):
        if j >= T_EXIT:
            return ent, yo[j] - side * slip, ei, j
        # trailing level update from completed blocks after entry
        if tb > 0 and j % tb == 0 and j - tb >= ei - (ei % tb):
            b0 = j - tb
            hh = -1e18; ll = 1e18
            for k in range(b0, j):
                if yh[k] > hh: hh = yh[k]
                if yl[k] < ll: ll = yl[k]
            if side < 0:
                if hh < tstop: tstop = hh
            else:
                if ll > tstop: tstop = ll
        # indicator exit at bar open
        if xsig[j] and j > ei:
            return ent, yo[j] - side * slip, ei, j
        # stops (conservative: checked before target)
        if stop_kind == 0 or moved:
            lvl = ystop if moved else stop
            if side < 0 and yh[j] >= lvl:
                return ent, max(lvl, yo[j]) + slip, ei, j
            if side > 0 and yl[j] <= lvl:
                return ent, min(lvl, yo[j]) - slip, ei, j
        else:
            if (stop_kind == 1 and rh[j] > stop) or (stop_kind == 2 and rl[j] < stop):
                return ent, yc[j] - side * slip, ei, j
        if tb > 0:
            if side < 0 and yh[j] >= tstop and tstop < 1e17:
                return ent, max(tstop, yo[j]) + slip, ei, j
            if side > 0 and yl[j] <= tstop and tstop > -1e17:
                return ent, min(tstop, yo[j]) - slip, ei, j
        if tgtR > 0:
            if side < 0 and yl[j] <= tgt:
                return ent, min(tgt, yo[j]), ei, j
            if side > 0 and yh[j] >= tgt:
                return ent, max(tgt, yo[j]), ei, j
        if be and not moved:
            if (side < 0 and yl[j] <= ent - R) or (side > 0 and yh[j] >= ent + R):
                moved = True; ystop = ent
    return ent, yc[n - 1] - side * slip, ei, n - 1


def ind_exits(c):
    """Per-minute exit flags from 5-min block closes: EMA9 and VWAP crosses."""
    n = len(c["o"]); nb = n // 5
    cl = c["c"][4::5][:nb]
    ema = pd.Series(cl).ewm(span=9, adjust=False).mean().values
    tp = (c["h"] + c["l"] + c["c"]) / 3
    v = np.maximum(c["v"], 0)
    cv = np.cumsum(tp * v); cvol = np.cumsum(v)
    vw = np.where(cvol > 0, cv / np.maximum(cvol, 1), np.cumsum(tp) / np.arange(1, n + 1))
    vwb = vw[4::5][:nb]
    out = {}
    for name, ref in (("ema", ema), ("vwap", vwb)):
        for side in (1, -1):
            f = np.zeros(n, dtype=np.bool_)
            bad = (cl < ref) if side > 0 else (cl > ref)
            for b in np.nonzero(bad)[0]:
                if 5 * (b + 1) < n:
                    f[5 * (b + 1)] = True
            out[(name, side)] = f
    return out


def candle(a, T):
    return a["o"][0], a["h"][:T].max(), a["l"][:T].min()


def is_oh(o, h, tol, spot=False):
    return (h - o) <= (o * (0.0002 if tol == 0 else 0.001) if spot else (0.05 if tol == 0 else 0.01 * o))


def is_ol(o, l, tol, spot=False):
    return (o - l) <= (o * (0.0002 if tol == 0 else 0.001) if spot else (0.05 if tol == 0 else 0.01 * o))


NOX = np.zeros(375, dtype=np.bool_)
EXSPEC = {"time": (0, False, 0, None), "t1": (1, False, 0, None), "t2": (2, False, 0, None),
          "t3": (3, False, 0, None), "be": (0, True, 0, None), "tr5": (0, False, 5, None),
          "tr15": (0, False, 15, None), "ema": (0, False, 0, "ema"), "vwap": (0, False, 0, "vwap")}


def run(year):
    days = pickle.load(open(OUT / f"prep_{year}.pkl", "rb"))
    rows = []
    for d in days:
        day = d["day"]; ds = str(day.date()); qty = lot_size(d["expiry"])
        con = d["con"]; sp = d["spot"]
        ix = {k: ind_exits(v) for k, v in con.items()}
        for k in con:
            for a in ("o", "h", "l", "c"):
                con[k][a] = np.ascontiguousarray(con[k][a], dtype=np.float64)
        for a in ("o", "h", "l", "c"):
            sp[a] = np.ascontiguousarray(sp[a], dtype=np.float64)

        def emit(fam, m, T, tol, mode, var, typ, Y, ykey, side, E, e_is_y, R_, stop_kind, stop_lvl, own_ext, trig):
            for ex in EXITS:
                tgtR, be, tb, ind = EXSPEC[ex]
                xs = ix[ykey][(ind, side)] if ind else NOX
                ent, xit, ei, xi = sim(Y["o"], Y["h"], Y["l"], Y["c"], E["h"], E["l"], e_is_y,
                                       R_["h"], R_["l"], side, T, mode, trig, stop_kind, stop_lvl,
                                       own_ext, tgtR, be, tb, xs, SLIP)
                if ei < 0:
                    continue
                pts = side * (xit - ent)
                sell, buy = (xit, ent) if side > 0 else (ent, xit)
                cost = C.statutory_costs(sell, buy, qty, ds)["total"]
                rows.append((fam, m, T, tol, mode, var, ex, ds, d["dte"], typ, side, ent, xit,
                             ei, xi, pts, pts * qty - cost, cost))

        for T, tol, mode in itertools.product((5, 15), (0, 1), (0, 1)):
            # spot candle
            so, shh, sll = candle(sp, T)
            s_oh, s_ol = is_oh(so, shh, tol, True), is_ol(so, sll, tol, True)
            cand = {k: candle(v, T) for k, v in con.items()}
            for (typ, m), X in con.items():
                o, h, l = cand[(typ, m)]
                oppk = ("PE" if typ == "CE" else "CE", m)
                oh, ol = is_oh(o, h, tol), is_ol(o, l, tol)
                for conf in (0, 1):
                    ok_conf_oh = ok_conf_ol = True
                    if conf:
                        if oppk not in con:
                            continue
                        po, ph, pl = cand[oppk]
                        ok_conf_oh, ok_conf_ol = is_ol(po, pl, tol), is_oh(po, ph, tol)
                    if oh and ok_conf_oh:   # A
                        emit("A", m, T, tol, mode, f"conf{conf}", typ, X, (typ, m), -1, X, True, X,
                             0, h, h, -l)
                    if ol and ok_conf_ol:   # B
                        emit("B", m, T, tol, mode, f"conf{conf}", typ, X, (typ, m), 1, X, True, X,
                             0, l, l, h)
                if oppk in con:
                    Y = con[oppk]; yo_, yh_, yl_ = cand[oppk]
                    if oh:   # C: buy opp
                        emit("C", m, T, tol, mode, "sig", oppk[0], Y, oppk, 1, X, False, X, 1, h, yl_, -l)
                        emit("C", m, T, tol, mode, "own", oppk[0], Y, oppk, 1, X, False, Y, 0, yl_, yl_, -l)
                    if ol:   # D: sell opp
                        emit("D", m, T, tol, mode, "sig", oppk[0], Y, oppk, -1, X, False, X, 2, l, yh_, h)
                        emit("D", m, T, tol, mode, "own", oppk[0], Y, oppk, -1, X, False, Y, 0, yh_, yh_, h)
            for m in (-1, 0, 1, 2, 3):
                legs = []
                if s_oh:
                    legs += [("E1", ("CE", m), -1, 1, shh, -sll), ("E2", ("PE", m), 1, 1, shh, -sll)]
                if s_ol:
                    legs += [("F1", ("PE", m), -1, 2, sll, shh), ("F2", ("CE", m), 1, 2, sll, shh)]
                for fam, yk, side, sk, lvl, trig in legs:
                    if yk not in con:
                        continue
                    Y = con[yk]; yo_, yh_, yl_ = cand[yk]
                    own = yh_ if side < 0 else yl_
                    emit(fam, m, T, tol, mode, "sig", yk[0], Y, yk, side, sp, False, sp, sk, lvl, own, trig)
                    emit(fam, m, T, tol, mode, "own", yk[0], Y, yk, side, sp, False, Y, 0, own, own, trig)
    cols = ["fam", "m", "T", "tol", "mode", "var", "exit", "date", "dte", "typ", "side", "entry",
            "exitpx", "ei", "xi", "pts", "net", "cost"]
    tr = pd.DataFrame(rows, columns=cols)
    tr.to_pickle(OUT / f"trades_{year}.pkl")
    g = summarize(tr)
    g.to_csv(OUT / f"grid_{year}.csv", index=False)
    print(f"{year}: {len(days)} days, {len(tr):,} trades, {len(g)} configs")
    return tr, g


KEY = ["fam", "m", "T", "tol", "mode", "var", "exit"]


def summarize(tr):
    def f(x):
        daily = x.groupby("date").net.sum()
        eq = daily.cumsum()
        dd = (eq - eq.cummax()).min()
        mon = x.groupby(x.date.str[:7]).net.sum()
        w = x.net[x.net > 0].sum(); l_ = -x.net[x.net < 0].sum()
        return pd.Series(dict(trades=len(x), days=x.date.nunique(), win=(x.net > 0).mean() * 100,
                              gross_pts=x.pts.sum(), net=x.net.sum(), avg=x.net.mean(),
                              pf=w / l_ if l_ > 0 else np.inf, maxdd=dd,
                              mon_pos=(mon > 0).mean() * 100))
    return tr.groupby(KEY).apply(f).reset_index().sort_values("net", ascending=False)


if __name__ == "__main__":
    for y in sys.argv[1:]:
        run(int(y))
