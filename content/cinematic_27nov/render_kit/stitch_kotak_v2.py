"""Stitch native-resolution Kotak Neo positions captures (final 27-Nov, 42 rows) into header + tall body."""
import glob, os, numpy as np
from PIL import Image
SRC = r"C:\Users\PC\.claude\projects\G--fyers-data-pipeline\f5c5a164-c198-41ad-8e93-19ad1ad01a2c\tool-results"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "kotak_v2")
CHAIN = [("br3dyd", 0), ("inx3di", 3), ("ouhtnx", 6), ("qr0vah", 9), ("k6ielf", 12), ("4xny10", 15),
         ("1tyion", 18), ("zc1588", 21), ("ivdyzw", 24)]
Y0, Y1 = 214, 812
load = lambda s: np.asarray(Image.open(glob.glob(SRC + rf"\*{s}.png")[0]).convert("RGB")).astype(np.float32)
fr = [(s, t, load(s)) for s, t in CHAIN]
print("size", fr[0][2].shape)
def gray(a): return a[Y0:Y1, 40:1300].mean(2)
offs = [0]
for (sa, ta, a), (sb, tb, b) in zip(fr, fr[1:]):
    A, B = gray(a), gray(b); n0 = Y1 - Y0
    rng = range(250, 350) if (tb - ta) == 3 and sb != "ivdyzw" else range(0, n0 - 80)
    best = min((np.abs(A[d:] - B[:n0 - d]).mean(), d) for d in rng)
    offs.append(offs[-1] + best[1]); print(sb, "shift", best[1], "err", round(best[0], 2))
total = offs[-1] + (Y1 - Y0)
canvas = np.zeros((total, fr[0][2].shape[1], 3), np.float32)
for (s, t, a), o in zip(fr, offs): canvas[o:o + (Y1 - Y0)] = a[Y0:Y1]
Image.fromarray(canvas.astype(np.uint8)).save(os.path.join(OUT, "body.png"))
Image.fromarray(fr[0][2][:Y0].astype(np.uint8)).save(os.path.join(OUT, "header.png"))
print("body", canvas.shape)
