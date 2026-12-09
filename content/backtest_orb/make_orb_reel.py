"""Instagram Reel — 'ORB: Option BUYER vs SELLER' (serious / research-report look, same style as the 9:20 straddle reel).
Numbers come from results/orb_final_numbers.json + results/orb_final_trades.csv (made by orb_final_compare.py).
Usage: python make_orb_reel.py [--scale S] [--preview] [--jobs N]
  --scale 1 -> 1080x1920, 2 -> 2160x3840 (4K), 0.4444 -> 480x854 rough.  60 fps, silent."""
import sys, os, json, functools, subprocess, tempfile
sys.stdout.reconfigure(encoding="utf-8")
import numpy as np, pandas as pd
from PIL import Image, ImageDraw, ImageFont, ImageFilter
import imageio_ffmpeg

HERE = os.path.dirname(os.path.abspath(__file__))
SC = float(sys.argv[sys.argv.index("--scale") + 1]) if "--scale" in sys.argv else 1.0
W, H, FPS = int(round(1080 * SC / 2)) * 2, int(round(1920 * SC / 2)) * 2, 60
OUT = os.path.join(HERE, "results", f"reel_orb_buyer_vs_seller_{W}x{H}_60fps.mp4")
if "--out" in sys.argv: OUT = os.path.abspath(sys.argv[sys.argv.index("--out") + 1])
PREV = os.path.join(HERE, "results", "preview_reel"); os.makedirs(PREV, exist_ok=True)
LOT = 65
def P(v): return int(round(v * SC))

# ------------------------------------------------------------------ palette + type
BG0, BG1 = (9, 10, 12), (18, 19, 23)
WHITE = (234, 234, 228); GREY = (126, 129, 136); DIM = (46, 48, 54); LINE = (38, 40, 46); CARD = (19, 20, 24)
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
J = json.load(open(os.path.join(HERE, "results", "orb_final_numbers.json")))
TR = pd.read_csv(os.path.join(HERE, "results", "orb_final_trades.csv"), parse_dates=["date"])
B, S = J["stats"]["buy"], J["stats"]["sell"]
YB = {int(k): v for k, v in J["years"]["buy"].items()}; YS = {int(k): v for k, v in J["years"]["sell"].items()}
TH = J["theta"]
D0, D1 = pd.Timestamp(J["d0"]), pd.Timestamp(J["d1"])
PERIOD = f"{D0:%b %Y} – {D1:%b %Y}"
N = int(S["trades"])

def rs(n, sign=True):
    s = f"₹{abs(n):,.0f}"
    return (("+" if n > 0 else "−" if n < 0 else "") if sign else ("−" if n < 0 else "")) + s

def lakh(n):
    return ("+" if n > 0 else "−") + f"₹{abs(n) / 1e5:.2f}L"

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
    text(d, (L, 1530), "After brokerage, taxes & slippage", segoe(26), GREY)

# ------------------------------------------------------------------ scenes
def sc_hook(img, d, lt, dur):
    k = eo(lt / 0.6)
    d.line((P(L), P(470), P(L + 120 * k), P(470)), fill=GOLD, width=max(1, P(4)))
    rise(d, L, 500, "I backtested a strategy", segoe(46, True), WHITE, lt, 0.15)
    rise(d, L, 562, "on 5 years of NIFTY OPTIONS.", segoe(46, True), WHITE, lt, 0.25)
    rise(d, L, 680, "Option", bahn(96), GREY, lt, 0.4)
    rise(d, L, 780, "BUYER", bahn(150, "Bold SemiCondensed"), RED, lt, 0.55)
    rise(d, L, 950, "vs", bahn(70), GREY, lt, 0.8)
    rise(d, L, 1030, "SELLER", bahn(150, "Bold SemiCondensed"), GREEN, lt, 1.0)
    rise(d, L, 1220, f"Opening Range Breakout · {N} trades", segoe(36), GREY, lt, 1.4)
    rise(d, L, 1320, "Who makes money? Let's find out.", segoe(46, True), GOLD, lt, 1.9)

def sc_rules(img, d, lt, dur):
    header(d, lt, "THE SETUP", "One signal, two trades")
    rows = [("9:15–9:45", "Mark the high & low", "of NIFTY's first 30 minutes"),
            ("Break", "5-min candle closes outside", "above the high or below the low"),
            ("Buyer", "Buys the ATM option that way", "break up → buy ATM Call · down → buy ATM Put"),
            ("Seller", "Sells the ATM option opposite", "break up → sell ATM Put · down → sell ATM Call"),
            ("30%", "Stop-loss on the premium", "exit by 3:15 · no entries after 11:00")]
    for i, (key, line, sub) in enumerate(rows):
        a = eo((lt - 0.5 - i * 0.55) / 0.5)
        y = 470 + i * 196
        d.line((P(L), P(y), P(L + 900 * a), P(y)), fill=LINE, width=max(1, P(1)))
        kc = RED if key == "Buyer" else GREEN if key == "Seller" else GOLD
        text(d, (L, y + 40 + 16 * (1 - a)), key, bahn(54, "Bold SemiCondensed"), kc, a)
        text(d, (L + 300, y + 38 + 16 * (1 - a)), line, segoe(36, True), WHITE, a)
        text(d, (L + 300, y + 94 + 16 * (1 - a)), sub, segoe(28), GREY, a)
    a = eo((lt - 3.4) / 0.5)
    text(d, (L, 1410 + 16 * (1 - a)), "ATM = the strike price closest to NIFTY at entry", segoe(30, True), GOLD, a)

_EB, _ES = np.cumsum(TR.buy_rs.values), np.cumsum(TR.sell_rs.values)
CLO = min(0, _EB.min(), _ES.min()) * 1.12; CHI = max(_EB.max(), _ES.max()) * 1.12
CBOX = (L, 520, 1080 - L, 1000)

def cpts(eq, frac):
    x0, y0, x1, y1 = CBOX
    eq = np.concatenate([[0], eq]); n = max(2, int(1 + (len(eq) - 1) * frac))
    xs = x0 + (x1 - x0) * np.arange(len(eq)) / (len(eq) - 1); ys = y1 - (y1 - y0) * (eq - CLO) / (CHI - CLO)
    idx = list(range(0, n, max(1, len(eq) // 500))) + [n - 1]
    return [(xs[i], ys[i]) for i in idx], eq[n - 1]

def sc_curves(img, d, lt, dur):
    header(d, lt, "THE RESULT", "Total P&L, 1 lot", f"{N} trades · {PERIOD}")
    zy = CBOX[3] - (CBOX[3] - CBOX[1]) * (0 - CLO) / (CHI - CLO)
    for x in range(CBOX[0], CBOX[2], 22): d.line((P(x), P(zy), P(x + 10), P(zy)), fill=DIM, width=max(1, P(2)))
    text(d, (CBOX[2], zy + 8), "₹0", segoe(26), GREY, 1, "ra")
    f = eo((lt - 0.4) / 3.0)
    if lt > 0.4:
        pb, vb = cpts(_EB, f); ps, vs = cpts(_ES, f)
        glow_line(img, pb, RED, 5); glow_line(img, ps, GREEN, 5)
    else:
        vb = vs = 0
    d = ImageDraw.Draw(img); a = eo((lt - 0.4) / 0.4)
    for i, (lab, v, c) in enumerate([("SELLER", vs, GREEN), ("BUYER", vb, RED)]):
        x0 = L + i * 455
        tracked(d, x0, 1060, lab, bahn(26, "SemiBold"), c, a, track=4)
        text(d, (x0, 1096), lakh(v) if abs(v) >= 1e5 else rs(v), bahn(96, "Bold SemiCondensed"), c, a)
    rise(d, L, 1260, "Same entries. Same days. Opposite results.", segoe(34, True), GOLD, lt, 3.6, dist=12)

def sc_years(img, d, lt, dur):
    header(d, lt, "YEAR BY YEAR", "Seller on top, buyer below", "Total P&L per year · 1 lot")
    yrs = sorted(YS); mx = max(max(abs(v) for v in YS.values()), max(abs(v) for v in YB.values()))
    gw = 900 / len(yrs); bw = gw * 0.56; half = 150
    for k, (lab, Y, c, base, t0) in enumerate([("SELLER", YS, GREEN, 660, 0.4), ("BUYER", YB, RED, 1070, 1.3)]):
        a = eo((lt - t0) / 0.4)
        tracked(d, L, base - half - 44, lab, bahn(26, "SemiBold"), c, a, track=4)
        d.line((P(L), P(base), P(1080 - L), P(base)), fill=mix(DIM, a), width=max(1, P(2)))
        for i, y in enumerate(yrs):
            g = eo((lt - t0 - i * 0.12) / 0.5); v = Y[y]
            h = half * abs(v) / mx * g; x0 = L + i * gw + (gw - bw) / 2; col = c if v > 0 else (GREEN if c == RED and v > 0 else RED if v < 0 else c)
            col = GREEN if v > 0 else RED
            if h > 1: d.rectangle((P(x0), P(base - h if v > 0 else base), P(x0 + bw), P(base if v > 0 else base + h)), fill=mix(col, g))
            ty = base - h - 40 if v > 0 else base + h + 8
            text(d, (x0 + bw / 2, ty), ("+" if v > 0 else "-") + f"{abs(v) / 1000:.0f}k", bahn(28, "Bold SemiCondensed"), WHITE, g, "ma")
    for i, y in enumerate(yrs):
        lab = str(y) + ("*" if y in (D0.year, D1.year) else "")
        text(d, (L + i * gw + gw / 2, 1290), lab, bahn(30), GREY, eo((lt - 0.4) / 0.5), "ma")
    sp = sum(1 for v in YS.values() if v > 0); bp = sum(1 for v in YB.values() if v > 0)
    rise(d, L, 1350, f"Seller green in {sp} of {len(yrs)} years · Buyer in {bp}", segoe(34, True), GOLD, lt, 2.4, dist=12)
    rise(d, L, 1402, f"*{D0.year} from {D0:%b}, {D1.year} to {D1:%b}", segoe(26), GREY, lt, 2.6, dist=12)

def sc_stats(img, d, lt, dur):
    header(d, lt, "THE NUMBERS", "Per trade, 1 lot")
    rows = [("Win rate", f"{B['win']:.0f}%", f"{S['win']:.0f}%"),
            ("Avg win", rs(B["avg_win"]), rs(S["avg_win"])),
            ("Avg loss", rs(B["avg_loss"]), rs(S["avg_loss"])),
            ("Avg win ÷ avg loss", f"{B['payoff']:.2f}", f"{S['payoff']:.2f}"),
            ("Expectancy / trade", rs(B["expectancy"]), rs(S["expectancy"])),
            ("Profit factor", f"{B['pf']:.2f}", f"{S['pf']:.2f}")]
    a0 = eo((lt - 0.3) / 0.4)
    tracked(d, 560, 470, "BUYER", bahn(26, "SemiBold"), RED, a0, track=4)
    tracked(d, 800, 470, "SELLER", bahn(26, "SemiBold"), GREEN, a0, track=4)
    for i, (lab, bv, sv) in enumerate(rows):
        a = eo((lt - 0.5 - i * 0.35) / 0.4); y = 520 + i * 122
        d.line((P(L), P(y), P(L + 900 * a), P(y)), fill=LINE, width=max(1, P(1)))
        hi = i == 4
        text(d, (L, y + 38), lab, segoe(34, hi), WHITE if hi else GREY, a)
        text(d, (560, y + 28), bv, bahn(56, "Bold SemiCondensed"), RED if hi else WHITE, a)
        text(d, (800, y + 28), sv, bahn(56, "Bold SemiCondensed"), GREEN if hi else WHITE, a)
    rise(d, L, 1290, "The seller wins less often — and still wins.", segoe(34, True), GOLD, lt, 3.0, dist=12)

def ratio_block(d, lt, t0, X, y, big):
    pw, pl = X["win"] / 100, 1 - X["win"] / 100
    num, den = pw * X["avg_win"], pl * -X["avg_loss"]; r = num / den
    c = GREEN if r > 1 else RED
    a1, a2, a3 = (eo((lt - t0 - k * 0.5) / 0.45) for k in range(3))
    fs = 56 if big else 44
    text(d, (L, y), f"{pw:.2f} × {rs(X['avg_win'], False)}", bahn(fs, "Bold SemiCondensed"), WHITE, a1)
    text(d, (L + 470, y + 6), f"= {rs(num, False)}", bahn(fs, "Bold SemiCondensed"), WHITE, a1)
    d.line((P(L), P(y + fs + 24), P(L + 680 * a2), P(y + fs + 24)), fill=mix(GREY, a2), width=max(1, P(2)))
    text(d, (L, y + fs + 40), f"{pl:.2f} × {rs(-X['avg_loss'], False)}", bahn(fs, "Bold SemiCondensed"), WHITE, a2)
    text(d, (L + 470, y + fs + 46), f"= {rs(den, False)}", bahn(fs, "Bold SemiCondensed"), WHITE, a2)
    text(d, (1080 - L, y + fs - 20), f"{r:.2f}", bahn(110 if big else 84, "Bold SemiCondensed"), c, a3, "ra")
    return r

def sc_expect(img, d, lt, dur):
    header(d, lt, "EXPECTANCY RATIO", "Above 1 = it makes money", "(chance of win × avg win) ÷ (chance of loss × avg loss)")
    a = eo((lt - 0.4) / 0.4)
    tracked(d, L, 480, "SELLER", bahn(26, "SemiBold"), GREEN, a, track=4)
    rs_ = ratio_block(d, lt, 0.6, S, 530, True)
    a = eo((lt - 2.4) / 0.4)
    tracked(d, L, 820, "BUYER", bahn(26, "SemiBold"), RED, a, track=4)
    rb = ratio_block(d, lt, 2.6, B, 870, False)
    rise(d, L, 1120, f"Seller: every ₹1 lost brings back ₹{rs_:.2f}.", segoe(34, True), GOLD, lt, 4.3, dist=12)
    rise(d, L, 1172, f"Buyer: every ₹1 lost brings back ₹{rb:.2f}.", segoe(34, True), GREY, lt, 4.6, dist=12)

def sc_why(img, d, lt, dur):
    k = eo(lt / 0.5); d.line((P(L), P(720), P(L + 70 * k), P(720)), fill=GOLD, width=max(1, P(4)))
    rise(d, L, 750, "So why does the seller win?", bahn(76), WHITE, lt, 0.1)
    kk = eo((lt - 0.6) / 0.5); dy = 24 * (1 - kk)
    text(d, (L, 860 + dy), "Theta", bahn(150, "Bold SemiCondensed"), GOLD, kk)
    tw = d.textlength("Theta", font=bahn(150, "Bold SemiCondensed")) / SC
    text(d, (L + tw + 30, 858 + dy), "(θ)", segoe(130, True), GOLD, kk)
    rise(d, L, 1060, "The price of time in an option.", segoe(40), GREY, lt, 1.0)

# theta maths: ATM option ≈ 0.4 × NIFTY × IV × √(days/365)
SPOT, IV = 24000, 0.13
def atm(days): return 0.4 * SPOT * IV * np.sqrt(days / 365)
TDAYS = [4, 3, 2, 1, 0]

def sc_theta_math(img, d, lt, dur):
    header(d, lt, "THETA · THE MATHS", "Time eats option price", "ATM option ≈ 0.4 × NIFTY × IV × √(days ÷ 365)")
    a = eo((lt - 0.5) / 0.5)
    text(d, (L, 470), f"NIFTY {SPOT:,} · IV 13% · NIFTY does not move", segoe(30), WHITE, a)
    # decay curve
    x0, y0, x1, y1 = L + 20, 560, 1080 - L - 20, 900
    ts = np.linspace(4, 0, 200); vs = atm(ts); f = eo((lt - 0.8) / 2.4); n = max(2, int(len(ts) * f))
    pts = [(x0 + (x1 - x0) * (4 - t) / 4, y1 - (y1 - y0) * v / atm(4)) for t, v in zip(ts[:n], vs[:n])]
    d.line((P(x0), P(y1), P(x1), P(y1)), fill=DIM, width=max(1, P(2)))
    if lt > 0.8: glow_line(img, pts, GOLD, 5)
    d = ImageDraw.Draw(img)
    for i, t in enumerate(TDAYS):
        g = eo((lt - 0.8 - i * 0.45) / 0.4); xx = x0 + (x1 - x0) * (4 - t) / 4
        text(d, (xx, y1 + 16), f"{t}d" if t else "expiry", segoe(26), GREY, g, "ma")
        text(d, (xx - (40 if t == 0 else 0), y1 - (y1 - y0) * atm(t) / atm(4) - 50), f"₹{atm(t):.0f}", bahn(38, "Bold SemiCondensed"), WHITE, g, "ma")
    lost = atm(4) - atm(3)
    a = eo((lt - 3.4) / 0.5)
    text(d, (L, 1000), f"4 days → 3 days:  ₹{atm(4):.0f} → ₹{atm(3):.0f}", bahn(52, "Bold SemiCondensed"), WHITE, a)
    text(d, (L, 1075), f"−₹{lost:.0f} a day  ×  65 qty  =  −₹{lost * LOT:,.0f} per lot", bahn(52, "Bold SemiCondensed"), GREEN, a)
    rise(d, L, 1175, "The buyer pays this every day. The seller collects it.", segoe(32, True), GOLD, lt, 4.2, dist=12)
    rise(d, L, 1225, f"And it speeds up: the last day costs ₹{atm(1):.0f}.", segoe(30), GREY, lt, 4.6, dist=12)

def sc_theta_real(img, d, lt, dur):
    header(d, lt, "THETA · IN REAL DATA", "When NIFTY goes nowhere", f"{TH['flat_days']} days NIFTY ended within ±0.15% of its 10:00 level")
    a = eo((lt - 0.5) / 0.5)
    tracked(d, L, 500, "ATM OPTION · 10:00 TO 3:15", bahn(26, "SemiBold"), GREY, a, track=4)
    text(d, (L, 540), f"₹{TH['p0']:.0f}  →  ₹{TH['p1']:.0f}", bahn(110, "Bold SemiCondensed"), WHITE, a)
    text(d, (L, 680), f"−{TH['drop_pct']:.0f}% in 5 hours. Price did not move.", segoe(38, True), GREEN, a)
    lab = {0: "Expiry day", 1: "1 day left", 2: "2 days left", 3: "3 days left", 4: "4+ days left"}
    bd = {int(k): v for k, v in TH["by_dte"].items()}; mx = max(bd.values())
    for i, k in enumerate(sorted(bd)):
        g = eo((lt - 1.2 - i * 0.18) / 0.5); y = 800 + i * 100; ln = 520 * bd[k] / mx * g
        text(d, (L, y + 18), lab[k], segoe(32, k == 0), WHITE if k == 0 else GREY, g)
        if ln > 1: d.rectangle((P(L + 300), P(y + 10), P(L + 300 + ln), P(y + 70)), fill=mix(GREEN, g))
        text(d, (L + 300 + ln + 14, y + 16), f"−{bd[k]:.0f}%", bahn(40, "Bold SemiCondensed"), WHITE, g)
    rise(d, L, 1330, "Closer to expiry, faster the decay.", segoe(32, True), GOLD, lt, 2.6, dist=12)

def sc_close(img, d, lt, dur):
    k = eo(lt / 0.5); d.line((P(L), P(600), P(L + 70 * k), P(600)), fill=GOLD, width=max(1, P(4)))
    tracked(d, L, 622, "MY TAKEAWAY", bahn(30, "SemiBold"), GOLD, k)
    rise(d, L, 680, "The buyer needs NIFTY", bahn(78), WHITE, lt, 0.1)
    rise(d, L, 770, "to move. Fast.", bahn(78), RED, lt, 0.35)
    rise(d, L, 900, "The seller needs NIFTY", bahn(78), WHITE, lt, 0.8)
    rise(d, L, 990, "to stay — or move slowly.", bahn(78), GREEN, lt, 1.05)

SCENES = [(sc_hook, 4.6), (sc_rules, 6.8), (sc_curves, 6.5), (sc_years, 5.5), (sc_stats, 6.8), (sc_expect, 7.0),
          (sc_why, 3.0), (sc_theta_math, 8.0), (sc_theta_real, 6.0), (sc_close, 4.2)]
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
    tmp = tempfile.mkdtemp(prefix="orbreel_"); edges = np.linspace(0, nf, JOBS + 1).astype(int); segs, procs = [], []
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
print(f"wrote {OUT}  ({TOTAL:.1f} s, {nf} frames)")
