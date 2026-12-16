"""Daily live P&L reel — same charcoal/gold 'report' look as the 9:20 Straddle reel (safe-zone layout).
Reads results/mtm_curves_{YYYYMMDD}.csv (5-s grid: kotak, kite, total — real live MTM, before charges).
Shows result only: no strikes, entries or strategy names.
Usage: python make_pnl_reel.py 20261207 [--scale 2] [--preview]"""
import sys, os, functools
sys.stdout.reconfigure(encoding="utf-8")
import numpy as np, pandas as pd
from PIL import Image, ImageDraw, ImageFont, ImageFilter
import imageio_ffmpeg

HERE = os.path.dirname(os.path.abspath(__file__))
DAY = sys.argv[1]
SC = float(sys.argv[sys.argv.index("--scale") + 1]) if "--scale" in sys.argv else 1.0
W, H, FPS = int(1080 * SC), int(1920 * SC), 60
SAFE_S = 0.87
OUT = os.path.join(HERE, "results", f"reel_pnl_{DAY}{'_crude' if '--crude' in sys.argv else ''}_{W}x{H}_60fps.mp4")
if "--out" in sys.argv: OUT = os.path.abspath(sys.argv[sys.argv.index("--out") + 1])
PREV = os.path.join(HERE, "results", f"preview_{DAY}{'_crude' if '--crude' in sys.argv else ''}"); os.makedirs(PREV, exist_ok=True)
def P(v): return int(round(v * SC))

BG0, BG1 = (9, 10, 12), (18, 19, 23)
WHITE = (234, 234, 228); GREY = (126, 129, 136); DIM = (46, 48, 54); LINE = (38, 40, 46); CARD = (19, 20, 24)
GREEN = (84, 190, 138); RED = (214, 96, 96); GOLD = (204, 170, 98); BLUE = (110, 160, 220)
FD = "C:/Windows/Fonts/"
L = 90

@functools.lru_cache(maxsize=None)
def bahn(size, style="SemiBold SemiCondensed"):
    f = ImageFont.truetype(FD + "bahnschrift.ttf", max(1, P(size))); f.set_variation_by_name(style); return f

@functools.lru_cache(maxsize=None)
def segoe(size, bold=False):
    return ImageFont.truetype(FD + ("segoeuisl.ttf" if not bold else "segoeuib.ttf"), max(1, P(size)))

# ------------------------------------------------------------------ data
df = pd.read_csv(os.path.join(HERE, "results", f"mtm_curves_{DAY}.csv"), index_col=0, parse_dates=True)
m = df.resample("1min").last()                       # 1-min points for drawing
import json as _j0
_tf0 = os.path.join(HERE, "results", f"texts_{DAY}.json")
_kf = _j0.load(open(_tf0, encoding="utf-8")).get("kotak_final") if os.path.exists(_tf0) else None
if _kf is not None:   # book flat at end: replace the flat tail of the strategy MTM with the broker's realised P&L
    _k = m.kotak.values; _last = int(np.nonzero(np.abs(np.diff(_k)) > 1e-6)[0][-1]) + 1
    m.loc[m.index[_last:], "kotak"] = float(_kf); m["total"] = m.kotak + m.kite
DT = m.index[0]
DATE_TXT = f"{DT:%A}, {DT.day} {DT:%b %Y}"
KO, KI, TO = m.kotak.values, m.kite.values, m.total.values
T_MIN = np.array([(t.hour * 60 + t.minute) for t in m.index], float)

def rs(n, sign=True):
    s = f"₹{abs(n):,.0f}"
    return (("+" if n > 0 else "-" if n < 0 else "") if sign else ("-" if n < 0 else "")) + s

def at(series, hhmm):
    h, mm = map(int, hhmm.split(":")); return float(series[np.searchsorted(T_MIN, h * 60 + mm)])

CRUDE = "--crude" in sys.argv
import json as _json
_tf = os.path.join(HERE, "results", f"texts_{DAY}.json")
TX = _json.load(open(_tf, encoding="utf-8")) if os.path.exists(_tf) else {}
def tx(k, default): return TX.get(k, default)
A1, A2 = tx("a1", "ACCOUNT 1  ·  KOTAK"), tx("a2", "ACCOUNT 2  ·  KITE")
if CRUDE:
    cr = pd.read_csv(os.path.join(HERE, "results", f"mtm_crude_{DAY}.csv"), index_col=0, parse_dates=True).crude.resample("1min").last().ffill()
    full_idx = cr.index.union(m.index)
    FULL = (m.total.reindex(full_idx).ffill().fillna(0) + cr.reindex(full_idx).ffill().fillna(0))
    CR, FU = cr.values, FULL.values
    KC = (m.kotak.reindex(full_idx).ffill().fillna(0) + cr.reindex(full_idx).ffill().fillna(0)).values
    T_CR = np.array([(t.hour * 60 + t.minute) for t in cr.index], float)
    T_FU = np.array([(t.hour * 60 + t.minute) for t in full_idx], float)
    CR_END = f"{cr.index[-1]:%H:%M}"
    print(f"kotak+crude {KC[-1]:.0f}  crude {CR[-1]:.0f} (peak {CR.max():.0f}, low {CR.min():.0f}) to {CR_END}  full-day {FU[-1]:.0f}")
FINAL = float(FU[-1]) if CRUDE else float(TO[-1])
print(f"{DATE_TXT}  kotak {KO[-1]:.0f} (peak {KO.max():.0f})  kite {KI[-1]:.0f} (peak {KI.max():.0f})  total {TO[-1]:.0f} (peak {TO.max():.0f}, low {TO.min():.0f})")

# ------------------------------------------------------------------ helpers
def clamp(x): return min(max(x, 0.0), 1.0)
def eo(x): x = clamp(x); return 1 - (1 - x) ** 3
def mix(c, a, base=BG0): return tuple(int(base[i] + (c[i] - base[i]) * clamp(a)) for i in range(3))

def make_bg():
    y = np.linspace(0, 1, H)[:, None]
    arr = np.zeros((H, W, 3), np.float32)
    for i in range(3): arr[:, :, i] = BG1[i] * (1 - y) + BG0[i] * y
    yy, xx = np.mgrid[0:H, 0:W]
    arr *= (1 - 0.30 * (((xx - W / 2) / (W / 2)) ** 2 + ((yy - H / 2) / (H / 2)) ** 2) / 2)[:, :, None]
    img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8)); d = ImageDraw.Draw(img)
    for x in range(0, W, P(60)): d.line((x, 0, x, H), fill=(15, 16, 19), width=1)
    for yv in range(0, H, P(60)): d.line((0, yv, W, yv), fill=(15, 16, 19), width=1)
    return img
BG_IMG = make_bg()

def text(d, xy, s, f, col, a=1.0, anchor="la"):
    if a > 0.01: d.text((P(xy[0]), P(xy[1])), s, font=f, fill=mix(col, a), anchor=anchor)

def tracked(d, x, y, s, f, col, a=1.0, track=6):
    if a <= 0.01: return
    cx = x
    for ch in s:
        d.text((P(cx), P(y)), ch, font=f, fill=mix(col, a)); cx += d.textlength(ch, font=f) / SC + track

def rise(d, x, y, s, f, col, lt, t0, dur=0.5, anchor="la", dist=24):
    k = eo((lt - t0) / dur); text(d, (x, y + dist * (1 - k)), s, f, col, k, anchor)

def header(d, lt, label, title, sub=None):
    k = eo(lt / 0.5)
    d.line((P(L), P(236), P(L + 70 * k), P(236)), fill=GOLD, width=P(4))
    tracked(d, L, 256, label, bahn(26, "SemiBold"), GOLD, k)
    rise(d, L, 300, title, bahn(74), WHITE, lt, 0.1)
    if sub: rise(d, L, 392, sub, segoe(34), GREY, lt, 0.25)

def glow_line(img, pts, col, width, dot=True):
    if len(pts) < 2: return
    pts = [(P(x), P(y)) for x, y in pts]
    lay = Image.new("RGB", img.size, (0, 0, 0)); ImageDraw.Draw(lay).line(pts, fill=tuple(int(c * 0.35) for c in col), width=P(width * 3), joint="curve")
    lay = lay.filter(ImageFilter.GaussianBlur(P(10)))
    img.paste(Image.fromarray(np.minimum(np.asarray(img, np.int16) + np.asarray(lay, np.int16), 255).astype(np.uint8)))
    d = ImageDraw.Draw(img); d.line(pts, fill=col, width=P(width), joint="curve")
    if dot:
        x, y = pts[-1]; rr = P(8); d.ellipse((x - rr, y - rr, x + rr, y + rr), fill=WHITE)

BOX = (L, 500, 1080 - L, 890)
def xy(vals, lo, hi, n=None):
    x0, y0, x1, y1 = BOX; n = len(vals) if n is None else n
    xs = x0 + (x1 - x0) * np.arange(len(vals)) / (len(vals) - 1)
    ys = y1 - (y1 - y0) * (np.asarray(vals) - lo) / (hi - lo)
    return [(xs[i], ys[i]) for i in range(n)]

def axes(d, lo, hi, a=1.0, tm=None, labs=("09:15", "11:00", "13:00", "15:29")):
    tm = T_MIN if tm is None else tm
    x0, y0, x1, y1 = BOX
    zy = y1 - (y1 - y0) * (0 - lo) / (hi - lo)
    for x in range(x0, x1, 22): d.line((P(x), P(zy), P(x + 10), P(zy)), fill=DIM, width=P(2))
    text(d, (x1, zy - 34), "₹0", segoe(26), GREY, a, "ra")
    for j, lab in enumerate(labs):
        h, mm = map(int, lab.split(":")); i = np.searchsorted(tm, h * 60 + mm)
        x = x0 + (x1 - x0) * min(i, len(tm) - 1) / (len(tm) - 1)
        text(d, (x, y1 + 12), lab, segoe(24), GREY, a, "ra" if j == len(labs) - 1 else "la" if j == 0 else "ma")

def stat_row(d, lt, t0, items, y0=1120):
    for i, (lab, val, c) in enumerate(items):
        a = eo((lt - t0 - i * 0.12) / 0.4)
        x0 = L + i * 303
        d.rectangle((P(x0), P(y0), P(x0 + 290), P(y0 + 138)), fill=mix(CARD, a), outline=mix(LINE, a), width=P(1))
        tracked(d, x0 + 22, y0 + 22, lab.upper(), bahn(22, "SemiBold"), GREY, a, track=3)
        text(d, (x0 + 22, y0 + 58 + 10 * (1 - a)), val, bahn(48, "Bold SemiCondensed"), c, a)

def footer(d):
    d.line((P(L), P(1478), P(1080 - L), P(1478)), fill=LINE, width=P(1))
    text(d, (L, 1494), (f"Live trades · NIFTY & Crude oil options · {DT.day} {DT:%b %Y}" if CRUDE else f"Live trades · NIFTY options · {DT.day} {DT:%b %Y} · 09:15 – 15:29 IST"), segoe(26), GREY)
    text(d, (L, 1530), "MTM before charges", segoe(26), GREY)

# ------------------------------------------------------------------ scenes
LO = min(0, KO.min(), KI.min(), TO.min()) * 1.15 - 1500; HI = max(KO.max(), KI.max(), TO.max()) * 1.08

def sc_hook(img, d, lt, dur):
    # the result is on screen from frame 1
    d.line((P(L), P(595), P(L + 120), P(595)), fill=GOLD, width=P(4))
    text(d, (L, 630), DATE_TXT, segoe(48, True), WHITE)
    text(d, (L, 712), "Today's P&L", bahn(84), WHITE)
    text(d, (L, 810), rs(FINAL), bahn(190, "Bold SemiCondensed"), GREEN if FINAL >= 0 else RED)
    rise(d, L, 1062, "2 accounts  ·  NIFTY + Crude  ·  live" if CRUDE else "2 accounts  ·  NIFTY  ·  live", segoe(44), WHITE, lt, 0.5)
    rise(d, L, 1127, f"NIFTY 09:15 → 15:29  ·  Crude till {CR_END}" if CRUDE else "NIFTY options  ·  09:15 → 15:29", segoe(36), GREY, lt, 0.8)

def sc_play(img, d, lt, dur):
    header(d, lt, "HOW THE DAY WENT", "What I did today")
    rows = [("09:15", "Deployed straddles & strangles", "NIFTY weekly options · 2 accounts"),
            (f"{m.index[int(np.argmax(KO))]:%H:%M}", "Booked the morning run", f"{rs(KO.max())} peak on account 1"),
            ("All day", "Adjusted as NIFTY moved", "rolled strikes, kept both sides balanced"),
            ("15:29", "NIFTY book closed", "nothing carried overnight")]
    if CRUDE: rows.append(("Evening", "Sold crude oil options", f"MCX · all closed by {CR_END}"))
    rows = [tuple(r) for r in tx("rows", rows)]
    gap = 190 if CRUDE else 215
    for i, (key, line, sub) in enumerate(rows):
        a = eo((lt - 0.5 - i * 0.5) / 0.5)
        y = 470 + i * gap
        d.line((P(L), P(y), P(L + 900 * a), P(y)), fill=LINE, width=P(1))
        text(d, (L, y + 36 + 16 * (1 - a)), key, bahn(56, "Bold SemiCondensed"), GOLD, a)
        text(d, (L + 280, y + 36 + 16 * (1 - a)), line, segoe(36, True), WHITE, a)
        text(d, (L + 280, y + 92 + 16 * (1 - a)), sub, segoe(29), GREY, a)

def curve_scene(img, d, lt, label, title, sub, vals, col, stats, verdict, ghosts=(), lo=None, hi=None, tm=None, labs=("09:15", "11:00", "13:00", "15:29")):
    lo = LO if lo is None else lo; hi = HI if hi is None else hi
    header(d, lt, label, title, sub)
    axes(d, lo, hi, eo(lt / 0.5), tm, labs)
    for g, gc in ghosts:
        d.line([(P(x), P(y)) for x, y in xy(g, lo, hi)], fill=gc, width=P(3), joint="curve")
    frac = eo((lt - 0.4) / 3.0); n = max(2, int(1 + (len(vals) - 1) * frac))
    if lt > 0.4: glow_line(img, xy(vals, lo, hi, n), col, 5)
    d = ImageDraw.Draw(img); a = eo((lt - 0.4) / 0.4); v = float(vals[n - 1])
    tracked(d, L, 972, "MTM  ·  " + ("CLOSE" if frac >= 0.999 else "LIVE"), bahn(24, "SemiBold"), GREY, a, track=4)
    text(d, (L, 1000), rs(v), bahn(96, "Bold SemiCondensed"), GREEN if v >= 0 else RED, a)
    stat_row(d, lt, 3.4, stats)
    rise(d, L, 1300, verdict, segoe(34, True), GOLD, lt, 4.2, dist=12)

def sc_kotak(img, d, lt, dur):
    pk_i = int(np.argmax(KO)); pk_t = m.index[pk_i]
    curve_scene(img, d, lt, A1, tx("kotak_title", "The morning run"), "NIFTY options · live MTM",
                KO, GOLD, [("Peak", rs(KO.max()), GREEN), ("Peak at", f"{pk_t:%H:%M}", WHITE), ("Close", rs(KO[-1]), GREEN if KO[-1] >= 0 else RED)],
                tx("kotak_verdict", "Booked the morning. Afternoon gave some back."))

def sc_kite(img, d, lt, dur):
    pk_i = int(np.argmax(KI)); pk_t = m.index[pk_i]
    curve_scene(img, d, lt, A2, tx("kite_title", "Slow and steady"), "NIFTY options · live MTM",
                KI, BLUE, [("Low", rs(KI.min()), RED if KI.min() < 0 else WHITE), ("Peak", rs(KI.max()), GREEN), ("Close", rs(KI[-1]), GREEN if KI[-1] >= 0 else RED)],
                tx("kite_verdict", "Built up all day. Gave some back near close."), ghosts=[(KO, DIM)])

def _prep_shot(path, blur, cover=()):
    s = Image.open(path).convert("RGB")
    dd = ImageDraw.Draw(s)
    for box, px in cover: dd.rectangle(box, fill=s.getpixel(px))                                  # hide mouse cursor
    for box in blur: s.paste(s.crop(box).filter(ImageFilter.GaussianBlur(14)), box[:2])           # strikes + LTP -> blurred
    return s
def _shot(name, **kw):
    f = os.path.join(HERE, "results", f"{name}_positions_{DAY}.png")
    return _prep_shot(f, **kw) if os.path.exists(f) else None
SHOT = _shot("kite", blur=[], cover=[tuple(map(tuple, c)) for c in TX.get("kite_cover", [((672, 322, 716, 368), (660, 345))])])
KSHOT = _shot("kotak", blur=[])
KOTAK_BROKER = TX.get("kotak_broker", 27117)   # Kotak Neo positions page, realised P&L for 7-Dec (NIFTY + crude)

def proof_scene(img, d, lt, shot, label, sub, hbox, value, line1, line2):
    """Broker screen: fade in, smooth scroll top->bottom, then zoom into the P&L total (hbox, in screenshot px)."""
    header(d, lt, label, "The broker screen", sub)
    sw = 900; W0, H0 = shot.size; k = sw / W0; sh = int(H0 * k); y0 = 520
    win = min(int(sh * 0.70), 430) if sh > 430 else sh                                           # visible window (reel units)
    if lt > 0.3:
        fa = eo((lt - 0.3) / 0.4)
        off = (sh - win) * (0.5 - 0.5 * np.cos(np.pi * clamp((lt - 0.7) / 2.8)))                 # smooth ease-in-out scroll
        r0 = np.array([0, off / k, W0, (off + win) / k])                                        # current view, screenshot px
        hx0, hy0, hx1, hy1 = hbox; cx, cy = (hx0 + hx1) / 2, (hy0 + hy1) / 2
        zw = max((hx1 - hx0) * 1.6, W0 * 0.34); zh = zw * win / sw                               # target view keeps window aspect
        cx = min(max(cx, zw / 2), W0 - zw / 2); cy = min(max(cy, zh / 2), H0 - zh / 2)
        r1 = np.array([cx - zw / 2, cy - zh / 2, cx + zw / 2, cy + zh / 2])
        z = eo((lt - 3.7) / 1.0); r = r0 + (r1 - r0) * z
        crop = shot.crop(tuple(int(round(v)) for v in r)).resize((P(sw), P(win)), Image.LANCZOS)
        if fa < 1: crop = Image.blend(Image.new("RGB", crop.size, BG0), crop, fa)
        img.paste(crop, (P(L), P(y0)))
        d = ImageDraw.Draw(img)
        d.rectangle((P(L) - 1, P(y0) - 1, P(L + sw), P(y0 + win)), outline=mix(GOLD if z > 0.5 else LINE, fa), width=P(2 if z > 0.5 else 1))
    a = eo((lt - 4.5) / 0.4)
    tracked(d, L, 972, "TOTAL P&L  ·  BROKER", bahn(24, "SemiBold"), GREY, a, track=4)
    text(d, (L, 1000), rs(value), bahn(96, "Bold SemiCondensed"), GREEN if value >= 0 else RED, a)
    rise(d, L, 1140, line1, segoe(34, True), GOLD, lt, 4.9, dist=12)
    rise(d, L, 1190, line2, segoe(30), GREY, lt, 5.1, dist=12)

def sc_proof(img, d, lt, dur):
    proof_scene(img, d, lt, SHOT, A2, f"Positions · {DT.day} {DT:%b} · all closed",
                tuple(TX.get("kite_hbox", (860, 525, 1205, 578))), KI[-1], tx("kite_proof_line", "Same number as the curve."), "")

def sc_kproof(img, d, lt, dur):
    proof_scene(img, d, lt, KSHOT, A1, f"NIFTY + crude · {DT.day} {DT:%b} · all closed",
                tuple(TX.get("kotak_hbox", (14, 24, 230, 92))), KOTAK_BROKER, tx("kotak_proof_line", "Both markets, one account."), "")

def sc_total(img, d, lt, dur):
    curve_scene(img, d, lt, "BOTH ACCOUNTS  ·  COMBINED", "NIFTY total" if CRUDE else "Final MTM curve", "Account 1 + Account 2 · till 15:29",
                TO, GREEN, [("Lowest", rs(TO.min()), RED if TO.min() < 0 else WHITE), ("Best", rs(TO.max()), GREEN), ("Close", rs(TO[-1]), GREEN if TO[-1] >= 0 else RED)],
                tx("total_verdict", "Then crude took over." if CRUDE else "Green day. Back tomorrow."), ghosts=[(KO, mix(GOLD, 0.35)), (KI, mix(BLUE, 0.35))])

def sc_close(img, d, lt, dur):
    k = eo(lt / 0.5); d.line((P(L), P(620), P(L + 70 * k), P(620)), fill=GOLD, width=P(4))
    tracked(d, L, 642, f"{DT:%a}  ·  {DT.day} {DT:%b}".upper(), bahn(30, "SemiBold"), GOLD, k)
    rise(d, L, 700, "Day closed at", bahn(80), WHITE, lt, 0.1)
    rise(d, L, 800, rs(FINAL), bahn(170, "Bold SemiCondensed"), GREEN if FINAL >= 0 else RED, lt, 0.4)

def sc_crude(img, d, lt, dur):
    lo = min(0, CR.min()) * 1.15 - 1500; hi = max(CR.max(), 1) * 1.10
    labs = tuple(tx("crude_labs", ("09:00", "13:00", "17:00"))) + (CR_END,)
    curve_scene(img, d, lt, A1, tx("crude_title", "Crude oil, all session"), f"Crude oil options · live MTM · till {CR_END}",
                CR, GOLD, [("Low", rs(CR.min()), RED if CR.min() < 0 else WHITE), ("Peak", rs(CR.max()), GREEN), ("Close", rs(CR[-1]), GREEN if CR[-1] >= 0 else RED)],
                tx("crude_verdict", "The second market of the day."), lo=lo, hi=hi, tm=T_CR, labs=labs)

def sc_crude_why(img, d, lt, dur):
    """Zoom on the last part of the crude session with numbered event markers (TX['why'])."""
    W_ = TX["why"]
    cr5 = pd.read_csv(os.path.join(HERE, "results", f"mtm_crude_{DAY}.csv"), index_col=0, parse_dates=True).crude
    z = cr5[f"{DT:%Y-%m-%d} {W_['from']}":].resample("10s").last().ffill()
    tz = np.array([(t.hour * 60 + t.minute + t.second / 60) for t in z.index], float); vals = z.values
    lo = min(0, vals.min()) * 1.2 - 1500; hi = vals.max() * 1.12
    header(d, lt, A1 + "  ·  CRUDE", W_["title"], W_["sub"])
    axes(d, lo, hi, eo(lt / 0.5), tz, tuple(W_["labs"]))
    frac = eo((lt - 0.4) / 3.0); n = max(2, int(1 + (len(vals) - 1) * frac))
    if lt > 0.4: glow_line(img, xy(vals, lo, hi, n), GOLD, 5)
    d = ImageDraw.Draw(img); pts = xy(vals, lo, hi)
    for j, ev in enumerate(W_["events"]):
        hm = [int(x) for x in (ev[4] if len(ev) > 4 else ev[0]).split(":")] + [0]; i = min(int(np.searchsorted(tz, hm[0] * 60 + hm[1] + hm[2] / 60)), len(vals) - 1)
        a = eo((lt - 0.4 - 3.0 * i / len(vals)) / 0.3) if i < n else 0
        x, y = pts[i]; r = 20
        col = GREEN if ev[3] == "g" else RED if ev[3] == "r" else WHITE
        d.ellipse((P(x - r), P(y - r), P(x + r), P(y + r)), fill=mix(BG0, a), outline=mix(col, a), width=P(3))
        text(d, (x, y + 1), str(j + 1), bahn(26, "Bold SemiCondensed"), col, a, "mm")
        ra = eo((lt - 1.2 - j * 0.7) / 0.4); yy = 975 + j * 74
        d.ellipse((P(L), P(yy + 4), P(L + 36), P(yy + 40)), outline=mix(col, ra), width=P(2))
        text(d, (L + 18, yy + 23), str(j + 1), bahn(22, "Bold SemiCondensed"), col, ra, "mm")
        text(d, (L + 56, yy), ev[0], bahn(40, "Bold SemiCondensed"), GOLD, ra)
        text(d, (L + 170, yy + 4), ev[1], segoe(32, True), WHITE, ra)
        text(d, (1080 - L, yy + 4), ev[2], bahn(40, "Bold SemiCondensed"), col, ra, "ra")
    rise(d, L, 1290, W_["verdict"], segoe(34, True), GOLD, lt, 4.6, dist=12)
    rise(d, L, 1340, W_["verdict2"], segoe(30), GREY, lt, 5.0, dist=12)

def sc_kcomb(img, d, lt, dur):
    lo = min(0, KC.min()) * 1.15 - 1500; hi = KC.max() * 1.08
    curve_scene(img, d, lt, A1 + "  ·  COMBINED", tx("kcomb_title", "One account, two markets"), f"NIFTY + Crude · till {CR_END}",
                KC, GOLD, [("Lowest", rs(KC.min()), RED if KC.min() < 0 else WHITE), ("Best", rs(KC.max()), GREEN), ("Close", rs(KC[-1]), GREEN if KC[-1] >= 0 else RED)],
                tx("kcomb_verdict", "NIFTY in the day, crude in the evening."), lo=lo, hi=hi, tm=T_FU, labs=("09:00", "13:00", "17:00", CR_END))

def sc_full(img, d, lt, dur):
    lo = min(0, FU.min()) * 1.15 - 1500; hi = FU.max() * 1.08
    labs = ("09:00", "13:00", "17:00", CR_END)
    curve_scene(img, d, lt, "WHOLE DAY  ·  COMBINED", "Final MTM curve", f"NIFTY (both accounts) + Crude · till {CR_END}",
                FU, GREEN, [("Lowest", rs(FU.min()), RED if FU.min() < 0 else WHITE), ("Best", rs(FU.max()), GREEN), ("Close", rs(FU[-1]), GREEN if FU[-1] >= 0 else RED)],
                tx("full_verdict", "Green day. Back tomorrow."), lo=lo, hi=hi, tm=T_FU, labs=labs)

if CRUDE:
    SCENES = [(sc_hook, 3.0), (sc_play, 6.0), (sc_kotak, 6.0), (sc_kite, 6.0), (sc_proof, 5.0), (sc_total, 6.0), (sc_crude, 6.0), (sc_kproof, 5.0), (sc_full, 7.0), (sc_close, 3.0)]
    if TX.get("order"): SCENES = [(globals()[n], float(dd)) for n, dd in TX["order"]]
    SCENES = [s for s in SCENES if not ((s[0] is sc_proof and SHOT is None) or (s[0] is sc_kproof and KSHOT is None))]
else:
    SCENES = [(sc_hook, 3.0), (sc_play, 5.5), (sc_kotak, 6.5), (sc_kite, 6.5), (sc_total, 7.0), (sc_close, 3.0)]
TOTAL = sum(s for _, s in SCENES); XF = 0.3

def render_scene(fn, lt, dur):
    lay = Image.new("RGB", (W, H), BG0); fn(lay, ImageDraw.Draw(lay), lt, dur); footer(ImageDraw.Draw(lay))
    sw, sh = int(W * SAFE_S), int(H * SAFE_S)
    small = lay.resize((sw, sh), Image.LANCZOS)
    diff = np.abs(np.asarray(small, np.int16) - np.array(BG0, np.int16)).max(axis=2)
    mask = Image.fromarray(np.clip(diff * 40, 0, 255).astype(np.uint8))
    img = BG_IMG.copy(); img.paste(small, ((W - sw) // 2, (H - sh) // 2), mask); return img

def frame(t):
    acc = 0.0
    for i, (fn, dur) in enumerate(SCENES):
        if t < acc + dur or i == len(SCENES) - 1:
            lt = t - acc; img = render_scene(fn, lt, dur)
            if i > 0 and lt < XF:
                pfn, pdur = SCENES[i - 1]
                img = Image.blend(render_scene(pfn, pdur, pdur), img, eo(lt / XF))
            ImageDraw.Draw(img).rectangle((0, 0, int(W * t / TOTAL), P(3)), fill=GOLD)
            return img
        acc += dur

nf = int(TOTAL * FPS)
RANGE = (int(sys.argv[sys.argv.index("--range") + 1]), int(sys.argv[sys.argv.index("--range") + 2])) if "--range" in sys.argv else None
JOBS = int(sys.argv[sys.argv.index("--jobs") + 1]) if "--jobs" in sys.argv else 1

if RANGE is None:
    starts = np.cumsum([0] + [s for _, s in SCENES])
    for i, (fn, dur) in enumerate(SCENES):
        frame(starts[i] + dur - 0.2).save(os.path.join(PREV, f"{i}_{fn.__name__}.png"))
    frame(1.5).convert("RGB").save(os.path.join(HERE, "results", f"cover_pnl_{DAY}{'_crude' if CRUDE else ''}.jpg"), quality=92)
    if "--preview" in sys.argv: sys.exit(0)

def encode(path, a, b, tag=""):
    w = imageio_ffmpeg.write_frames(path, (W, H), fps=FPS, codec="libx264", quality=None,
                                    bitrate="24M" if SC == 1 else "80M", pix_fmt_out="yuv420p", macro_block_size=8,
                                    output_params=["-preset", "slow", "-profile:v", "high"] + ([] if tag else ["-movflags", "+faststart"]))
    w.send(None)
    for i in range(a, b):
        w.send(np.asarray(frame(i / FPS)).tobytes())
        if (i - a) % 300 == 0: print(f"  {tag}frame {i}/{nf}", flush=True)
    w.close()

if "--reuse" in sys.argv:          # worker: copy frames a..b from an older render of the same timeline, redraw the progress bar
    _i = sys.argv.index("--reuse"); _old, _a, _b, _seg = sys.argv[_i + 1], int(sys.argv[_i + 2]), int(sys.argv[_i + 3]), sys.argv[_i + 4]
    _oldtotal = float(sys.argv[_i + 5])
    _rd = imageio_ffmpeg.read_frames(_old, input_params=["-ss", f"{_a / FPS:.4f}"]); _meta = next(_rd)
    _bg = np.asarray(BG_IMG.convert("RGB"))[:P(3) + 6].copy()
    w = imageio_ffmpeg.write_frames(_seg, (W, H), fps=FPS, codec="libx264", quality=None, bitrate="80M", pix_fmt_out="yuv420p",
                                    macro_block_size=8, output_params=["-preset", "slow", "-profile:v", "high"])
    w.send(None)
    for i in range(_a, _b):
        fr = np.frombuffer(next(_rd), np.uint8).reshape(H, W, 3).copy()
        fr[:P(3) + 6] = _bg; fr[:P(3) + 1, :int(W * (i / FPS) / TOTAL) + 1] = GOLD
        w.send(fr.tobytes())
        if (i - _a) % 300 == 0: print(f"  [reuse {_a}-{_b}] frame {i}", flush=True)
    w.close(); sys.exit(0)

if RANGE is not None:                                   # worker: one slice of frames -> one segment file
    encode(sys.argv[sys.argv.index("--range") + 3], RANGE[0], RANGE[1], tag=f"[{RANGE[0]}-{RANGE[1]}] ")
    sys.exit(0)

if JOBS > 1:                                            # parallel: N workers, then lossless join
    import subprocess, tempfile, time
    tmp = tempfile.mkdtemp(prefix="reel_"); edges = np.linspace(0, nf, JOBS + 1).astype(int)
    base = [sys.executable, os.path.abspath(__file__)] + [x for x in sys.argv[1:] if x not in ("--jobs", str(JOBS))]
    segs, procs = [], []
    for j in range(JOBS):
        seg = os.path.join(tmp, f"seg{j:02d}.mp4"); segs.append(seg)
        procs.append(subprocess.Popen(base + ["--range", str(edges[j]), str(edges[j + 1]), seg]))
    t0 = time.time()
    for pr in procs:
        if pr.wait() != 0: sys.exit(f"worker failed ({pr.args})")
    lst = os.path.join(tmp, "list.txt"); open(lst, "w").write("".join("file '" + x.replace("\\", "/") + "'\n" for x in segs))
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", lst,
                    "-c", "copy", "-movflags", "+faststart", OUT], check=True)
    print(f"wrote {OUT}  ({TOTAL:.1f} s, {nf} frames, {JOBS} jobs, {time.time() - t0:.0f} s)")
    sys.exit(0)

encode(OUT, 0, nf)
print(f"wrote {OUT}  ({TOTAL:.1f} s, {nf} frames)")
