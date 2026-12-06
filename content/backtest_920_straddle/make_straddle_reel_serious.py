"""Instagram Reel v3 — 'serious / research report' look. Same story and pacing as v2.
'The 9:20 Straddle — tested on 5 years of NIFTY'. ₹ on 1 lot (65 qty), after brokerage + taxes + slippage.
Numbers are read from results/straddle_920_daily.csv (made by straddle_920.py).
Usage: python make_straddle_reel_serious.py [--scale 2] [--preview]   (1 -> 1080x1920, 2 -> 2160x3840), 60 fps, silent."""
import sys, os, functools
sys.stdout.reconfigure(encoding="utf-8")
import numpy as np, pandas as pd
from PIL import Image, ImageDraw, ImageFont, ImageFilter
import imageio_ffmpeg

HERE = os.path.dirname(os.path.abspath(__file__))
SC = float(sys.argv[sys.argv.index("--scale") + 1]) if "--scale" in sys.argv else 1.0
W, H, FPS = int(1080 * SC), int(1920 * SC), 60
# --safe: shrink the whole layout (about its centre) so nothing sits under Instagram's top bar,
# the 3:4 grid crop, or the caption/username overlay at the bottom.
SAFE = "--safe" in sys.argv
SAFE_S = 0.87
TAG = "v4_safe" if SAFE else "v3_serious"
OUT = os.path.join(HERE, "results", f"reel_920_straddle_{TAG}_{W}x{H}_60fps.mp4")
PREV = os.path.join(HERE, "results", f"preview_{TAG}"); os.makedirs(PREV, exist_ok=True)
LOT = 65
def P(v): return int(round(v * SC))

# ------------------------------------------------------------------ palette + type
BG0, BG1 = (9, 10, 12), (18, 19, 23)
WHITE = (234, 234, 228); GREY = (126, 129, 136); DIM = (46, 48, 54); LINE = (38, 40, 46); CARD = (19, 20, 24)
GREEN = (84, 190, 138); RED = (214, 96, 96); GOLD = (204, 170, 98)
FD = "C:/Windows/Fonts/"
L = 90  # left margin

@functools.lru_cache(maxsize=None)
def bahn(size, style="SemiBold SemiCondensed"):
    f = ImageFont.truetype(FD + "bahnschrift.ttf", max(1, P(size)))
    f.set_variation_by_name(style)
    return f

@functools.lru_cache(maxsize=None)
def segoe(size, bold=False):
    return ImageFont.truetype(FD + ("segoeuisl.ttf" if not bold else "segoeuib.ttf"), max(1, P(size)))

# ------------------------------------------------------------------ data
r = pd.read_csv(os.path.join(HERE, "results", "straddle_920_daily.csv"), parse_dates=["date"])
r["rs"] = r.pnl_pts * LOT
EXP = r[r.dte == 0]

def st(x):
    x = np.asarray(x); w, l = x[x > 0], x[x <= 0]; eq = np.cumsum(x)
    return dict(n=len(x), total=x.sum(), win=100 * (x > 0).mean(), avg_win=w.mean(), avg_loss=l.mean(),
                dd=(eq - np.maximum.accumulate(np.maximum(eq, 0))).min())

A, E = st(r.rs), st(EXP.rs)
PREM = r.premium.mean() * LOT
BY_YEAR = EXP.groupby(EXP.date.dt.year).rs.sum()
YRS_POS, NY = int((BY_YEAR > 0).sum()), len(BY_YEAR)
BY_DTE = r.assign(b=r.dte.clip(upper=4)).groupby("b").rs.mean()
D0, D1 = r.date.min(), r.date.max()
PERIOD = f"{D0:%b %Y} – {D1:%b %Y}"
print(f"ALL {A}\nEXP {E}\nprem {PREM:.0f}\nby year {BY_YEAR.round(0).to_dict()}\nby dte {BY_DTE.round(0).to_dict()}")

def rs(n, sign=True):
    s = f"₹{abs(n):,.0f}"
    return (("+" if n > 0 else "-" if n < 0 else "") if sign else ("-" if n < 0 else "")) + s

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

def tracked(d, x, y, s, f, col, a=1.0, track=6, align="l"):
    """letter-spaced label (uppercase)."""
    if a <= 0.01: return
    widths = [d.textlength(ch, font=f) / SC for ch in s]
    total = sum(widths) + track * (len(s) - 1)
    cx = x - total / 2 if align == "c" else x
    for ch, w in zip(s, widths):
        d.text((P(cx), P(y)), ch, font=f, fill=mix(col, a)); cx += w + track

def rise(d, x, y, s, f, col, lt, t0, dur=0.5, anchor="la", dist=24):
    k = eo((lt - t0) / dur); text(d, (x, y + dist * (1 - k)), s, f, col, k, anchor)

def header(d, lt, label, title, sub=None, tcol=WHITE):
    k = eo(lt / 0.5)
    d.line((P(L), P(236), P(L + 70 * k), P(236)), fill=GOLD, width=P(4))
    tracked(d, L, 256, label, bahn(26, "SemiBold"), GOLD, k)
    rise(d, L, 300, title, bahn(74), tcol, lt, 0.1)
    if sub: rise(d, L, 392, sub, segoe(34), GREY, lt, 0.25)

def glow_line(img, pts, col, width):
    if len(pts) < 2: return
    pts = [(P(x), P(y)) for x, y in pts]
    lay = Image.new("RGB", img.size, (0, 0, 0)); ImageDraw.Draw(lay).line(pts, fill=tuple(int(c * 0.35) for c in col), width=P(width * 3), joint="curve")
    lay = lay.filter(ImageFilter.GaussianBlur(P(10)))
    img.paste(Image.fromarray(np.minimum(np.asarray(img, np.int16) + np.asarray(lay, np.int16), 255).astype(np.uint8)))
    d = ImageDraw.Draw(img); d.line(pts, fill=col, width=P(width), joint="curve")
    x, y = pts[-1]; rr = P(8); d.ellipse((x - rr, y - rr, x + rr, y + rr), fill=WHITE)

def curve_pts(vals, box, frac, lo, hi):
    x0, y0, x1, y1 = box
    eq = np.concatenate([[0], np.cumsum(vals)])
    n = max(2, int(1 + (len(eq) - 1) * frac))
    xs = x0 + (x1 - x0) * np.arange(len(eq)) / (len(eq) - 1)
    ys = y1 - (y1 - y0) * (eq - lo) / (hi - lo)
    idx = list(range(0, n, max(1, len(eq) // 600))) + [n - 1]
    return [(xs[i], ys[i]) for i in idx], eq[n - 1], y1 - (y1 - y0) * (0 - lo) / (hi - lo)

def footer(d):
    d.line((P(L), P(1478), P(1080 - L), P(1478)), fill=LINE, width=P(1))
    text(d, (L, 1494), f"Backtest {PERIOD} · NIFTY weekly options · 1 lot = 65 qty", segoe(26), GREY)
    text(d, (L, 1530), "After brokerage, taxes & slippage · Education only, not advice", segoe(26), GREY)

def stat_grid(d, lt, t0, items):
    """4 flat stat cells in a 2x2 grid with hairlines."""
    for i, (lab, val, c) in enumerate(items):
        a = eo((lt - t0 - i * 0.12) / 0.4)
        cx, ry = i % 2, i // 2
        x0, y0 = L + cx * 455, 1120 + ry * 150
        d.rectangle((P(x0), P(y0), P(x0 + 445), P(y0 + 138)), fill=mix(CARD, a), outline=mix(LINE, a), width=P(1))
        tracked(d, x0 + 26, y0 + 22, lab.upper(), bahn(22, "SemiBold"), GREY, a, track=3)
        text(d, (x0 + 26, y0 + 58 + 10 * (1 - a)), val, bahn(54, "Bold SemiCondensed"), c, a)

# ------------------------------------------------------------------ scenes
_E1, _E2 = np.cumsum(r.rs.values), np.cumsum(EXP.rs.values)
LO = min(0, _E1.min(), _E2.min()) * 1.1; HI = max(_E1.max(), _E2.max()) * 1.08
BOX = (L, 500, 1080 - L, 930)

def sc_hook(img, d, lt, dur):
    k = eo(lt / 0.6)
    d.line((P(L), P(595), P(L + 120 * k), P(595)), fill=GOLD, width=P(4))
    rise(d, L, 630, "I backtested the famous", segoe(50, True), WHITE, lt, 0.2)
    rise(d, L, 722, "9:20", bahn(150, "Bold SemiCondensed"), GOLD, lt, 0.45)
    rise(d, L, 878, "Straddle", bahn(150, "Bold SemiCondensed"), WHITE, lt, 0.6)
    rise(d, L, 1062, "on 5 years of NIFTY data", segoe(44), WHITE, lt, 1.0)
    rise(d, L, 1127, f"{PERIOD}  ·  {A['n']:,} trading days", segoe(36), GREY, lt, 1.3)

def sc_what(img, d, lt, dur):
    header(d, lt, "HOW IT WORKS", "The rules I tested")
    rows = [("09:20", "Sell 1 lot NIFTY Call + 1 lot Put", "at the current price (ATM strike)"),
            (rs(PREM, False), "Premium collected", "average for 1 lot"),
            ("25%", "Stop-loss on each side", "a side is closed if it moves 25% against you"),
            ("15:15", "Close whatever is open", "nothing is held overnight")]
    for i, (key, line, sub) in enumerate(rows):
        a = eo((lt - 0.5 - i * 0.6) / 0.5)
        y = 480 + i * 215
        d.line((P(L), P(y), P(L + 900 * a), P(y)), fill=LINE, width=P(1))
        text(d, (L, y + 40 + 16 * (1 - a)), key, bahn(60, "Bold SemiCondensed"), GOLD, a)
        text(d, (L + 330, y + 40 + 16 * (1 - a)), line, segoe(38, True), WHITE, a)
        text(d, (L + 330, y + 98 + 16 * (1 - a)), sub, segoe(30), GREY, a)

def curve_scene(img, d, lt, label, title, sub, vals, stats, col, verdict, ghost=None):
    header(d, lt, label, title, sub)
    if ghost is not None:
        gp, _, _ = curve_pts(ghost, BOX, 1.0, LO, HI)
        d.line([(P(x), P(y)) for x, y in gp], fill=DIM, width=P(3), joint="curve")
    pts, v, zy = curve_pts(vals, BOX, eo((lt - 0.4) / 2.6), LO, HI)
    for x in range(BOX[0], BOX[2], 22): d.line((P(x), P(zy), P(x + 10), P(zy)), fill=DIM, width=P(2))
    text(d, (BOX[2], zy + 8), "₹0", segoe(26), GREY, 1, "ra")
    if lt > 0.4: glow_line(img, pts, col, 5)
    d = ImageDraw.Draw(img)
    a = eo((lt - 0.4) / 0.4)
    tracked(d, L, 972, "TOTAL PROFIT · 1 LOT", bahn(24, "SemiBold"), GREY, a, track=4)
    text(d, (L, 1000), rs(v), bahn(96, "Bold SemiCondensed"), GREEN if v > 0 else RED, a)
    stat_grid(d, lt, 3.0, [("Win days", f"{stats['win']:.0f}%", WHITE), ("Avg profit day", rs(stats["avg_win"]), GREEN),
                           ("Avg loss day", rs(stats["avg_loss"]), RED), ("Worst fall", rs(stats["dd"]), RED)])
    rise(d, L, 1420, verdict, segoe(34, True), GOLD, lt, 3.9, dist=12)

def sc_all(img, d, lt, dur):
    curve_scene(img, d, lt, "WHAT I FOUND  ·  01", "Trading it every day", f"{A['n']:,} days · {PERIOD}",
                r.rs.values, A, (196, 198, 204), f"Five years of risk for {rs(A['total'], False)}.")

def sc_turn(img, d, lt, dur):
    k = eo(lt / 0.5); d.line((P(L), P(760), P(L + 70 * k), P(760)), fill=GOLD, width=P(4))
    rise(d, L, 790, "Then I looked closer.", bahn(84), WHITE, lt, 0.1)
    rise(d, L, 890, "One day stood out.", bahn(84), GOLD, lt, 0.5)

def sc_exp(img, d, lt, dur):
    curve_scene(img, d, lt, "WHAT I FOUND  ·  02", "Only on expiry day", f"{E['n']} expiry days · grey line = every day",
                EXP.rs.values, E, GREEN, "Wins larger than losses. That is the edge.", ghost=r.rs.values)

def sc_years(img, d, lt, dur):
    header(d, lt, "YEAR BY YEAR", "Expiry days only", f"1 lot · {PERIOD}")
    yrs = list(BY_YEAR.index); vals = BY_YEAR.values
    mx = max(abs(vals)); base = 1000; half = 380; bw = 110; gap = (900 - bw * len(yrs)) / (len(yrs) - 1)
    d.line((P(L), P(base), P(1080 - L), P(base)), fill=DIM, width=P(2))
    for i, (y, v) in enumerate(zip(yrs, vals)):
        g = eo((lt - 0.4 - i * 0.15) / 0.6)
        h = half * abs(v) / mx * g
        x0 = L + i * (bw + gap)
        c = GREEN if v > 0 else RED
        if h > 1:
            d.rectangle((P(x0), P(base - h if v > 0 else base), P(x0 + bw), P(base if v > 0 else base + h)), fill=mix(c, g))
        vy = (base - h - 52) if v > 0 else (base + h + 14)
        text(d, (x0 + bw / 2, vy), rs(v * g), bahn(30, "Bold SemiCondensed"), WHITE, g, "ma")
        lab = str(y) + ("*" if y in (D0.year, D1.year) else "")
        text(d, (x0 + bw / 2, base + 18 if v > 0 else base - 50), lab, bahn(32), GREY, g, "ma")
    rise(d, L, 1300, f"Profit in {YRS_POS} of {NY} calendar years", segoe(38, True), GOLD, lt, 1.8, dist=12)
    rise(d, L, 1355, f"*{D0.year} from {D0:%b}, {D1.year} to {D1:%b}", segoe(28), GREY, lt, 2.0, dist=12)

def sc_dte(img, d, lt, dur):
    header(d, lt, "TIMING", "Avg profit per day", "1 lot · by days left to expiry")
    labels = ["Expiry day", "1 day before", "2 days before", "3 days before", "4+ days before"]
    vals = [float(BY_DTE.get(k, 0.0)) for k in range(5)]
    mx = max(abs(v) for v in vals); zx = 620; half = 280
    d.line((P(zx), P(490), P(zx), P(1250)), fill=DIM, width=P(2))
    for i, (lab, v) in enumerate(zip(labels, vals)):
        y = 510 + i * 148; g = eo((lt - 0.4 - i * 0.18) / 0.6)
        ln = half * abs(v) / mx * g; c = GREEN if v > 0 else RED
        x0, x1 = (zx, zx + ln) if v > 0 else (zx - ln, zx)
        if ln > 1: d.rectangle((P(x0), P(y), P(x1), P(y + 92)), fill=mix(c, g))
        text(d, (L, y + 26), lab, segoe(36, i == 0), WHITE if i == 0 else GREY, g)
        text(d, ((x1 if v > 0 else zx) + 16, y + 22), rs(v * g), bahn(44, "Bold SemiCondensed"), WHITE, g)
    rise(d, L, 1300, "Expiry day carries the whole result.", segoe(36, True), GOLD, lt, 2.0, dist=12)

def sc_lesson(img, d, lt, dur):
    k = eo(lt / 0.5); d.line((P(L), P(620), P(L + 70 * k), P(620)), fill=GOLD, width=P(4))
    tracked(d, L, 642, "MY TAKEAWAY", bahn(30, "SemiBold"), GOLD, k)
    rise(d, L, 700, "Same strategy.", bahn(96), WHITE, lt, 0.1)
    rise(d, L, 810, "Different day.", bahn(96), WHITE, lt, 0.4)
    rise(d, L, 950, "Timing is the edge.", bahn(96), GOLD, lt, 0.8)

SCENES = [(sc_hook, 4.2), (sc_what, 6.5), (sc_all, 7.2), (sc_turn, 2.8), (sc_exp, 7.2), (sc_years, 5.5), (sc_dte, 5.5), (sc_lesson, 4.5)]
TOTAL = sum(s for _, s in SCENES); XF = 0.3

def render_scene(fn, lt, dur):
    if not SAFE:
        img = BG_IMG.copy(); fn(img, ImageDraw.Draw(img), lt, dur); footer(ImageDraw.Draw(img)); return img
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

starts = np.cumsum([0] + [s for _, s in SCENES])
for i, (fn, dur) in enumerate(SCENES):
    frame(starts[i] + dur - 0.2).save(os.path.join(PREV, f"{i}_{fn.__name__}.png"))
if "--preview" in sys.argv: sys.exit(0)
w = imageio_ffmpeg.write_frames(OUT, (W, H), fps=FPS, codec="libx264", quality=None,
                                bitrate="24M" if SC == 1 else "80M", pix_fmt_out="yuv420p", macro_block_size=8,
                                output_params=["-preset", "slow", "-profile:v", "high", "-movflags", "+faststart"])
w.send(None); nf = int(TOTAL * FPS)
for i in range(nf):
    w.send(np.asarray(frame(i / FPS)).tobytes())
    if i % 300 == 0: print(f"  frame {i}/{nf}", flush=True)
w.close()
print(f"wrote {OUT}  ({TOTAL:.1f} s, {nf} frames)")
