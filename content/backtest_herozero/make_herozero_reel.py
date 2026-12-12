"""Instagram Reel — 'Hero-Zero: be the SELLER' (same charcoal/gold report look as the ORB and 9:20 reels).
Numbers come from results/herozero_reel_numbers.json + results/herozero_reel_daily.csv (herozero_reel_numbers.py).
Usage: python make_herozero_reel.py [--scale S] [--preview] [--jobs N]
  --scale 1 -> 1080x1920, 2 -> 2160x3840 (4K), 0.4444 -> 480x854 rough.  60 fps, silent."""
import sys, os, json, functools, subprocess, tempfile
sys.stdout.reconfigure(encoding="utf-8")
import numpy as np, pandas as pd
from PIL import Image, ImageDraw, ImageFont, ImageFilter
import imageio_ffmpeg

HERE = os.path.dirname(os.path.abspath(__file__))
SC = float(sys.argv[sys.argv.index("--scale") + 1]) if "--scale" in sys.argv else 1.0
W, H, FPS = int(round(1080 * SC / 2)) * 2, int(round(1920 * SC / 2)) * 2, 60
OUT = os.path.join(HERE, "results", f"reel_herozero_seller_{W}x{H}_60fps.mp4")
if "--out" in sys.argv: OUT = os.path.abspath(sys.argv[sys.argv.index("--out") + 1])
PREV = os.path.join(HERE, "results", "preview_reel"); os.makedirs(PREV, exist_ok=True)
def P(v): return int(round(v * SC))

# ------------------------------------------------------------------ palette + type
BG0, BG1 = (9, 10, 12), (18, 19, 23)
WHITE = (234, 234, 228); GREY = (126, 129, 136); DIM = (46, 48, 54); LINE = (38, 40, 46); CARD = (21, 22, 27)
GREEN = (84, 190, 138); RED = (214, 96, 96); GOLD = (204, 170, 98)
FD = os.environ.get("REEL_FONTS", "C:/Windows/Fonts/")
L = 90

@functools.lru_cache(maxsize=None)
def bahn(size, style="SemiBold SemiCondensed"):
    f = ImageFont.truetype(os.path.join(FD, "bahnschrift.ttf"), max(1, P(size)))
    f.set_variation_by_name(style)
    return f

@functools.lru_cache(maxsize=None)
def segoe(size, bold=False):
    return ImageFont.truetype(os.path.join(FD, "segoeuisl.ttf" if not bold else "segoeuib.ttf"), max(1, P(size)))

# ------------------------------------------------------------------ data
J = json.load(open(os.path.join(HERE, "results", "herozero_reel_numbers.json")))
DY = pd.read_csv(os.path.join(HERE, "results", "herozero_reel_daily.csv"), parse_dates=["date"])
YR = {int(k): v for k, v in J["years"].items()}
D0, D1 = pd.Timestamp(J["d0"]), pd.Timestamp(J["d1"])
PERIOD = f"{D0:%b %Y} – {D1:%b %Y}"
N, LOTS = int(J["trades"]), int(J["lots"])
EQ = np.cumsum(DY.pnl.values)

def rs(n, sign=True):
    s = f"₹{abs(n):,.0f}"
    return (("+" if n > 0 else "−" if n < 0 else "") if sign else ("−" if n < 0 else "")) + s

def lakh(n, dp=2):
    return ("+" if n > 0 else "−") + f"₹{abs(n) / 1e5:.{dp}f}L"

def inr_lakh_words(n):
    return f"₹{abs(n) / 1e5:.2f} LAKH"

def kfmt(n):
    return ("+" if n > 0 else "−") + f"₹{abs(n) / 1000:.0f}k"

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
    for x in range(0, W, max(1, P(60))): d.line((x, 0, x, H), fill=(15, 16, 19), width=1)
    for yv in range(0, H, max(1, P(60))): d.line((0, yv, W, yv), fill=(15, 16, 19), width=1)
    return img
BG_IMG = make_bg()

def _fix(s, f):
    """Bahnschrift has no − or → glyphs."""
    if "Bahnschrift" in f.getname()[0]:
        s = s.replace("−", "-").replace("→", "to")
    return s

def text(d, xy, s, f, col, a=1.0, anchor="la"):
    if a > 0.01: d.text((P(xy[0]), P(xy[1])), _fix(s, f), font=f, fill=mix(col, a), anchor=anchor)

def tracked(d, x, y, s, f, col, a=1.0, track=6, align="l"):
    if a <= 0.01: return
    s = _fix(s, f)
    widths = [d.textlength(ch, font=f) / SC for ch in s]
    total = sum(widths) + track * (len(s) - 1)
    cx = x - total / 2 if align == "c" else x
    for ch, w in zip(s, widths):
        d.text((P(cx), P(y)), ch, font=f, fill=mix(col, a)); cx += w + track

def rise(d, x, y, s, f, col, lt, t0, dur=0.5, anchor="la", dist=24):
    k = eo((lt - t0) / dur); text(d, (x, y + dist * (1 - k)), s, f, col, k, anchor)

def header(d, lt, label, title, sub=None, tcol=WHITE):
    k = eo(lt / 0.5)
    d.line((P(L), P(236), P(L + 70 * k), P(236)), fill=GOLD, width=max(1, P(4)))
    tracked(d, L, 256, label, bahn(26, "SemiBold"), GOLD, k)
    rise(d, L, 300, title, bahn(74), tcol, lt, 0.1)
    if sub: rise(d, L, 392, sub, segoe(34), GREY, lt, 0.25)

def glow_line(img, pts, col, width):
    if len(pts) < 2: return
    pts = [(P(x), P(y)) for x, y in pts]
    lay = Image.new("RGB", img.size, (0, 0, 0)); ImageDraw.Draw(lay).line(pts, fill=tuple(int(c * 0.35) for c in col), width=max(1, P(width * 3)), joint="curve")
    lay = lay.filter(ImageFilter.GaussianBlur(max(1, P(10))))
    img.paste(Image.fromarray(np.minimum(np.asarray(img, np.int16) + np.asarray(lay, np.int16), 255).astype(np.uint8)))
    d = ImageDraw.Draw(img); d.line(pts, fill=col, width=max(1, P(width)), joint="curve")
    x, y = pts[-1]; rr = max(2, P(8)); d.ellipse((x - rr, y - rr, x + rr, y + rr), fill=WHITE)

def footer(d):
    d.line((P(L), P(1478), P(1080 - L), P(1478)), fill=LINE, width=max(1, P(1)))
    text(d, (L, 1494), f"Backtest {PERIOD} · NIFTY weekly options · 1 lot = 65 qty", segoe(26), GREY)
    text(d, (L, 1530), "No brokerage · all taxes & slippage included", segoe(26), GREY)

# ------------------------------------------------------------------ scenes
def sc_hook(img, d, lt, dur):
    k = eo(lt / 0.5)
    d.line((P(L), P(400), P(L + 120 * k), P(400)), fill=GOLD, width=max(1, P(4)))
    rise(d, L, 430, "I backtested 5 years", segoe(46, True), WHITE, lt, 0.05)
    rise(d, L, 492, "of NIFTY options data.", segoe(46, True), WHITE, lt, 0.15)
    rise(d, L, 610, "Hero-Zero buyers", bahn(84), WHITE, lt, 0.4)
    rise(d, L, 700, "lose money", bahn(84), WHITE, lt, 0.55)
    rise(d, L, 790, f"{J['buyer_lost_pct']:.0f}%", bahn(300, "Bold SemiCondensed"), RED, lt, 0.75, dist=40)
    rise(d, L, 1120, "of the time.", bahn(84), WHITE, lt, 1.05)
    rise(d, L, 1250, f"NIFTY expiry day · {N} expiries", segoe(36), GREY, lt, 1.3)

def sc_flip(img, d, lt, dur):
    k = eo(lt / 0.5)
    d.line((P(L), P(560), P(L + 120 * k), P(560)), fill=GOLD, width=max(1, P(4)))
    rise(d, L, 590, "So I backtested", bahn(84), WHITE, lt, 0.05)
    rise(d, L, 680, "the SELLER side.", bahn(84, "Bold SemiCondensed"), GREEN, lt, 0.25)
    c = eo((lt - 0.8) / 1.6); a = eo((lt - 0.8) / 0.3)
    text(d, (L, 830 + 20 * (1 - a)), "+" + inr_lakh_words(J["total"] * c), bahn(150, "Bold SemiCondensed"), GREEN, a)
    rise(d, L, 1010, f"{LOTS} lots · {N} expiries · backtest, after all charges", segoe(38, True), WHITE, lt, 1.4)
    rise(d, L, 1070, f"Profit in all {len(YR)} years.", segoe(38, True), GOLD, lt, 1.8)

CBOX = (L, 520, 1080 - L, 1050)
CLO, CHI = min(0, EQ.min()) - 0.05 * EQ.max(), EQ.max() * 1.08

def cpts(eq, frac):
    x0, y0, x1, y1 = CBOX
    eq = np.concatenate([[0], eq]); n = max(2, int(1 + (len(eq) - 1) * frac))
    xs = x0 + (x1 - x0) * np.arange(len(eq)) / (len(eq) - 1); ys = y1 - (y1 - y0) * (eq - CLO) / (CHI - CLO)
    return [(xs[i], ys[i]) for i in range(n)], eq[n - 1]

def sc_curve(img, d, lt, dur):
    header(d, lt, "THE RESULT", f"Profit, {LOTS} lots", f"{N} expiries · {PERIOD}")
    zy = CBOX[3] - (CBOX[3] - CBOX[1]) * (0 - CLO) / (CHI - CLO)
    for x in range(CBOX[0], CBOX[2], 22): d.line((P(x), P(zy), P(x + 10), P(zy)), fill=DIM, width=max(1, P(2)))
    text(d, (CBOX[2], zy + 8), "₹0", segoe(26), GREY, 1, "ra")
    # year ticks along the bottom
    ix = DY.date
    for y in sorted(YR):
        i0 = int(np.argmax(ix.dt.year.values == y))
        xx = CBOX[0] + (CBOX[2] - CBOX[0]) * (i0 + 1) / len(EQ)
        text(d, (xx, CBOX[3] + 40), str(y), segoe(24), GREY, eo((lt - 0.3) / 0.4), "la")
    f = eo((lt - 0.4) / 3.0); v = 0
    if lt > 0.4:
        pts, v = cpts(EQ, f); glow_line(img, pts, GREEN, 5)
    d = ImageDraw.Draw(img); a = eo((lt - 0.4) / 0.4)
    tracked(d, L, 1170, "TOTAL PROFIT", bahn(26, "SemiBold"), GREEN, a, track=4)
    text(d, (L, 1206), lakh(v) if abs(v) >= 1e5 else rs(v), bahn(110, "Bold SemiCondensed"), GREEN, a)
    rise(d, 1080 - L, 1240, f"Max drawdown {kfmt(J['max_dd'])}", segoe(32, True), GREY, lt, 3.4, anchor="ra", dist=12)

def sc_years(img, d, lt, dur):
    header(d, lt, "EVERY YEAR", f"{len(YR)} years. {len(YR)} green bars.", f"Profit per year · {LOTS} lots")
    yrs = sorted(YR); mx = max(YR.values())
    gw = 900 / len(yrs); bw = gw * 0.58; base, top = 1180, 560
    d.line((P(L), P(base), P(1080 - L), P(base)), fill=DIM, width=max(1, P(2)))
    for i, y in enumerate(yrs):
        g = eo((lt - 0.4 - i * 0.18) / 0.6); v = YR[y]
        h = (base - top) * v / mx * g; x0 = L + i * gw + (gw - bw) / 2
        if h > 1: d.rectangle((P(x0), P(base - h), P(x0 + bw), P(base)), fill=mix(GREEN, g))
        text(d, (x0 + bw / 2, base - h - 48), lakh(v), bahn(34, "Bold SemiCondensed"), WHITE, g, "ma")
        text(d, (x0 + bw / 2, base + 18), str(y) + ("*" if y == D1.year else ""), bahn(32), GREY, eo((lt - 0.3) / 0.4), "ma")
    rise(d, L, 1300, f"*{D1.year}: Jan–{D1:%b} only", segoe(28), GREY, lt, 1.8, dist=12)

def sc_years_tiles(img, d, lt, dur):
    header(d, lt, "EVERY YEAR", f"{len(YR)} years. {len(YR)} in profit.", f"Profit per year · {LOTS} lots")
    yrs = sorted(YR); tw = 435
    for i, y in enumerate(yrs):
        a = eo((lt - 0.35 - i * 0.22) / 0.4)          # tile fades/slides in
        c = eo((lt - 0.45 - i * 0.22) / 0.9)          # number counts up
        x = L + (i % 2) * (tw + 30); yy = 470 + (i // 2) * 220 + 16 * (1 - a)
        if a <= 0.01: continue
        glow = 0.35 * clamp(1 - abs(lt - (1.35 + i * 0.22)) / 0.35)   # brief green edge as the count lands
        d.rounded_rectangle((P(x), P(yy), P(x + tw), P(yy + 190)), radius=P(14), fill=mix(CARD, a),
                            outline=mix(tuple(int(LINE[k] + (GREEN[k] - LINE[k]) * glow * 2.5) for k in range(3)), a), width=max(1, P(2)))
        tracked(d, x + 30, yy + 30, str(y) + ("*" if y == D1.year else ""), bahn(26, "SemiBold"), GREY, a, track=3)
        text(d, (x + 30, yy + 72), lakh(YR[y] * c), bahn(80, "Bold SemiCondensed"), GREEN, a)
    rise(d, L, 1150, f"Profit in every year from {yrs[0]} to {yrs[-1]}.", segoe(34, True), GOLD, lt, 1.9, dist=12)
    rise(d, L, 1205, f"*{D1.year}: Jan–{D1:%b} only", segoe(28), GREY, lt, 2.1, dist=12)

def check(d, cx, cy, r, a):
    if a <= 0.01: return
    d.ellipse((P(cx - r), P(cy - r), P(cx + r), P(cy + r)), fill=mix(GREEN, a))
    d.line([(P(cx - r * 0.45), P(cy + r * 0.02)), (P(cx - r * 0.1), P(cy + r * 0.38)), (P(cx + r * 0.5), P(cy - r * 0.35))],
           fill=mix(BG0, a, GREEN), width=max(1, P(r * 0.22)), joint="curve")

def sc_years_stack(img, d, lt, dur):
    header(d, lt, "EVERY YEAR", "Profit, year after year", f"{LOTS} lots · added up")
    yrs = sorted(YR); run = 0.0
    for i, y in enumerate(yrs):
        t0 = 0.35 + i * 0.32
        a = eo((lt - t0) / 0.35); c = eo((lt - t0 - 0.05) / 0.5)
        yy = 480 + i * 100
        d.line((P(L), P(yy + 88), P(L + 900 * a), P(yy + 88)), fill=LINE, width=max(1, P(1)))
        check(d, L + 26, yy + 44, 22, eo((lt - t0 - 0.35) / 0.25))
        text(d, (L + 80 - 30 * (1 - a), yy + 16), str(y) + ("*" if y == D1.year else ""), bahn(52), WHITE, a)
        text(d, (1080 - L, yy + 12), lakh(YR[y] * c), bahn(64, "Bold SemiCondensed"), GREEN, a, "ra")
        run += YR[y] * c
    a = eo((lt - 0.4) / 0.4)
    d.line((P(L), P(1110), P(1080 - L), P(1110)), fill=mix(GOLD, a), width=max(1, P(2)))
    tracked(d, L, 1140, "TOTAL", bahn(28, "SemiBold"), GOLD, a, track=5)
    text(d, (1080 - L, 1120), lakh(run), bahn(110, "Bold SemiCondensed"), GREEN, a, "ra")
    rise(d, L, 1290, f"*{D1.year}: Jan–{D1:%b} only", segoe(28), GREY, lt, 2.4, dist=12)

def sc_rules(img, d, lt, dur):
    header(d, lt, "THE RULES", "Only 3 rules", "Every NIFTY expiry day")
    rows = [("12:30", "Enter at 12:30 PM", "on expiry day only"),
            ("SELL", "Sell the ₹20 Call + ₹20 Put", "the option closest to ₹20 on each side"),
            ("STOP", "Exit a leg if its price doubles", "otherwise hold till 3:29 PM")]
    for i, (key, line, sub) in enumerate(rows):
        a = eo((lt - 0.4 - i * 0.45) / 0.5)
        y = 520 + i * 250
        d.line((P(L), P(y), P(L + 900 * a), P(y)), fill=LINE, width=max(1, P(1)))
        text(d, (L, y + 50 + 16 * (1 - a)), key, bahn(64, "Bold SemiCondensed"), GOLD if i != 1 else GREEN, a)
        text(d, (L + 260, y + 50 + 16 * (1 - a)), line, segoe(38, True), WHITE, a)
        text(d, (L + 260, y + 112 + 16 * (1 - a)), sub, segoe(30), GREY, a)

def tile(d, x, y, w, lab, val, col, a):
    if a <= 0.01: return
    d.rounded_rectangle((P(x), P(y), P(x + w), P(y + 190)), radius=P(14), fill=mix(CARD, a), outline=mix(LINE, a), width=max(1, P(1)))
    tracked(d, x + 30, y + 30, lab, bahn(24, "SemiBold"), GREY, a, track=3)
    text(d, (x + 30, y + 72), val, bahn(78, "Bold SemiCondensed"), col, a)

def sc_stats(img, d, lt, dur):
    header(d, lt, "THE NUMBERS", f"{LOTS} lots · {N} expiries")
    tiles = [("WIN RATE", f"{J['win']:.1f}%", WHITE), ("EXPECTANCY RATIO", f"{J['exp_ratio']:.2f}", GREEN),
             ("AVG WIN", rs(J["avg_win"]), GREEN), ("AVG LOSS", rs(J["avg_loss"]), RED),
             ("SHARPE RATIO", f"{J['sharpe']:.2f}", GOLD), ("MAX DRAWDOWN", kfmt(J["max_dd"]), RED)]
    tw = 435
    for i, (lab, val, col) in enumerate(tiles):
        a = eo((lt - 0.4 - i * 0.3) / 0.45)
        x = L + (i % 2) * (tw + 30); y = 470 + (i // 2) * 220 + 16 * (1 - a)
        tile(d, x, y, tw, lab, val, col, a)
    rise(d, L, 1160, f"Every ₹1 lost brought back ₹{J['exp_ratio']:.2f}.", segoe(36, True), GOLD, lt, 2.6, dist=12)
    rise(d, L, 1215, f"Expectancy: {rs(J['expectancy'])} per expiry.", segoe(32), GREY, lt, 2.9, dist=12)

def sc_stop(img, d, lt, dur):
    header(d, lt, "ONE RULE", "The stop-loss saved it", f"Worst single day · {LOTS} lots")
    mx = abs(J["worst_nostop"])
    rows = [("Without stop-loss", J["worst_nostop"], RED, 0.5), ("With stop-loss", J["worst"], GREEN, 1.2)]
    for i, (lab, v, c, t0) in enumerate(rows):
        a = eo((lt - t0) / 0.4); g = eo((lt - t0 - 0.2) / 0.7); y = 560 + i * 260
        text(d, (L, y), lab, segoe(38, True), WHITE, a)
        ln = 900 * abs(v) / mx * g
        if ln > 1: d.rectangle((P(L), P(y + 70), P(L + ln), P(y + 150)), fill=mix(c if c == RED else (150, 110, 60), g))
        text(d, (L + max(ln, 0) + (16 if ln < 600 else -16), y + 78), lakh(v) if abs(v) >= 1e5 else kfmt(v),
             bahn(64, "Bold SemiCondensed"), WHITE, g, "la" if ln < 600 else "ra")
    rise(d, L, 1120, "Same trades. One rule.", bahn(64), GOLD, lt, 2.3)

def sc_close(img, d, lt, dur):
    k = eo(lt / 0.5); d.line((P(L), P(700), P(L + 70 * k), P(700)), fill=GOLD, width=max(1, P(4)))
    rise(d, L, 740, "Be the casino,", bahn(100, "Bold SemiCondensed"), GREEN, lt, 0.1)
    rise(d, L, 860, "not the gambler.", bahn(100, "Bold SemiCondensed"), WHITE, lt, 0.45)

SCENES = [(sc_hook, 4.2), (sc_flip, 4.2), (sc_curve, 5.5), (sc_years_stack, 4.0), (sc_rules, 5.0),
          (sc_stats, 6.8), (sc_stop, 5.0), (sc_close, 3.2)]
VOICE = "--voice" in sys.argv
VDIR = os.path.join(HERE, "results", "voice")
if VOICE:   # slide lengths fitted to the Andrew voice clips (build_voice.py)
    VT = json.load(open(os.path.join(VDIR, "andrew_timing.json")))
    SCENES = [(fn, d) for (fn, _), d in zip(SCENES, VT["scene_durs"])]
    OUT = OUT.replace("_60fps.mp4", "_60fps_voice.mp4")
TOTAL = sum(s for _, s in SCENES); XF = 0.3

def render_scene(fn, lt, dur):
    img = BG_IMG.copy(); fn(img, ImageDraw.Draw(img), lt, dur); footer(ImageDraw.Draw(img)); return img

def frame(t):
    acc = 0.0
    for i, (fn, dur) in enumerate(SCENES):
        if t < acc + dur or i == len(SCENES) - 1:
            lt = t - acc; img = render_scene(fn, lt, dur)
            if i > 0 and lt < XF:
                pfn, pdur = SCENES[i - 1]
                img = Image.blend(render_scene(pfn, pdur, pdur), img, eo(lt / XF))
            ImageDraw.Draw(img).rectangle((0, 0, int(W * t / TOTAL), max(1, P(3))), fill=GOLD)
            return img
        acc += dur


if "--clip" in sys.argv:   # render ONE scene (with its voice line) as a short review clip
    ci = int(sys.argv[sys.argv.index("--clip") + 1]); fn = SCENES[ci][0]
    if "--scene" in sys.argv: fn = globals()[sys.argv[sys.argv.index("--scene") + 1]]
    cd = float(sys.argv[sys.argv.index("--dur") + 1]) if "--dur" in sys.argv else SCENES[ci][1]
    path = os.path.join(HERE, "results", f"clip_{fn.__name__}_{W}x{H}.mp4"); FFX = imageio_ffmpeg.get_ffmpeg_exe()
    w = imageio_ffmpeg.write_frames(path + ".v.mp4", (W, H), fps=FPS, codec="libx264", quality=None, bitrate="24M",
                                    pix_fmt_out="yuv420p", macro_block_size=2, output_params=["-preset", "faster"])
    w.send(None)
    for i in range(int(cd * FPS)):
        w.send(np.asarray(render_scene(fn, i / FPS, cd)).tobytes())
    w.close()
    render_scene(fn, cd - 0.2, cd).save(os.path.join(PREV, f"clip_{fn.__name__}.png"))
    cmd = [FFX, "-y", "-i", path + ".v.mp4"]
    if VOICE:
        ms = int(VT["lead"] * 1000)
        cmd += ["-i", os.path.join(VDIR, f"andrew_line{ci}.mp3"), "-filter_complex",
                f"[1:a]adelay={ms}|{ms},apad,atrim=0:{cd:.3f},loudnorm=I=-14:TP=-1.5[a]", "-map", "0:v", "-map", "[a]", "-c:a", "aac", "-b:a", "192k"]
    subprocess.run(cmd + ["-c:v", "copy", "-movflags", "+faststart", path], check=True, capture_output=True)
    os.remove(path + ".v.mp4"); print("wrote", path); sys.exit(0)

nf = int(TOTAL * FPS)
RANGE = (int(sys.argv[sys.argv.index("--range") + 1]), int(sys.argv[sys.argv.index("--range") + 2])) if "--range" in sys.argv else None
JOBS = int(sys.argv[sys.argv.index("--jobs") + 1]) if "--jobs" in sys.argv else 1

if RANGE is None:
    starts = np.cumsum([0] + [s for _, s in SCENES])
    for i, (fn, dur) in enumerate(SCENES):
        frame(starts[i] + dur - 0.2).save(os.path.join(PREV, f"{i}_{fn.__name__}.png"))
    print(f"previews -> {PREV}  ({TOTAL:.1f} s)")
    if "--preview" in sys.argv: sys.exit(0)

def encode(path, a, b, tag=""):
    br = "6M" if SC < 0.9 else "24M" if SC < 1.5 else "80M"
    op = ["-preset", "faster", "-profile:v", "high"] + ([] if tag else ["-movflags", "+faststart"])
    w = imageio_ffmpeg.write_frames(path, (W, H), fps=FPS, codec="libx264", quality=None, bitrate=br,
                                    pix_fmt_out="yuv420p", macro_block_size=2, output_params=op)
    w.send(None)
    for i in range(a, b):
        w.send(np.asarray(frame(i / FPS)).tobytes())
        if (i - a) % 300 == 0: print(f"  {tag}frame {i}/{nf}", flush=True)
    w.close()

if RANGE is not None:
    encode(sys.argv[sys.argv.index("--range") + 3], RANGE[0], RANGE[1], tag=f"[{RANGE[0]}-{RANGE[1]}] ")
elif JOBS > 1:
    tmp = tempfile.mkdtemp(prefix="hzreel_"); edges = np.linspace(0, nf, JOBS + 1).astype(int); segs, procs = [], []
    base = [sys.executable, os.path.abspath(__file__)] + [x for x in sys.argv[1:] if x not in ("--jobs", str(JOBS))]
    for k in range(JOBS):
        seg = os.path.join(tmp, f"seg{k:02d}.mp4"); segs.append(seg)
        procs.append(subprocess.Popen(base + ["--range", str(edges[k]), str(edges[k + 1]), seg]))
    if any(p.wait() for p in procs): sys.exit("a render worker failed")
    lst = os.path.join(tmp, "list.txt")
    open(lst, "w").write("".join("file '" + x.replace("\\", "/") + "'\n" for x in segs))
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy",
                    "-movflags", "+faststart", OUT], check=True, capture_output=True)
else:
    encode(OUT, 0, nf)

if VOICE and RANGE is None:   # mix each line at its slide start (+lead), loudness -14 LUFS, mux into the video
    FFX = imageio_ffmpeg.get_ffmpeg_exe(); starts = np.cumsum([0] + [d for _, d in SCENES])[:-1]
    ins, chains = [], []
    for i, st in enumerate(starts):
        ins += ["-i", os.path.join(VDIR, f"andrew_line{i}.mp3")]
        ms = int(round((st + VT["lead"]) * 1000)); chains.append(f"[{i}:a]adelay={ms}|{ms}[a{i}]")
    n = len(starts)
    filt = ";".join(chains) + ";" + "".join(f"[a{i}]" for i in range(n)) + \
        f"amix=inputs={n}:normalize=0,apad,atrim=0:{TOTAL:.3f},loudnorm=I=-14:TP=-1.5:LRA=11[out]"
    track = os.path.join(VDIR, "andrew_track.m4a")
    subprocess.run([FFX, "-y", *ins, "-filter_complex", filt, "-map", "[out]", "-ar", "48000", "-c:a", "aac", "-b:a", "192k", track],
                   check=True, capture_output=True)
    silent = OUT.replace(".mp4", "_silent.mp4"); os.replace(OUT, silent)
    subprocess.run([FFX, "-y", "-i", silent, "-i", track, "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "copy",
                    "-shortest", "-movflags", "+faststart", OUT], check=True, capture_output=True)
    os.remove(silent)
print(f"wrote {OUT}  ({TOTAL:.1f} s, {nf} frames)")
