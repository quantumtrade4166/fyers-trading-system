"""Instagram Reel v2 (beginner-friendly): 'I tested the famous 9:20 straddle on 5 years of NIFTY'.
All money figures = ₹ on 1 lot (65 qty, today's NIFTY lot size), after brokerage + taxes + slippage.
Numbers are read from results/straddle_920_daily.csv (made by straddle_920.py).
Usage: python make_straddle_reel.py [--scale 2] [--preview]
  scale 1 -> 1080x1920, 2 -> 2160x3840. 60 fps, silent."""
import sys, os, functools
sys.stdout.reconfigure(encoding="utf-8")
import numpy as np, pandas as pd
from PIL import Image, ImageDraw, ImageFont, ImageFilter
import imageio_ffmpeg

HERE = os.path.dirname(os.path.abspath(__file__))
SC = float(sys.argv[sys.argv.index("--scale") + 1]) if "--scale" in sys.argv else 1.0
W, H, FPS = int(1080 * SC), int(1920 * SC), 60
OUT = os.path.join(HERE, "results", f"reel_920_straddle_v2_{W}x{H}_60fps.mp4")
PREV = os.path.join(HERE, "results", "preview_v2"); os.makedirs(PREV, exist_ok=True)
LOT = 65

def P(v): return int(round(v * SC))

# ------------------------------------------------------------------ palette + fonts
BG0, BG1 = (6, 8, 16), (14, 20, 38)
WHITE = (244, 246, 250); GREY = (138, 146, 166); DIM = (52, 60, 80); CARD = (20, 27, 46)
GREEN = (24, 226, 142); RED = (255, 84, 108); GOLD = (255, 202, 64)
FD = "C:/Windows/Fonts/"

@functools.lru_cache(maxsize=None)
def bahn(size, style="Bold"):
    f = ImageFont.truetype(FD + "bahnschrift.ttf", max(1, P(size)))
    f.set_variation_by_name(style)
    return f

@functools.lru_cache(maxsize=None)
def segoe(size, bold=False):
    return ImageFont.truetype(FD + ("segoeuib.ttf" if bold else "segoeui.ttf"), max(1, P(size)))

# ------------------------------------------------------------------ data (₹ per 1 lot)
r = pd.read_csv(os.path.join(HERE, "results", "straddle_920_daily.csv"), parse_dates=["date"])
r["rs"] = r.pnl_pts * LOT
EXP = r[r.dte == 0]

def st(x):
    x = np.asarray(x); w, l = x[x > 0], x[x <= 0]; eq = np.cumsum(x)
    return dict(n=len(x), total=x.sum(), win=100 * (x > 0).mean(), avg_win=w.mean(), avg_loss=l.mean(),
                dd=(eq - np.maximum.accumulate(np.maximum(eq, 0))).min(), pf=w.sum() / -l.sum())

A, E = st(r.rs), st(EXP.rs)
PREM = r.premium.mean() * LOT
YRS_POS = int((EXP.groupby(EXP.date.dt.year).rs.sum() > 0).sum()); NY = EXP.date.dt.year.nunique()
BY_DTE = r.assign(b=r.dte.clip(upper=4)).groupby("b").rs.mean()
D0, D1 = r.date.min(), r.date.max()
print(f"ALL {A}\nEXP {E}\nprem/lot {PREM:.0f} | expiry green {YRS_POS}/{NY}\n{BY_DTE.round(0).to_dict()}")

def rs(n, sign=True):
    s = f"₹{abs(n):,.0f}"
    return (("+" if n > 0 else "-" if n < 0 else "") if sign else ("-" if n < 0 else "")) + s

# ------------------------------------------------------------------ easing + helpers
def clamp(x): return min(max(x, 0.0), 1.0)
def eo(x): x = clamp(x); return 1 - (1 - x) ** 3
def eback(x, s=1.6):
    x = clamp(x) - 1; return x * x * ((s + 1) * x + s) + 1

def mix(c, a, base=BG0):
    return tuple(int(base[i] + (c[i] - base[i]) * clamp(a)) for i in range(3))

def make_bg():
    """vertical gradient + soft top glow + vignette + faint grid."""
    y = np.linspace(0, 1, H)[:, None]
    arr = np.zeros((H, W, 3), np.float32)
    for i in range(3):
        arr[:, :, i] = BG1[i] * (1 - y) + BG0[i] * y
    yy, xx = np.mgrid[0:H, 0:W]
    glow = np.exp(-(((xx - W * 0.5) / (W * 0.55)) ** 2 + ((yy - H * 0.32) / (H * 0.30)) ** 2))
    arr += glow[:, :, None] * np.array([10, 18, 40])
    vig = 1 - 0.35 * (((xx - W / 2) / (W / 2)) ** 2 + ((yy - H / 2) / (H / 2)) ** 2) / 2
    arr *= vig[:, :, None]
    img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
    d = ImageDraw.Draw(img)
    step = P(90)
    for x in range(0, W, step): d.line((x, 0, x, H), fill=(18, 24, 40), width=1)
    for yv in range(0, H, step): d.line((0, yv, W, yv), fill=(18, 24, 40), width=1)
    return img

BG_IMG = make_bg()

def text(d, xy, s, f, col, a=1.0, anchor="la"):
    if a <= 0.01: return
    d.text((P(xy[0]), P(xy[1])), s, font=f, fill=mix(col, a), anchor=anchor)

def rise(d, x, y, s, f, col, lt, t0, dur=0.45, anchor="ma", dist=40):
    """fade + slide-up entrance starting at local time t0."""
    k = eo((lt - t0) / dur)
    text(d, (x, y + dist * (1 - k)), s, f, col, k, anchor)

def pill(d, x, y, s, f, fg, bg, a):
    if a <= 0.01: return
    w = d.textlength(s, font=f) / SC
    d.rounded_rectangle((P(x - w / 2 - 26), P(y - 8), P(x + w / 2 + 26), P(y + 62)), radius=P(35), fill=mix(bg, a))
    text(d, (x, y), s, f, fg, a, "ma")

def card(d, box, label, value, vcol, a, pop):
    if a <= 0.01: return
    x0, y0, x1, y1 = box
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    s = 0.85 + 0.15 * pop
    bx = (cx - (cx - x0) * s, cy - (cy - y0) * s, cx + (x1 - cx) * s, cy + (y1 - cy) * s)
    d.rounded_rectangle(tuple(P(v) for v in bx), radius=P(28), fill=mix(CARD, a), outline=mix(DIM, a), width=P(2))
    text(d, (cx, bx[1] + 20 * s), label, segoe(30), GREY, a, "ma")
    text(d, (cx, bx[1] + 64 * s), value, bahn(int(54 * s)), vcol, a, "ma")

def glow_line(img, pts, col, width):
    if len(pts) < 2: return
    pts = [(P(x), P(y)) for x, y in pts]
    lay = Image.new("RGB", img.size, (0, 0, 0)); ld = ImageDraw.Draw(lay)
    ld.line(pts, fill=tuple(int(c * 0.8) for c in col), width=P(width * 3), joint="curve")
    lay = lay.filter(ImageFilter.GaussianBlur(P(14)))
    img.paste(Image.fromarray(np.minimum(np.asarray(img, np.int16) + np.asarray(lay, np.int16), 255).astype(np.uint8)))
    d = ImageDraw.Draw(img)
    d.line(pts, fill=col, width=P(width), joint="curve")
    x, y = pts[-1]; rr = P(11)
    d.ellipse((x - rr, y - rr, x + rr, y + rr), fill=WHITE)

def curve_pts(vals, box, frac, lo, hi):
    x0, y0, x1, y1 = box
    eq = np.concatenate([[0], np.cumsum(vals)])
    n = max(2, int(1 + (len(eq) - 1) * frac))
    xs = x0 + (x1 - x0) * np.arange(len(eq)) / (len(eq) - 1)
    ys = y1 - (y1 - y0) * (eq - lo) / (hi - lo)
    idx = list(range(0, n, max(1, len(eq) // 600))) + [n - 1]
    return [(xs[i], ys[i]) for i in idx], eq[n - 1], y1 - (y1 - y0) * (0 - lo) / (hi - lo)

def dashed(d, x0, x1, y, col):
    for x in range(int(x0), int(x1), 26):
        d.line((P(x), P(y), P(x + 13), P(y)), fill=col, width=P(2))

def footer(d):
    text(d, (540, 1490), "1 lot = 65 qty · after brokerage, taxes & slippage", segoe(28), GREY, 1, "ma")
    text(d, (540, 1530), f"NIFTY weekly · {D0:%b %Y} – {D1:%b %Y} · backtest, not advice", segoe(28), GREY, 1, "ma")

# ------------------------------------------------------------------ scenes
_E1, _E2 = np.cumsum(r.rs.values), np.cumsum(EXP.rs.values)
LO = min(0, _E1.min(), _E2.min()) * 1.1; HI = max(_E1.max(), _E2.max()) * 1.08
BOX = (90, 520, 990, 960)

def sc_hook(img, d, lt, dur):
    pill(d, 540, 520, "5-YEAR BACKTEST", bahn(34, "SemiBold"), BG0, GOLD, eo(lt / 0.3))
    rise(d, 540, 640, "I tested the famous", bahn(70, "SemiBold"), WHITE, lt, 0.15)
    k = eback((lt - 0.4) / 0.55)
    if k > 0:
        text(d, (540, 730 + 30 * (1 - k)), "9:20 Straddle", bahn(int(150 * (0.7 + 0.3 * k))), GOLD, clamp(k), "ma")
    rise(d, 540, 920, "on 5 years of NIFTY", bahn(70, "SemiBold"), WHITE, lt, 0.75)
    rise(d, 540, 1080, f"Backtest: {D0:%b %Y} – {D1:%b %Y}", segoe(44), GREY, lt, 1.4)

def sc_what(img, d, lt, dur):
    rise(d, 540, 300, "What is it?", bahn(76), GOLD, lt, 0.0)
    steps = [("9:20 AM", "Sell 1 lot NIFTY Call + 1 lot Put", "at today's price (ATM strike)"),
             ("COLLECT", f"About {rs(PREM, False)} premium", "on average, for 1 lot"),
             ("SAFETY", "25% stop-loss on each side", "a side closes if it moves 25% against you"),
             ("3:15 PM", "Close whatever is left", "nothing held overnight")]
    for i, (tag, line, sub) in enumerate(steps):
        t0 = 0.45 + i * 0.75
        k = eo((lt - t0) / 0.45)
        if k <= 0: continue
        y = 430 + i * 200; x = 90 + 60 * (1 - k)
        d.rounded_rectangle((P(x), P(y), P(x + 900), P(y + 175)), radius=P(26), fill=mix(CARD, k), outline=mix(DIM, k), width=P(2))
        d.rounded_rectangle((P(x), P(y), P(x + 10), P(y + 175)), radius=P(5), fill=mix(GOLD, k))
        text(d, (x + 40, y + 22), tag, bahn(36, "SemiBold"), GOLD, k)
        text(d, (x + 40, y + 66), line, segoe(44, True), WHITE, k)
        text(d, (x + 40, y + 124), sub, segoe(30), GREY, k)

def curve_scene(img, d, lt, dur, vals, stats, col, title, subtitle, verdict, ghost=None):
    rise(d, 540, 250, title, bahn(72), col if col != GREY else WHITE, lt, 0.0)
    rise(d, 540, 345, subtitle, segoe(36), GREY, lt, 0.15)
    frac = eo((lt - 0.3) / 2.6)
    if ghost is not None:
        gp, _, _ = curve_pts(ghost, BOX, 1.0, LO, HI)
        d.line([(P(x), P(y)) for x, y in gp], fill=DIM, width=P(4), joint="curve")
    pts, v, zy = curve_pts(vals, BOX, frac, LO, HI)
    dashed(d, BOX[0], BOX[2], zy, (60, 68, 92))
    text(d, (BOX[2], zy + 8), "₹0", segoe(28), GREY, 1, "ra")
    if lt > 0.3: glow_line(img, pts, col if col != GREY else (200, 206, 220), 6)
    d = ImageDraw.Draw(img)
    text(d, (540, 990), rs(v), bahn(104), GREEN if v > 0 else RED, eo((lt - 0.3) / 0.3), "ma")
    cards = [("Win days", f"{stats['win']:.0f}%", WHITE), ("Avg profit day", rs(stats["avg_win"]), GREEN),
             ("Avg loss day", rs(stats["avg_loss"]), RED), ("Worst fall", rs(stats["dd"]), RED)]
    for i, (lab, val, c) in enumerate(cards):
        t0 = 2.9 + i * 0.18
        a = eo((lt - t0) / 0.3); pop = eback((lt - t0) / 0.45)
        cx, ry = i % 2, i // 2
        box = (90 + cx * 460, 1125 + ry * 150, 90 + cx * 460 + 440, 1125 + ry * 150 + 135)
        card(d, box, lab, val, c, a, pop)
    rise(d, 540, 1420, verdict, segoe(38, True), GOLD, lt, 3.9, dist=20)

def sc_all(img, d, lt, dur):
    curve_scene(img, d, lt, dur, r.rs.values, A, GREY, "Trading it every day",
                f"{A['n']:,} days · 1 lot", f"5 years of stress for just {rs(A['total'], False)}")

def sc_turn(img, d, lt, dur):
    rise(d, 540, 700, "But on ONE day", bahn(96), WHITE, lt, 0.0)
    rise(d, 540, 820, "of the week…", bahn(96), WHITE, lt, 0.25)
    k = eback((lt - 0.7) / 0.5)
    if k > 0:
        text(d, (540, 980 + 20 * (1 - k)), "it actually works", bahn(int(96 * (0.75 + 0.25 * k))), GREEN, clamp(k), "ma")

def sc_exp(img, d, lt, dur):
    curve_scene(img, d, lt, dur, EXP.rs.values, E, GREEN, "Only on expiry day",
                f"{E['n']} days · 1 lot · grey line = every day", f"Profit in {YRS_POS} of {NY} calendar years ({D0:%Y}–{D1:%Y})",
                ghost=r.rs.values)

def sc_dte(img, d, lt, dur):
    rise(d, 540, 280, "Avg profit per day", bahn(72), WHITE, lt, 0.0)
    rise(d, 540, 375, "1 lot · by days left to expiry", segoe(36), GREY, lt, 0.15)
    labels = ["Expiry day", "1 day before", "2 days before", "3 days before", "4+ days before"]
    vals = [float(BY_DTE.get(k, 0.0)) for k in range(5)]
    mx = max(abs(v) for v in vals); zx = 600; half = 300
    d.line((P(zx), P(480), P(zx), P(1250)), fill=DIM, width=P(3))
    for i, (L, v) in enumerate(zip(labels, vals)):
        y = 500 + i * 150
        t0 = 0.35 + i * 0.22
        a = eo((lt - t0) / 0.3); g = eback((lt - t0) / 0.6, 1.2)
        ln = half * abs(v) / mx * max(g, 0)
        c = GREEN if v > 0 else RED
        x0, x1 = (zx, zx + ln) if v > 0 else (zx - ln, zx)
        if ln > 1:
            d.rounded_rectangle((P(x0), P(y), P(x1), P(y + 100)), radius=P(14), fill=mix(c, a))
        text(d, (60, y + 28), L, segoe(38, i == 0), WHITE if i == 0 else GREY, a)
        text(d, ((x1 if v > 0 else zx) + 18, y + 24), rs(v * clamp(g)), bahn(48), WHITE, a)
    rise(d, 540, 1300, "Expiry day carries the whole result", segoe(40, True), GOLD, lt, 2.0, dist=20)

def sc_lesson(img, d, lt, dur):
    rise(d, 540, 560, "Same strategy.", bahn(92), WHITE, lt, 0.0)
    rise(d, 540, 680, "Different day.", bahn(92), WHITE, lt, 0.35)
    k = eback((lt - 0.8) / 0.55)
    if k > 0:
        text(d, (540, 830 + 20 * (1 - k)), "Timing is the edge.", bahn(int(92 * (0.8 + 0.2 * k))), GOLD, clamp(k), "ma")
    rise(d, 540, 1040, "Want the next strategy tested?", segoe(42), WHITE, lt, 1.5)
    pill(d, 540, 1130, "SAVE  +  FOLLOW", bahn(40, "SemiBold"), BG0, GOLD, eback((lt - 1.9) / 0.4))

SCENES = [(sc_hook, 3.3), (sc_what, 4.6), (sc_all, 5.6), (sc_turn, 2.0), (sc_exp, 5.6), (sc_dte, 4.2), (sc_lesson, 3.8)]
TOTAL = sum(s for _, s in SCENES)
XF = 0.22  # cross-fade seconds between scenes

def render_scene(fn, lt, dur):
    img = BG_IMG.copy(); d = ImageDraw.Draw(img)
    fn(img, d, lt, dur)
    footer(ImageDraw.Draw(img))
    return img

def frame(t):
    acc = 0.0
    for i, (fn, dur) in enumerate(SCENES):
        if t < acc + dur or i == len(SCENES) - 1:
            lt = t - acc
            img = render_scene(fn, lt, dur)
            if i > 0 and lt < XF:
                pfn, pdur = SCENES[i - 1]
                img = Image.blend(render_scene(pfn, pdur, pdur), img, eo(lt / XF))
            ImageDraw.Draw(img).rectangle((0, 0, int(W * t / TOTAL), P(6)), fill=GOLD)  # progress bar
            return img
        acc += dur

# ------------------------------------------------------------------ render
starts = np.cumsum([0] + [s for _, s in SCENES])
for name, (i, off) in {"hook": (0, 2.5), "what": (1, 4.4), "all": (2, 5.4), "turn": (3, 1.8),
                       "exp": (4, 5.4), "dte": (5, 4.0), "lesson": (6, 3.6)}.items():
    frame(starts[i] + off).save(os.path.join(PREV, f"{name}.png"))
if "--preview" in sys.argv:
    sys.exit(0)
w = imageio_ffmpeg.write_frames(OUT, (W, H), fps=FPS, codec="libx264", quality=None,
                                bitrate="24M" if SC == 1 else "80M", pix_fmt_out="yuv420p", macro_block_size=8,
                                output_params=["-preset", "slow", "-profile:v", "high", "-movflags", "+faststart"])
w.send(None)
nf = int(TOTAL * FPS)
for i in range(nf):
    w.send(np.asarray(frame(i / FPS)).tobytes())
    if i % 300 == 0: print(f"  frame {i}/{nf}", flush=True)
w.close()
print(f"wrote {OUT}  ({TOTAL:.1f} s, {nf} frames)")
