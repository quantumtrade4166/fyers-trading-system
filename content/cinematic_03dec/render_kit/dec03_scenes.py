"""3-Dec-2026 reel — real data only.
Sensex Premium (SENSEX_SYN2_LIVE, Kotak P live): history MTM + index, trade log (lots), settings log (MTM stop).
Market Sensex ATM straddle: MCX/NSE desk atm history. Crude: MCX terminal live MTM + live book.
"""
import os, json, math, datetime as dt
import numpy as np
from reelkit import *

RAW = os.path.join(HERE, "raw")
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
DAY = dt.datetime(2026, 12, 3, tzinfo=IST)
def at(hhmm):
    h, m, *s = map(int, hhmm.split(":")); return DAY.replace(hour=h, minute=m, second=s[0] if s else 0).timestamp()
def clock(t): return dt.datetime.fromtimestamp(t, IST).strftime("%H:%M:%S")

# ------------------------------------------------------------------ Sensex Premium live book
_rows = [json.loads(l) for l in open(os.path.join(RAW, "SENSEX_SYN2_LIVE.jsonl"), encoding="utf-8")]
_rows = [r for r in _rows if at("09:15:10") <= r["t"] <= at("15:29:30")]
_t = np.array([r["t"] for r in _rows]); _m = np.array([r["mtm"] for r in _rows], float); _ref = np.array([r.get("ref") or np.nan for r in _rows], float)
grid = np.arange(_t[0], _t[-1], 3.0)                               # 3-s grid for drawing
SX_T, SX_V = grid, np.interp(grid, _t, _m)
ok = ~np.isnan(_ref); SX_IDX = np.interp(grid, _t[ok], _ref[ok])
SX_FINAL = round(float(_m[-1]))                                    # 26,784 (exit_time event mtm 26784.2)
i_lo = int(np.argmin(_m)); SX_LOW, SX_LOW_T = float(_m[i_lo]), float(_t[i_lo])
params = [json.loads(l) for l in open(os.path.join(RAW, "SENSEX_SYN2_LIVE_events.jsonl"), encoding="utf-8")]
stops = {e.get("mtm_stop") for e in params if e["event"] == "params" and "mtm_stop" in e}
assert stops == {25000}, stops                                     # stop never changed during the day
MTM_STOP = 25000
exit1 = next(e for e in params if e["event"] == "profit_exit")     # 13:13 profit exit
EXIT1_T, EXIT1_V = exit1["ts"], exit1["mtm"]
exit2 = next(e for e in params if e["event"] == "exit_time")
EXIT2_T = exit2["ts"]

# lots (CE + PE) from the live trade log, ignoring the 40-s margin-rejected false start before 09:18
pos, steps = {}, []
for l in open(os.path.join(RAW, "SENSEX_SYN2_LIVE_trades.jsonl"), encoding="utf-8"):
    r = json.loads(l)
    if not r.get("ok") or not r.get("lots"): continue
    pos[r["symbol"]] = r["pos_after"]
    tot = sum(-v for v in pos.values() if v < 0)
    if r["ts"] < at("09:18:00"): continue
    if steps and r["ts"] - steps[-1][0] < 90: steps[-1] = (steps[-1][0], tot)     # one cluster of orders = one change
    else: steps.append((r["ts"], tot))
LOT_T = np.array([a for a, _ in steps]); LOT_N = np.array([b for _, b in steps])
def lots_at(t):
    i = np.searchsorted(LOT_T, t, side="right") - 1
    return int(LOT_N[i]) if i >= 0 else 0
# events for chips
EVENTS = []
prev = 0
for ts, n in steps:
    if n == prev: continue
    if prev == 0 and not EVENTS: txt, kind = f"ENTRY  ·  {n} LOTS", "key"
    elif n == 0 and abs(ts - EXIT1_T) < 300: txt, kind = f"PROFIT EXIT  ·  {inr(EXIT1_V)}", "key"
    elif n == 0: txt, kind = f"EXIT  ·  {inr(SX_FINAL)}", "key"
    elif prev == 0: txt, kind = f"RE-ENTRY  ·  {n} LOTS", "key"
    elif n > prev: txt, kind = f"+{n - prev} LOTS  →  {n}", "add"
    else: txt, kind = f"RESHAPE  ·  {n} LOTS", "add"
    EVENTS.append((ts, txt, kind, n)); prev = n
SX_OPEN_IDX = float(SX_IDX[0]); SX_LOW_IDX = float(np.interp(SX_LOW_T, SX_T, SX_IDX))

# market ATM straddle (ATM CE + ATM PE)
_a = json.load(open(os.path.join(RAW, "atm_2026-12-03.json"), encoding="utf-8"))["SENSEX"]
_a = [p for p in _a if at("09:15:30") <= p[0] <= at("15:29:30")]
AT_T = np.array([p[0] for p in _a]); AT_V = np.array([p[1] for p in _a], float)
AT_V = np.array([np.median(AT_V[max(0, i - 6):i + 7]) for i in range(len(AT_V))])   # 13-tick median: drops one-tick ATM-switch spikes
ATM_OPEN = float(np.interp(at("09:16"), AT_T, AT_V)); ATM_LOW = float(np.interp(SX_LOW_T, AT_T, AT_V)); ATM_END = float(np.interp(at("15:28"), AT_T, AT_V))

# ------------------------------------------------------------------ Crude (MCX terminal, live)
_c = json.load(open(os.path.join(RAW, "mtm_live_2026-12-03.json"), encoding="utf-8"))
_book = json.load(open(os.path.join(RAW, "live_book_2026-12-03.json"), encoding="utf-8"))
assert not any(p["net"] for p in _book["positions"].values())
CR_FINAL = round(sum(p["realized"] for p in _book["positions"].values()))      # 13,530
_last = max((o.get("t_done") or o["t0"]) for o in _book["orders"])
CR_T = np.array([p[0] for p in _c if p[0] <= _last + 60] + [_last + 60]); CR_V = np.array([p[1] for p in _c if p[0] <= _last + 60] + [CR_FINAL], float)

# ------------------------------------------------------------------ pacing (same speed for every MTM chart)
SLOW = (at("09:50:30"), at("09:57:00"))
FLAT = (at("13:14:00"), at("14:45:00"))
def sx_weight(x):
    if FLAT[0] <= x <= FLAT[1]: return 0.10                         # fast-forward through the flat 1h32m
    if at("09:15") <= x < at("09:27"): return 16.0                  # line A: entry
    if at("09:27") <= x < SLOW[0]: return 8.5                       # line B: scaling in
    if SLOW[0] <= x <= SLOW[1]: return 17.0                         # slow-motion into the day's low (line 2)
    if SLOW[1] < x <= at("10:04:20"): return 14.0                   # line 2 continues until 54 lots
    if at("10:04:20") < x <= at("10:30"): return 10.0               # line 3: "even at 54 lots..."
    return 1.0
SX_MAP = time_map(SX_T, sx_weight)
def tail_weight(x):                                                  # after the voice lines: rest of the day moves quicker
    return 0.45 if x > at("10:30") and not (FLAT[0] <= x <= FLAT[1]) else sx_weight(x)
SX_MAP = time_map(SX_T, tail_weight)
PR_MAP = time_map(SX_T, lambda x: 0.10 if FLAT[0] <= x <= FLAT[1] else (2.0 if x < at("10:30") else 1.0))   # premium scene: even pace, no slow-mo

# ------------------------------------------------------------------ layout
CH = dict(px0=300, px1=W - 470, py0=BAR + 430, py1=H - BAR - 230)      # main chart box (lot bar removed: owner)
LOTB = dict(py0=H - BAR - 360, py1=H - BAR - 190)                        # lot strip
MINI = dict(px0=1480, px1=2420, py0=BAR + 70, py1=BAR + 270)             # Sensex index mini-line
SX_ENV = smooth_envelope(SX_T, SX_V, 70 * 60)

def subtitle(tc, s, a, y=None, size=60):
    """First-person line, cinematic minimal: regular weight, open tracking, no box, soft shadow only."""
    y = y if y is not None else H - BAR - 80
    text(tc, s, W / 2, y, size, (1, 1, 1, 0.94 * a), spacing=4.5, anchor="c", weight=cairo.FONT_WEIGHT_NORMAL, shadow=0.75)

def header(tc, a, title, sub):
    text(tc, title, 300, BAR + 120, 58, (1, 1, 1, 0.92 * a), spacing=7)
    if sub: text(tc, sub, 300, BAR + 192, 40, (1, 1, 1, 0.7 * a), spacing=7)

# ------------------------------------------------------------------ scene: opener
def opener(t, dur):
    """Date card, as in the 27-Nov reel: the day, then the index."""
    s, cr, ts, tc = new_surfaces(); cr.set_source_rgb(0, 0, 0); cr.paint()
    a = ease(seg(t, 0.3, 1.2)) * (1 - ease(seg(t, dur - 0.6, dur)))
    a2 = ease(seg(t, 0.8, 1.7)) * (1 - ease(seg(t, dur - 0.6, dur)))
    text(tc, "THURSDAY   ·   3 DEC 2026", W / 2, H / 2 - 10, 58, (1, 1, 1, 0.9 * a), spacing=14, anchor="c")
    text(tc, "SENSEX", W / 2, H / 2 + 80, 44, (1, 0.78, 0.42, 0.85 * a2), spacing=16, anchor="c")
    return s, ts, 1.0

# ------------------------------------------------------------------ scene: Sensex MTM with lots
def sensex_mtm(t, dur):
    s, cr, ts, tc = new_surfaces(); background(cr, cool=0.4)
    draw_end = dur - 2.4
    hp = ease(seg(t, 0.5, draw_end))
    head = SX_MAP(hp)
    k = max(2, int(np.searchsorted(SX_T, head)))
    tt, vv = SX_T[:k], SX_V[:k]
    pb = ease(seg(t, draw_end - 0.7, draw_end + 1.0))
    win = 70 * 60
    fx1 = head + win * 0.24; fx0 = fx1 - win
    if fx0 < SX_T[0] - 300: fx0, fx1 = SX_T[0] - 300, SX_T[0] - 300 + win
    x0, x1 = lerp(fx0, SX_T[0] - 300, pb), lerp(fx1, SX_T[-1] + 600, pb)
    lo = float(np.interp(head, SX_ENV[0], SX_ENV[1])); hi = float(np.interp(head, SX_ENV[0], SX_ENV[2]))
    span = max(hi - lo, 12000)
    y0f, y1f = lo - span * 0.30, hi + span * 0.42
    near_stop = ease(seg(head, at("09:40"), at("09:50"))) * (1 - ease(seg(head, at("10:25"), at("10:45"))))
    # stop line removed (owner): no extra headroom for it
    y0f = min(y0f, -4000); y1f = max(y1f, 6000)
    y0 = lerp(y0f, SX_V.min() - 6000, pb); y1 = lerp(y1f, SX_V.max() + 9000, pb)
    box = Box(x0, x1, y0, y1, CH["px0"], CH["px1"], CH["py0"], CH["py1"])
    cr.rectangle(0, BAR, W, H - 2 * BAR); cr.clip()
    # zero + stop lines
    dashed_h(cr, box, 0, "#ffffff", 0.16, 2, (8, 12))
    sa = 0.0                                                         # MTM stop line removed (owner)
    if sa > 0.01:
        dashed_h(cr, box, -MTM_STOP, DN, 0.75 * sa, 3)
        text(tc, f"MTM STOP  {inr(-MTM_STOP)}", CH["px1"] + 180, box.Y(-MTM_STOP) - 22, 38, (1, 0.6, 0.62, 0.95 * sa), spacing=3, anchor="r")
    xs, ys = signed_area_line(cr, box, tt.astype(float), vv)
    # head
    hv = vv[-1]; col = GREEN if hv >= 0 else DN
    head_dot(cr, xs[-1], ys[-1], col)
    # chips: key events stay pinned, lot additions show one at a time near the head
    adds = [e for e in EVENTS if e[2] == "add" and e[0] <= head]
    for (te, txt, kind, n) in EVENTS:
        if te > head or txt.startswith(("RE-ENTRY", "RESHAPE", "EXIT")): continue
        if kind == "add" and (not adds or te != adds[-1][0] or head - te > 25 * 60 or pb > 0.3): continue
        age = head - te
        al = ease(seg(age, 0, 90)) * (0.95 if kind == "key" else (1 - ease(seg(age, 18 * 60, 25 * 60))))
        if kind == "key": al *= lerp(1.0, 0.85, pb)
        vx = float(np.interp(te, SX_T, SX_V)); px, py = box.X(te), box.Y(vx)
        if px < CH["px0"] - 100 or px > W: continue
        above = (txt.startswith("ENTRY")) or py > (CH["py0"] + CH["py1"]) / 2 - 200
        cr.set_source_rgba(1, 1, 1, 0.35 * al); cr.set_line_width(2); cr.move_to(px, py); cr.line_to(px, py + (-110 if above else 110)); cr.stroke()
        cr.set_source_rgba(1, 1, 1, 0.9 * al); cr.arc(px, py, 9, 0, 2 * math.pi); cr.fill()
        chip(tc, txt, px, py + (-130 if above else 175), 42 if kind == "key" else 40, al, accent=(GREEN if "EXIT" in txt else CYAN if kind == "key" else AMBER), anchor="c")
    # the low: slow-motion moment
    if head >= SX_LOW_T and pb < 0.5:
        la = ease(seg(head - SX_LOW_T, 0, 60)) * (1 - ease(seg(head - SX_LOW_T, 40 * 60, 60 * 60)))
        px, py = box.X(SX_LOW_T), box.Y(SX_LOW)
        head_dot(cr, px, py, DN, 1.3 * la + 0.01)
        chip(tc, f"LOW  {inr(SX_LOW)}", px + 60, py + 120, 42, la, accent=DN)
    # risk caption while scaling in
    # owner's voice: scaling in, risk unchanged (lots and stop straight from the logs)
    first_n, max_n = int(LOT_N[0]), int(LOT_N.max())
    t54 = float(LOT_T[np.argmax(LOT_N >= max_n)])                   # when the book reached its max lots (10:04)
    r0 = ease(seg(head, at("09:18:30"), at("09:19:30"))) * (1 - ease(seg(head, at("09:26"), at("09:27"))))
    r1 = ease(seg(head, at("09:27:30"), at("09:29"))) * (1 - ease(seg(head, at("09:49"), at("09:51"))))
    r2 = ease(seg(head, at("09:51"), at("09:52"))) * (1 - ease(seg(head, t54 - 120, t54)))
    r3 = ease(seg(head, t54, t54 + 60)) * (1 - ease(seg(head, at("10:24"), at("10:30"))))
    if r0 > 0.01: subtitle(tc, "Expiry day. I sold Sensex straddles at the open.", r0)
    if r1 > 0.01: subtitle(tc, "The market went against me. I kept adding, step by step.", r1)
    if r2 > 0.01: subtitle(tc, "But my risk management stayed intact.", r2)
    if r3 > 0.01: subtitle(tc, f"Even at {max_n} lots, the risk stayed exactly where I set it.", r3)
    ff = ease(seg(head, FLAT[0], FLAT[0] + 120)) * (1 - ease(seg(head, FLAT[1] - 120, FLAT[1])))
    if ff > 0.01:
        text(tc, "▶▶  1H 32M FLAT", W / 2, H - BAR - 70, 48, (1, 1, 1, 0.85 * ff), spacing=8, anchor="c")
    # mini Sensex index line (whole day, drawn up to the head)
    ma = ease(seg(t, 0.6, 1.4))
    ib = Box(SX_T[0], SX_T[-1], float(SX_IDX.min()) - 40, float(SX_IDX.max()) + 40, MINI["px0"], MINI["px1"], MINI["py0"] + 40, MINI["py1"])
    plate(cr, MINI["px0"] - 30, MINI["py0"] - 10, MINI["px1"] + 30, MINI["py1"] + 24, 18, (0.06, 0.09, 0.12, 0.85 * ma))
    draw_line(cr, ib.X(SX_T[:k]), ib.Y(SX_IDX[:k]), CYAN, 4, 0.9 * ma)
    cr.set_source_rgba(*hexc(CYAN, ma)); cr.arc(float(ib.X(SX_T[k - 1])), float(ib.Y(SX_IDX[k - 1])), 9, 0, 2 * math.pi); cr.fill()
    # (mini label removed: header already says SENSEX)  text(tc, "SENSEX", MINI["px0"], MINI["py1"] + 6, 28, (1, 1, 1, 0.65 * ma), spacing=5)
    hx_i = float(ib.X(SX_T[k - 1])); text(tc, f"{SX_IDX[k - 1]:,.0f}", min(hx_i + 22, MINI["px1"] - 150), float(ib.Y(SX_IDX[k - 1])) - 16, 36, (0.75, 0.92, 0.97, 0.95 * ma), spacing=2)
    # header, odometer, clock
    ca = ease(seg(t, 0.3, 1.2))
    header(tc, ca, "SENSEX", "")
    odometer(tc, hv, W - 300, BAR + 170, 112, (1, 1, 1, ca) if hv >= 0 else (1, 0.62, 0.66, ca))
    text(tc, clock(head) + "  IST", W - 300, BAR + 245, 40, (1, 1, 1, 0.65 * ca), spacing=4, anchor="r")
    fade = ease(seg(t, 0, 0.5)) * (1 - ease(seg(t, dur - 0.5, dur)))
    return s, ts, fade

# ------------------------------------------------------------------ scene: premium down, profit up
def premium_vs_profit(t, dur):
    s, cr, ts, tc = new_surfaces(); background(cr, warm=0.3)
    draw_end = dur - 2.9
    head = PR_MAP(ease(seg(t, 0.4, draw_end)))
    x0, x1 = SX_T[0] - 300, SX_T[-1] + 600
    top = Box(x0, x1, 0, 560, 300, W - 470, BAR + 250, H / 2 - 90)
    bot = Box(x0, x1, SX_V.min() - 4000, SX_V.max() + 6000, 300, W - 470, H / 2 + 60, H - BAR - 260)
    cr.rectangle(0, BAR, W, H - 2 * BAR); cr.clip()
    ka = max(2, int(np.searchsorted(AT_T, head)))
    draw_line(cr, top.X(AT_T[:ka]), top.Y(AT_V[:ka]), "#ffd7a0", 6, 0.95)
    head_dot(cr, float(top.X(AT_T[ka - 1])), float(top.Y(AT_V[ka - 1])), GOLD, 0.9)
    k = max(2, int(np.searchsorted(SX_T, head)))
    dashed_h(cr, bot, 0, "#ffffff", 0.14, 2, (8, 12))
    xs, ys = signed_area_line(cr, bot, SX_T[:k].astype(float), SX_V[:k], width=5)
    if head > FLAT[0] + 600:
        fx = (bot.X(FLAT[0]) + bot.X(min(head, FLAT[1]))) / 2
        text(tc, "NO POSITION", fx, bot.Y(float(np.interp(FLAT[0], SX_T, SX_V))) - 28, 32, (1, 1, 1, 0.55), spacing=5, anchor="c")
    head_dot(cr, xs[-1], ys[-1], GREEN if SX_V[k - 1] >= 0 else DN, 0.9)
    # 09:53 marker on both
    if head >= SX_LOW_T:
        ma = ease(seg(head - SX_LOW_T, 0, 300))
        mx = top.X(SX_LOW_T)
        cr.set_source_rgba(1, 1, 1, 0.35 * ma); cr.set_line_width(2); cr.set_dash([10, 10])
        cr.move_to(mx, top.py0); cr.line_to(mx, bot.py1); cr.stroke(); cr.set_dash([])
        for b, v, c in ((top, ATM_LOW, GOLD), (bot, SX_LOW, DN)):
            cr.set_source_rgba(*hexc(c, ma)); cr.arc(mx, b.Y(v), 12, 0, 2 * math.pi); cr.fill()
    la = ease(seg(t, 0.5, 1.3))
    text(tc, "ATM CE + PE PREMIUM", 300, top.py0 - 30, 38, (1, 0.86, 0.66, 0.85 * la), spacing=6)
    text(tc, "MTM", 300, bot.py0 - 22, 38, (0.7, 1, 0.82, 0.85 * la), spacing=6)
    text(tc, f"₹{AT_V[ka - 1]:,.0f}", float(top.X(AT_T[ka - 1])) + 40, float(top.Y(AT_V[ka - 1])) - 34, 44, (1, 0.9, 0.75, 0.95), spacing=2)
    chip(tc, inr(SX_V[k - 1]), xs[-1] + 40, ys[-1] + 16, 42, 0.95, accent=GREEN if SX_V[k - 1] >= 0 else DN)
    def tw(hhmm):                                    # scene time when the head reaches a market time
        lo_, hi_ = 0.0, 1.0
        for _ in range(30):
            mid = (lo_ + hi_) / 2
            if PR_MAP(mid) < at(hhmm): lo_ = mid
            else: hi_ = mid
        u = lo_; a_, b_ = 0.4, draw_end                 # invert ease(seg(t, 0.4, draw_end)) by bisection on t
        tl, th = a_, b_
        for _ in range(30):
            tm = (tl + th) / 2
            if ease(seg(tm, a_, b_)) < u: tl = tm
            else: th = tm
        return tl
    lines = [(tw("09:53"), tw("12:30"), f"09:53   ·   SENSEX −{SX_OPEN_IDX - SX_LOW_IDX:,.0f} PTS   ·   ATM PREMIUM ₹{ATM_LOW:,.0f}"),
             (tw("15:20"), draw_end + 0.5, f"EXPIRY AFTERNOON   ·   PREMIUM ₹{ATM_LOW:,.0f} → ₹{ATM_END:,.0f}"),
             (draw_end + 0.7, dur, "SOLD PREMIUM MELTS   ·   PROFIT GROWS")]
    for a, b, txt in lines:
        al = ease(seg(t, a, a + 0.5)) * (1 - ease(seg(t, b - 0.4, b)) if b < dur else 1)
        if al > 0.01: text(tc, txt, W / 2, H - BAR - 90, 54, (1, 1, 1, 0.96 * al), spacing=6, anchor="c")
    fade = ease(seg(t, 0, 0.5)) * (1 - ease(seg(t, dur - 0.5, dur)))
    return s, ts, fade

# ------------------------------------------------------------------ scene: Crude MTM
CR_MAP = time_map(CR_T, lambda x: 1.0)
CR_ENV = smooth_envelope(CR_T, CR_V, 45 * 60)
def crude_mtm(t, dur):
    s, cr, ts, tc = new_surfaces(); background(cr, warm=0.8)
    draw_end = dur - 2.3
    head = CR_MAP(ease(seg(t, 0.5, draw_end)))
    k = max(2, int(np.searchsorted(CR_T, head)))
    tt, vv = CR_T[:k], CR_V[:k]
    pb = ease(seg(t, draw_end - 0.7, draw_end + 1.0))
    win = 60 * 60; fx1 = head + win * 0.24; fx0 = fx1 - win
    if fx0 < CR_T[0] - 300: fx0, fx1 = CR_T[0] - 300, CR_T[0] - 300 + win
    x0, x1 = lerp(fx0, CR_T[0] - 300, pb), lerp(fx1, CR_T[-1] + 400, pb)
    lo = float(np.interp(head, CR_ENV[0], CR_ENV[1])); hi = float(np.interp(head, CR_ENV[0], CR_ENV[2]))
    span = max(hi - lo, 6000)
    y0 = lerp(min(lo - span * 0.3, -2500), CR_V.min() - 3000, pb); y1 = lerp(max(hi + span * 0.45, 4000), CR_V.max() + 5000, pb)
    box = Box(x0, x1, y0, y1, CH["px0"], CH["px1"], BAR + 400, H - BAR - 260)
    cr.rectangle(0, BAR, W, H - 2 * BAR); cr.clip()
    xs, ys = signed_area_line(cr, box, tt.astype(float), vv, up_col=GOLD)
    dashed_h(cr, box, 0, "#ffffff", 0.40, 3, (10, 12))
    hv = vv[-1]; head_dot(cr, xs[-1], ys[-1], GOLD if hv >= 0 else DN)
    ca = ease(seg(t, 0.3, 1.2))
    header(tc, ca, "CRUDE OIL", "")
    odometer(tc, hv, W - 300, BAR + 170, 112, (1, 1, 1, ca) if hv >= 0 else (1, 0.62, 0.66, ca))
    text(tc, clock(head) + "  IST", W - 300, BAR + 245, 40, (1, 1, 1, 0.65 * ca), spacing=4, anchor="r")
    fa = ease(seg(t, draw_end + 0.3, draw_end + 1.2))
    if fa > 0:
        chip(tc, f"EXIT  ·  {inr(CR_FINAL)}", xs[-1], ys[-1] - 120, 46, fa, accent=GOLD, anchor="r")
    fade = ease(seg(t, 0, 0.5)) * (1 - ease(seg(t, dur - 0.5, dur)))
    return s, ts, fade

# Kotak Neo positions screen, 3-Dec, captured 21:4x IST after the day: Profit/Loss +37,461 (realised +38,897, unrealised -1,436)
KOTAK_TOTAL = 37461
kotak_panel = broker_panel_scene(os.path.join(HERE, "kotak", "header.png"), os.path.join(HERE, "kotak", "body.png"),
                                 "POSITIONS   ·   3 DEC", pnl_xy=(330, 116), view=560, ps=1.85, hold=1.8)
end_card = end_card_scene(KOTAK_TOTAL, "SENSEX  +  CRUDE   ·   3 DEC 2026")
SCENES = [("opener", opener, 2.8), ("sensex", sensex_mtm, 27.0), ("premium", premium_vs_profit, 8.5), ("crude", crude_mtm, 7.5),
          ("kotak", kotak_panel, 9.2), ("end", end_card, 3.8)]
