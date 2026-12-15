"""Alternative ALGO UPDATE card layouts (B, C, D) for the owner to choose from."""
import sys, os, datetime as dt
sys.stdout.reconfigure(encoding="utf-8")
import numpy as np
from PIL import Image, ImageDraw, ImageFont

DATE, PNL, CAP, HANDLE = "2026-12-14", 7159.75, 2500000, "@strategic_trdr"
HERE = os.path.dirname(os.path.abspath(__file__)); OUT = os.path.join(HERE, "results")
BG0, BG1 = (9, 10, 12), (18, 19, 23)
WHITE = (234, 234, 228); GREY = (126, 129, 136); LINE = (38, 40, 46); CARD = (21, 22, 27)
GREEN = (84, 190, 138); RED = (214, 96, 96); GOLD = (204, 170, 98)
FD = "C:/Windows/Fonts/"
up = PNL >= 0; COL = GREEN if up else RED; ROI = PNL / CAP * 100
day = dt.date.fromisoformat(DATE)
SIGN = "+" if up else "−"
PNL_S = f"{SIGN}₹{abs(PNL):,.0f}"; ROI_S = f"{SIGN}{abs(ROI):.2f}%"; CAP_S = f"₹{CAP / 1e5:.0f} L"
DATE_S = day.strftime("%d %b %Y").upper(); DOW = day.strftime("%A").upper()

def canvas(W, H, S):
    y = np.linspace(0, 1, H)[:, None]; arr = np.zeros((H, W, 3), np.float32)
    for i in range(3): arr[:, :, i] = BG1[i] * (1 - y) + BG0[i] * y
    yy, xx = np.mgrid[0:H, 0:W]
    arr *= (1 - 0.30 * (((xx - W / 2) / (W / 2)) ** 2 + ((yy - H / 2) / (H / 2)) ** 2) / 2)[:, :, None]
    img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8)); d = ImageDraw.Draw(img)
    for x in range(0, W, int(60 * S)): d.line((x, 0, x, H), fill=(15, 16, 19))
    for v in range(0, H, int(60 * S)): d.line((0, v, W, v), fill=(15, 16, 19))
    return img, d

def mk(S):
    P = lambda v: int(round(v * S))
    def bahn(sz, st="SemiBold SemiCondensed"):
        f = ImageFont.truetype(FD + "bahnschrift.ttf", P(sz)); f.set_variation_by_name(st); return f
    def segoe(sz, b=False): return ImageFont.truetype(FD + ("segoeuib.ttf" if b else "segoeuisl.ttf"), P(sz))
    return P, bahn, segoe

def ctext(d, cx, y, s, f, c): d.text((cx - d.textlength(s, font=f) / 2, y), s, font=f, fill=c)
def rtext(d, xr, y, s, f, c): d.text((xr - d.textlength(s, font=f), y), s, font=f, fill=c)

# ---------------- B: centered minimal (16:9)
def card_b():
    S = 1.5; W, H = int(1600 * S), int(900 * S); P, bahn, segoe = mk(S); img, d = canvas(W, H, S); cx = W / 2
    ctext(d, cx, P(90), "ALGO UPDATE", bahn(40, "Bold SemiCondensed"), GOLD)
    ctext(d, cx, P(145), f"{DATE_S}  ·  {DOW}", segoe(28), GREY)
    ctext(d, cx, P(230), PNL_S, bahn(250, "Bold SemiCondensed"), COL)
    ctext(d, cx, P(520), "S1 + S2  ·  NIFTY & SENSEX OPTIONS", segoe(30, True), WHITE)
    d.line((cx - P(330), P(600), cx + P(330), P(600)), fill=GOLD, width=P(2))
    for i, (lab, val, c) in enumerate([("CAPITAL", CAP_S, WHITE), ("RETURN ON CAPITAL", ROI_S, COL)]):
        x = cx + (i * 2 - 1) * P(190)
        ctext(d, x, P(630), lab, segoe(24, True), GREY)
        ctext(d, x, P(668), val, bahn(72, "Bold SemiCondensed"), c)
    ctext(d, cx, P(805), "100% algo  ·  live account  ·  verified P&L link in post", segoe(24), GREY)
    ctext(d, cx, P(845), f"{HANDLE}   ·   before charges · not advice", segoe(20), GREY)
    return img, "B_centered"

# ---------------- C: square 1:1 (big on phones)
def card_c():
    S = 1.35; W = H = int(1000 * S); P, bahn, segoe = mk(S); img, d = canvas(W, H, S); L, R = P(80), W - P(80)
    d.text((L, P(80)), "ALGO UPDATE", font=bahn(40, "Bold SemiCondensed"), fill=GOLD)
    rtext(d, R, P(84), DATE_S, bahn(36), WHITE)
    d.line((L, P(150), R, P(150)), fill=LINE, width=P(2))
    d.text((L, P(200)), "P&L TODAY  ·  S1 + S2", font=segoe(30, True), fill=GREY)
    d.text((L - P(6), P(240)), PNL_S, font=bahn(230, "Bold SemiCondensed"), fill=COL)
    rows = [("Capital", CAP_S, WHITE), ("Return on capital", ROI_S, COL), ("Markets", "NIFTY · SENSEX options", WHITE)]
    y = P(560)
    for lab, val, c in rows:
        d.text((L, y), lab, font=segoe(34), fill=GREY)
        rtext(d, R, y - P(8), val, bahn(50, "Bold SemiCondensed"), c)
        y += P(90); d.line((L, y - P(18), R, y - P(18)), fill=LINE, width=P(2))
    d.text((L, P(860)), "100% algo · live account · verified P&L link in post", font=segoe(24), fill=WHITE)
    d.text((L, P(902)), "Before charges. Education only, not advice.", font=segoe(20), fill=GREY)
    rtext(d, R, P(898), HANDLE, bahn(28), GOLD)
    return img, "C_square"

# ---------------- D: ROI-first, gold frame (16:9)
def card_d():
    S = 1.5; W, H = int(1600 * S), int(900 * S); P, bahn, segoe = mk(S); img, d = canvas(W, H, S)
    d.rounded_rectangle((P(40), P(40), W - P(40), H - P(40)), radius=P(28), outline=GOLD, width=P(3))
    L, R = P(110), W - P(110)
    d.text((L, P(95)), "ALGO UPDATE", font=bahn(36, "Bold SemiCondensed"), fill=GOLD)
    rtext(d, R, P(95), f"{DATE_S} · {day.strftime('%a').upper()}", bahn(36), WHITE)
    mid = W * 0.52
    d.text((L, P(220)), "RETURN ON CAPITAL", font=segoe(28, True), fill=GREY)
    d.text((L - P(6), P(260)), ROI_S, font=bahn(220, "Bold SemiCondensed"), fill=COL)
    d.line((mid, P(230), mid, P(560)), fill=LINE, width=P(2))
    x2 = mid + P(70)
    for i, (lab, val, c) in enumerate([("P&L TODAY", PNL_S, COL), ("CAPITAL", CAP_S, WHITE)]):
        y = P(230) + i * P(170)
        d.text((x2, y), lab, font=segoe(26, True), fill=GREY)
        d.text((x2, y + P(36)), val, font=bahn(96, "Bold SemiCondensed"), fill=c)
    d.text((L, P(620)), "S1 + S2  ·  NIFTY & SENSEX index options  ·  100% algo", font=segoe(30, True), fill=WHITE)
    d.line((L, P(700), R, P(700)), fill=LINE, width=P(2))
    d.text((L, P(730)), "Live account · verified P&L link in post", font=segoe(26), fill=GREY)
    d.text((L, P(775)), "Before charges. Education only, not investment advice.", font=segoe(22), fill=GREY)
    rtext(d, R, P(740), HANDLE, bahn(32), GOLD)
    return img, "D_roi_first"

for fn in (card_b, card_c, card_d):
    img, name = fn()
    f = os.path.join(OUT, f"variant_{name}.png"); img.save(f, optimize=True); print(f, img.size)
