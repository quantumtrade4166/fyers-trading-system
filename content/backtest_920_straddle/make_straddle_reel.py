"""Instagram Reel: 'I backtested the famous 9:20 straddle on 5 years of NIFTY'.
1080x1920, 60 fps, silent (trending audio added in the Instagram app).
All numbers are read from results/straddle_920_daily.csv (made by straddle_920.py)."""
import sys, os
sys.stdout.reconfigure(encoding="utf-8")
import numpy as np, pandas as pd
from PIL import Image, ImageDraw, ImageFont
import imageio_ffmpeg

HERE = os.path.dirname(os.path.abspath(__file__))
W, H, FPS = 1080, 1920, 60
OUT = os.path.join(HERE, "results", "reel_920_straddle_1080x1920_60fps.mp4")
PREV = os.path.join(HERE, "results", "preview"); os.makedirs(PREV, exist_ok=True)

BG = (7, 9, 15); WHITE = (245, 247, 250); GREY = (120, 128, 145); DIM = (60, 66, 80)
GREEN = (0, 230, 140); RED = (255, 80, 100); YEL = (255, 210, 60)
F = "C:/Windows/Fonts/"
def font(bold, size): return ImageFont.truetype(F + ("segoeuib.ttf" if bold else "segoeui.ttf"), size)

# ------------------------------------------------------------------ data
r = pd.read_csv(os.path.join(HERE, "results", "straddle_920_daily.csv"), parse_dates=["date"])
allp = r.pnl_pts.values
exp = r[r.dte == 0].pnl_pts.values
def pf(x): return x[x > 0].sum() / -x[x <= 0].sum()
N_DAYS, N_EXP = len(r), len(exp)
TOT_ALL, TOT_EXP, TOT_NON = allp.sum(), exp.sum(), r[r.dte != 0].pnl_pts.sum()
PF_ALL, PF_EXP, PF_NON = pf(allp), pf(exp), pf(r[r.dte != 0].pnl_pts.values)
YEARS_POS = int((r[r.dte == 0].groupby(r.date.dt.year).pnl_pts.sum() > 0).sum())
N_YEARS = r.date.dt.year.nunique()
D0, D1 = r.date.min(), r.date.max()
_e1, _e2 = np.cumsum(allp), np.cumsum(exp)
LO = min(0, _e1.min(), _e2.min()) - 80; HI = max(_e1.max(), _e2.max()) + 80
dte_b = r.assign(b=r.dte.clip(upper=4)).groupby("b").pnl_pts.mean()
print(f"days {N_DAYS} | all {TOT_ALL:.0f} pts PF {PF_ALL:.2f} | expiry {N_EXP} days {TOT_EXP:.0f} pts PF {PF_EXP:.2f} "
      f"| non-expiry {TOT_NON:.0f} PF {PF_NON:.2f} | expiry +ve years {YEARS_POS}/{N_YEARS}")
print(dte_b.round(2).to_dict())

def fmt(n):
    s = f"{abs(n):,.0f}"
    return ("+" if n > 0 else "−" if n < 0 else "") + s

def ease(x): x = min(max(x, 0.0), 1.0); return 1 - (1 - x) ** 3

# ------------------------------------------------------------------ drawing helpers
def ctext(d, y, txt, f, fill, a=1.0):
    w = d.textlength(txt, font=f)
    col = tuple(int(BG[i] + (fill[i] - BG[i]) * a) for i in range(3))
    d.text(((W - w) / 2, y), txt, font=f, fill=col)

def footer(d):
    f = font(False, 30)
    ctext(d, H - 400, f"NIFTY weekly options · {D0:%b %Y} – {D1:%b %Y} · {N_DAYS:,} days", f, GREY)
    ctext(d, H - 355, "After charges + slippage · Education only, not advice", f, GREY)

def curve(d, vals, box, n_show, col, width=6, lo=None, hi=None):
    x0, y0, x1, y1 = box
    eq = np.concatenate([[0], np.cumsum(vals)])
    lo = eq.min() if lo is None else lo; hi = eq.max() if hi is None else hi
    n = max(2, int(n_show))
    xs = x0 + (x1 - x0) * np.arange(len(eq)) / (len(eq) - 1)
    ys = y1 - (y1 - y0) * (eq - lo) / (hi - lo)
    pts = list(zip(xs[:n], ys[:n]))
    d.line(pts, fill=col, width=width, joint="curve")
    d.ellipse((pts[-1][0] - 10, pts[-1][1] - 10, pts[-1][0] + 10, pts[-1][1] + 10), fill=col)
    zy = y1 - (y1 - y0) * (0 - lo) / (hi - lo)
    return eq[n - 1], zy

def zero_line(d, box, zy):
    x0, _, x1, _ = box
    for x in range(x0, x1, 24):
        d.line((x, zy, x + 12, zy), fill=DIM, width=2)

# ------------------------------------------------------------------ scenes (seconds)
S = [("hook", 3.0), ("rules", 3.5), ("all", 5.0), ("turn", 1.8), ("expiry", 5.0), ("dte", 4.5), ("lesson", 3.5)]
TOTAL = sum(s for _, s in S)
BOX = (110, 600, 970, 1180)

def frame(t):
    img = Image.new("RGB", (W, H), BG); d = ImageDraw.Draw(img)
    acc = 0
    for name, dur in S:
        if t < acc + dur: break
        acc += dur
    lt = t - acc; p = lt / dur; a = ease(lt / 0.35)

    if name == "hook":
        ctext(d, 640, "I backtested the famous", font(True, 72), WHITE, a)
        ctext(d, 740, "9:20 straddle", font(True, 130), YEL, ease((lt - 0.25) / 0.35))
        ctext(d, 910, "on 5 years of NIFTY", font(True, 72), WHITE, ease((lt - 0.5) / 0.35))
    elif name == "rules":
        ctext(d, 520, "The rules (public)", font(True, 64), YEL, a)
        lines = ["09:20 → sell ATM call + ATM put", "25% stop-loss on each leg", "Close everything at 15:15"]
        for i, L in enumerate(lines):
            ctext(d, 700 + i * 120, L, font(False, 56), WHITE, ease((lt - 0.3 - i * 0.45) / 0.35))
    elif name == "all":
        ctext(d, 380, "Every day for 5 years", font(True, 64), WHITE, a)
        n = 1 + (len(allp)) * ease(p / 0.75)
        v, zy = curve(d, allp, BOX, n, GREY, lo=LO, hi=HI)
        zero_line(d, BOX, zy)
        curve(d, allp, BOX, n, GREY, lo=LO, hi=HI)
        ctext(d, 1250, f"{fmt(v)} pts", font(True, 96), WHITE)
        ctext(d, 1375, f"Profit factor {PF_ALL:.2f} — barely above zero", font(False, 46), GREY, ease((p - 0.75) / 0.1))
    elif name == "turn":
        ctext(d, 820, "But one day", font(True, 96), WHITE, a)
        ctext(d, 950, "is different…", font(True, 96), YEL, ease((lt - 0.4) / 0.35))
    elif name == "expiry":
        ctext(d, 380, "Expiry day only", font(True, 72), GREEN, a)
        zero_line(d, BOX, curve(d, allp, BOX, len(allp) + 1, DIM, width=4, lo=LO, hi=HI)[1])
        n = 1 + len(exp) * ease(p / 0.75)
        v, _ = curve(d, exp, BOX, n, GREEN, lo=LO, hi=HI)
        ctext(d, 1250, f"{fmt(v)} pts", font(True, 96), GREEN)
        ctext(d, 1375, f"Profit factor {PF_EXP:.2f} · green {YEARS_POS} of {N_YEARS} years", font(False, 46), WHITE, ease((p - 0.75) / 0.1))
        ctext(d, 1440, f"Only {N_EXP} of {N_DAYS:,} days", font(False, 46), GREY, ease((p - 0.8) / 0.1))
    elif name == "dte":
        ctext(d, 380, "Avg points per day", font(True, 64), WHITE, a)
        ctext(d, 500, "by days left to expiry", font(False, 48), GREY, a)
        labels = ["Expiry", "1 day", "2 days", "3 days", "4+ days"]
        vals = [dte_b.get(k, 0.0) for k in range(5)]
        mx = max(abs(v) for v in vals)
        zx = 560; half = 380
        for i, (L, v) in enumerate(zip(labels, vals)):
            y = 690 + i * 150
            g = ease((lt - 0.2 - i * 0.25) / 0.4)
            ln = half * abs(v) / mx * g
            col = GREEN if v > 0 else RED
            x0, x1 = (zx, zx + ln) if v > 0 else (zx - ln, zx)
            d.rounded_rectangle((x0, y, x1 + 1, y + 90), radius=12, fill=col)
            d.text((80, y + 14), L, font=font(i == 0, 50), fill=WHITE if i == 0 else GREY)
            num = f"{v:+.1f}"
            fx = x1 + 18 if v > 0 else x0 - 18 - d.textlength(num, font=font(True, 44))
            if v < 0 and fx < 330: fx = x1 + 18
            d.text((fx, y + 18), num, font=font(True, 44), fill=WHITE)
        d.line((zx, 670, zx, 1430), fill=DIM, width=3)
    elif name == "lesson":
        ctext(d, 640, "Same strategy.", font(True, 86), WHITE, a)
        ctext(d, 760, "Different day.", font(True, 86), WHITE, ease((lt - 0.3) / 0.35))
        ctext(d, 900, "Timing is the edge.", font(True, 86), YEL, ease((lt - 0.7) / 0.35))
        ctext(d, 1150, "Save this + follow for the next backtest", font(False, 46), GREY, ease((lt - 1.2) / 0.35))
    footer(d)
    return img

# ------------------------------------------------------------------ render
for name, ts in [("hook", 1.5), ("all", 11.0), ("expiry", 18.0), ("dte", 22.0), ("lesson", 25.5)]:
    frame(ts).save(os.path.join(PREV, f"{name}.png"))
w = imageio_ffmpeg.write_frames(OUT, (W, H), fps=FPS, codec="libx264", quality=None, bitrate="16M",
                                pix_fmt_out="yuv420p", macro_block_size=8,
                                output_params=["-preset", "slow", "-profile:v", "high", "-movflags", "+faststart"])
w.send(None)
nf = int(TOTAL * FPS)
for i in range(nf):
    w.send(np.asarray(frame(i / FPS)).tobytes())
w.close()
print(f"wrote {OUT}  ({TOTAL:.1f} s, {nf} frames)")
