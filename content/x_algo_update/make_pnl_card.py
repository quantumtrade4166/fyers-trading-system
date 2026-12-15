"""Daily X 'ALGO UPDATE' P&L card (charcoal / gold, same look as the reels).

Usage:
  python make_pnl_card.py --date 2026-12-14 --pnl 7159.75 --capital 2500000
Writes results/algo_update_{date}.png — square 1350x1350 by default, --wide for 2400x1350.
"""
import sys, os, argparse, datetime as dt
sys.stdout.reconfigure(encoding="utf-8")
import numpy as np
from PIL import Image, ImageDraw, ImageFont

ap = argparse.ArgumentParser()
ap.add_argument("--date", required=True)
ap.add_argument("--pnl", type=float, required=True)
ap.add_argument("--capital", type=float, required=True)
ap.add_argument("--capital-note", default="")
ap.add_argument("--handle", default="@strategic_trdr")
ap.add_argument("--wide", action="store_true", help="16:9 layout (default is square 1:1)")
a = ap.parse_args()

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "results"); os.makedirs(OUT, exist_ok=True)
SQ = not a.wide
SC = 1.35 if SQ else 1.5
W, H = (int(1000 * SC),) * 2 if SQ else (int(1600 * SC), int(900 * SC))
def P(v): return int(round(v * SC))

BG0, BG1 = (9, 10, 12), (18, 19, 23)
WHITE = (234, 234, 228); GREY = (126, 129, 136); LINE = (38, 40, 46); CARD = (21, 22, 27)
GREEN = (84, 190, 138); RED = (214, 96, 96); GOLD = (204, 170, 98)
FD = "C:/Windows/Fonts/"

def bahn(size, style="SemiBold SemiCondensed"):
    f = ImageFont.truetype(os.path.join(FD, "bahnschrift.ttf"), P(size)); f.set_variation_by_name(style); return f
def segoe(size, bold=False):
    return ImageFont.truetype(os.path.join(FD, "segoeuib.ttf" if bold else "segoeuisl.ttf"), P(size))

# background: vertical gradient + vignette + faint grid
y = np.linspace(0, 1, H)[:, None]
arr = np.zeros((H, W, 3), np.float32)
for i in range(3): arr[:, :, i] = BG1[i] * (1 - y) + BG0[i] * y
yy, xx = np.mgrid[0:H, 0:W]
arr *= (1 - 0.30 * (((xx - W / 2) / (W / 2)) ** 2 + ((yy - H / 2) / (H / 2)) ** 2) / 2)[:, :, None]
img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8)); d = ImageDraw.Draw(img)
for x in range(0, W, P(60)): d.line((x, 0, x, H), fill=(15, 16, 19))
for v in range(0, H, P(60)): d.line((0, v, W, v), fill=(15, 16, 19))

up = a.pnl >= 0
COL = GREEN if up else RED
roi = a.pnl / a.capital * 100
day = dt.date.fromisoformat(a.date)
L, R = (P(80), W - P(80)) if SQ else (P(90), W - P(90))

def rtext(xr, yv, s, f, c): d.text((xr - d.textlength(s, font=f), yv), s, font=f, fill=c)

if SQ:
    sign = "+" if up else "−"
    hf = bahn(36, "Bold SemiCondensed"); d.text((L, P(70)), "ALGO UPDATE", font=hf, fill=GOLD)
    hx = L + d.textlength("ALGO UPDATE", font=hf) + P(16)
    d.ellipse((hx, P(85), hx + P(18), P(103)), fill=COL)
    rtext(R, P(70), day.strftime("%d %b %Y").upper() + " · " + day.strftime("%a").upper(), bahn(36), WHITE)
    d.line((L, P(140), R, P(140)), fill=LINE, width=P(2))
    d.text((L, P(180)), "P&L TODAY  ·  S1 + S2", font=segoe(30, True), fill=GREY)
    pf = bahn(30, "Bold SemiCondensed"); ptxt = "GREEN DAY" if up else "RED DAY"
    pw = d.textlength(ptxt, font=pf) + P(70); px0 = R - pw
    d.rounded_rectangle((px0, P(172), R, P(228)), radius=P(28), outline=COL, width=P(3))
    d.ellipse((px0 + P(22), P(192), px0 + P(38), P(208)), fill=COL)
    d.text((px0 + P(48), P(181)), ptxt, font=pf, fill=COL)
    htxt = f"{sign}₹{abs(a.pnl):,.0f}"; hs = 230
    while hs > 120 and d.textlength(htxt, font=bahn(hs, "Bold SemiCondensed")) > (R - L):
        hs -= 5
    d.text((L - P(6), P(262) - P(hs) * 0.13), htxt, font=bahn(hs, "Bold SemiCondensed"), fill=COL)
    gap = P(28); tw = (R - L - gap) / 2
    tiles = [("CAPITAL", f"₹{a.capital / 1e5:.1f} L".replace(".0 L", " L"), WHITE, a.capital_note, L, P(560), L + tw),
             ("RETURN ON CAPITAL", f"{'+' if roi >= 0 else '−'}{abs(roi):.2f}%", COL, "", L + tw + gap, P(560), R)]
    for lab, val, c, note, x0, y0, x1 in tiles:
        d.rounded_rectangle((x0, y0, x1, y0 + P(190)), radius=P(18), fill=CARD, outline=LINE, width=P(2))
        d.rectangle((x0 + P(28), y0 + P(34), x0 + P(34), y0 + P(60)), fill=GOLD)
        d.text((x0 + P(46), y0 + P(30)), lab, font=segoe(26, True), fill=GREY)
        d.text((x0 + P(28), y0 + P(76)), val, font=bahn(84, "Bold SemiCondensed"), fill=c)
        if note: d.text((x0 + P(30), y0 + P(160)), note, font=segoe(20), fill=GREY)
    y0 = P(775)
    d.rounded_rectangle((L, y0, R, y0 + P(100)), radius=P(18), fill=CARD, outline=LINE, width=P(2))
    d.rectangle((L + P(28), y0 + P(37), L + P(34), y0 + P(63)), fill=GOLD)
    d.text((L + P(46), y0 + P(33)), "MARKETS", font=segoe(26, True), fill=GREY)
    rtext(R - P(30), y0 + P(20), "NIFTY · SENSEX  index options", bahn(50, "Bold SemiCondensed"), WHITE)
    d.text((L, P(905)), "100% algo · live Zerodha account · P&L screenshot attached", font=segoe(24), fill=WHITE)
    d.text((L, P(945)), "Before charges. Education only, not investment advice.", font=segoe(20), fill=GREY)
    rtext(R, P(915), a.handle, bahn(30), GOLD)
    f = os.path.join(OUT, f"algo_update_{a.date}.png"); img.save(f, optimize=True)
    print(f, img.size, f"roi={roi:.3f}%"); sys.exit(0)

# header
hf = bahn(34, "Bold SemiCondensed"); d.text((L, P(70)), "ALGO UPDATE", font=hf, fill=GOLD)
hx = L + d.textlength("ALGO UPDATE", font=hf) + P(18)
d.ellipse((hx, P(84), hx + P(18), P(102)), fill=COL)
rtext(R, P(70), day.strftime("%d %b %Y").upper() + "  ·  " + day.strftime("%a").upper(), bahn(34), WHITE)
d.line((L, P(140), R, P(140)), fill=LINE, width=P(2))

# hero number
d.text((L, P(185)), "P&L TODAY  ·  S1 + S2", font=segoe(30, True), fill=GREY)
sign = "+" if up else "−"
d.text((L - P(6), P(225)), f"{sign}₹{abs(a.pnl):,.0f}", font=bahn(210, "Bold SemiCondensed"), fill=COL)
# right-side status pill
pf = bahn(34, "Bold SemiCondensed"); ptxt = ("GREEN DAY" if up else "RED DAY")
pw = d.textlength(ptxt, font=pf) + P(80); px1 = R; px0 = R - pw; py0, py1 = P(300), P(370)
d.rounded_rectangle((px0, py0, px1, py1), radius=P(35), outline=COL, width=P(3))
d.ellipse((px0 + P(26), P(326), px0 + P(44), P(344)), fill=COL)
d.text((px0 + P(56), P(313)), ptxt, font=pf, fill=COL)
rtext(R, P(400), "LIVE ACCOUNT  ·  VERIFIED", segoe(24, True), GREY)

# three tiles
tiles = [("CAPITAL", f"₹{a.capital / 1e5:.1f} L".replace(".0 L", " L"), WHITE, a.capital_note),
         ("RETURN ON CAPITAL", f"{'+' if roi >= 0 else '−'}{abs(roi):.2f}%", COL, ""),
         ("MARKETS", "NIFTY · SENSEX", WHITE, "index options")]
gap = P(30); tw = (R - L - 2 * gap) / 3; ty0, ty1 = P(520), P(720)
for i, (lab, val, c, note) in enumerate(tiles):
    x0 = L + i * (tw + gap)
    d.rounded_rectangle((x0, ty0, x0 + tw, ty1), radius=P(18), fill=CARD, outline=LINE, width=P(2))
    d.rectangle((x0 + P(28), ty0 + P(36), x0 + P(34), ty0 + P(62)), fill=GOLD)
    d.text((x0 + P(48), ty0 + P(32)), lab, font=segoe(26, True), fill=GREY)
    fs = 76
    while d.textlength(val, font=bahn(fs, "Bold SemiCondensed")) > tw - P(56): fs -= 2
    d.text((x0 + P(28), ty0 + P(80) + P(76 - fs) // 2), val, font=bahn(fs, "Bold SemiCondensed"), fill=c)
    if note: d.text((x0 + P(30), ty0 + P(160)), note, font=segoe(22), fill=GREY)

# footer
d.line((L, P(770), R, P(770)), fill=LINE, width=P(2))
d.text((L, P(795)), "100% algo  ·  live Zerodha account  ·  P&L screenshot attached", font=segoe(28), fill=WHITE)
rtext(R, P(795), a.handle, bahn(30), GOLD)
d.text((L, P(840)), "Before charges. Education only, not investment advice.", font=segoe(22), fill=GREY)

f = os.path.join(OUT, f"algo_update_{a.date}.png")
img.save(f, optimize=True)
print(f, img.size, f"roi={roi:.3f}%")
