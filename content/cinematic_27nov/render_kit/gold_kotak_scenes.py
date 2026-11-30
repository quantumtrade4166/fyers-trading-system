"""Cinematic 4K scenes — Gold MTM time-lapse + Kotak positions panel (27-Nov-2026).
Gold: real live MTM from the MCX terminal (mtm_live_2026-11-27.json, Kotak P, live orders).
Kotak: real Kotak Neo positions screenshots, stitched (kotak/header.png + kotak/body.png).

  python gold_kotak_scenes.py preview 3 7 11 15
  python gold_kotak_scenes.py video out.mp4
"""
import sys, os, json, math, datetime as dt
sys.stdout.reconfigure(encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(HERE, "..", "pylib"))
import numpy as np
import os as _os
if _os.environ.get("REEL_ENGINE") == "skia":
    import cairo_skia as cairo
else:
    try:
        import cairo
    except ImportError:
        import cairo_skia as cairo
from PIL import Image, ImageFilter, ImageEnhance
import nifty_scenes as N
from nifty_scenes import W, H, BAR, FPS, ease, seg, lerp, hexc, text, inr, post, new_surfaces, background

GOLD = "#f2c14e"
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
m = json.load(open(os.path.join(N.RAW, "mtm_live_2026-11-27.json"), encoding="utf-8"))
def ist(t): return dt.datetime.fromtimestamp(t, IST)
# final day result = realized P&L of the live book (all flat at 23:15); closes the MTM curve
_book = json.load(open(os.path.join(N.RAW, "live_book_2026-11-27.json"), encoding="utf-8"))
G_FINAL = round(sum(p["realized"] for p in _book["positions"].values()))
assert not any(p["net"] for p in _book["positions"].values()), "gold book not flat"
_last = max(o.get("t_done") or o["t0"] for o in _book["orders"])
G_T = np.array([p[0] for p in m] + [_last]); G_V = np.array([p[1] for p in m] + [G_FINAL], float)
# CE/PE quote imbalance % = (CE - PE) / (CE + PE), logged by the terminal with every MTM sample
G_I = np.array([(p[3].get("imb") if len(p) > 3 and p[3] and p[3].get("imb") is not None else np.nan) for p in m] + [np.nan], float)
G_I[np.abs(G_I) >= 99.9] = np.nan          # one side not open yet (entry/exit transition) -> gap
G_END_LABEL = ist(_last).strftime("%H:%M")

class BoxCam(N.Cam):
    """N.Cam with its own vertical box (y0px..y1px on screen)."""
    def __init__(s, x0, x1, y0, y1, py0, py1): super().__init__(x0, x1, y0, y1); s.py0, s.py1 = py0, py1
    def Y(s, p): return s.py1 - (p - s.y0) / (s.y1 - s.y0) * (s.py1 - s.py0)
MTM_PY0, MTM_PY1 = N.PY0, N.PY1                  # MTM chart box
IMB_PY0, IMB_PY1 = H - BAR - 430, H - BAR - 150    # quote-imbalance strip
IMB_COL = "#7fd6e8"
SHOW_IMB_STRIP = False

# ------------------------------------------------------------------ quote gap (bid-ask %) data
# CE/PE Imbalance engine, GOLD book history (market data, 2 samples/s): sp = gap % of mid for
# [ATM CE, CE+1, CE+2, ATM PE, PE-1, PE-2]. Shown: ATM + OTM1 of each side, 20:45 -> 22:45, 30-s medians + 5-point rolling mean.
Q_FROM, Q_TO, Q_LIMIT = "20:45", "22:45", 3.0            # 3% = the engine's liquidity guard (max_spread_pct)
def _qload():
    day = dt.datetime(2026, 11, 27, tzinfo=IST)
    a = day.replace(hour=int(Q_FROM[:2]), minute=int(Q_FROM[3:])).timestamp(); b = day.replace(hour=int(Q_TO[:2]), minute=int(Q_TO[3:])).timestamp()
    buckets = {}
    for line in open(os.path.join(N.RAW, "cepe_GOLD_quote.jsonl"), encoding="utf-8"):
        r = json.loads(line); t = r["t"]
        if a <= t <= b and r.get("sp") and len(r["sp"]) == 6:
            buckets.setdefault(int((t - a) // 30), []).append([np.nan if v is None else v for v in r["sp"]])
    ks = sorted(buckets)
    T = np.array([a + 30 * k + 15 for k in ks]); V = np.array([np.nanmedian(np.array(buckets[k], float), 0) for k in ks])
    Vs = V.copy()                                       # light centred rolling mean (5 x 30 s) so it reads at speed
    for i in range(len(V)):
        Vs[i] = np.nanmean(V[max(0, i - 2):i + 3], 0)
    V = Vs
    return T, V, a, b
Q_T, Q_V, Q_A, Q_B = _qload()
CE_COL, CE2_COL, PE_COL, PE2_COL = "#8ef0b4", "#4fbf82", "#ff5c6c", "#c2414f"
_w = np.abs(np.diff(G_V, prepend=G_V[0])) + 6.0
G_PACE = np.cumsum(_w); G_PACE = (G_PACE - G_PACE[0]) / (G_PACE[-1] - G_PACE[0])
def pace_time(u):          # progress 0..1 -> timestamp, more screen time where MTM moves
    return float(np.interp(u, G_PACE, G_T))

# ------------------------------------------------------------------ gold MTM time-lapse
def gold_frame(t, dur):
    s, cr, ts, tc = new_surfaces(); background(cr, warm=1.0)
    draw_end = dur - 2.6
    hp = ease(seg(t, 0.4, draw_end)) ** 1.05
    head_t = pace_time(hp)
    k = max(2, int(np.searchsorted(G_T, head_t)))
    tt, vv = G_T[:k], G_V[:k]
    pb = ease(seg(t, draw_end - 0.8, draw_end + 1.0))
    win = 95 * 60
    fx1 = head_t + win * 0.22; fx0 = fx1 - win
    x0, x1 = lerp(fx0, G_T[0] - 400, pb), lerp(fx1, G_T[-1] + 400, pb)
    vis = G_V[(G_T >= x0) & (G_T <= head_t)]
    if len(vis) < 2: vis = G_V[:2]
    lo_all, hi_all = min(G_V.min(), 0), G_V.max()
    span_ = max(vis.max() - vis.min(), 9000)
    y0 = lerp(vis.min() - span_ * 0.35, lo_all - 5000, pb); y1 = lerp(vis.max() + span_ * 0.45, hi_all + 8000, pb)
    push = 1 + 0.03 * t / dur; cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    cam = BoxCam(cx - (cx - x0) / push, cx + (x1 - cx) / push, cy - (cy - y0) / push, cy + (y1 - cy) / push, MTM_PY0, MTM_PY1)
    cr.rectangle(0, BAR, W, H - 2 * BAR); cr.clip()
    yz = cam.Y(0)
    cr.set_source_rgba(1, 1, 1, 0.16); cr.set_line_width(2); cr.set_dash([10, 12]); cr.move_to(0, yz); cr.line_to(W, yz); cr.stroke(); cr.set_dash([])
    # faint hour ticks
    hr = ist(x0).replace(minute=0, second=0, microsecond=0) + dt.timedelta(hours=1)
    while hr.timestamp() < x1:
        x = cam.X(hr.timestamp()); cr.set_source_rgba(1, 1, 1, 0.05); cr.move_to(x, BAR); cr.line_to(x, H - BAR); cr.stroke()
        text(cr, hr.strftime("%H:%M"), x + 14, H - BAR - 40, 30, (1, 1, 1, 0.28 * (1 - ease(seg(t, dur - 3.0, dur - 2.2)))), spacing=3); hr += dt.timedelta(hours=1)
    xs, ys = cam.X(tt.astype(float)), cam.Y(vv)
    def path():
        cr.move_to(xs[0], ys[0])
        for a, b in zip(xs[1:], ys[1:]): cr.line_to(a, b)
    for above, col in ((True, GOLD), (False, N.DN)):
        cr.save(); cr.rectangle(0, 0, W, yz) if above else cr.rectangle(0, yz, W, H); cr.clip()
        path(); cr.line_to(xs[-1], yz); cr.line_to(xs[0], yz); cr.close_path()
        g = cairo.LinearGradient(0, cam.Y(hi_all) if above else cam.Y(lo_all), 0, yz)
        g.add_color_stop_rgba(0, *hexc(col, 0.30)); g.add_color_stop_rgba(1, *hexc(col, 0.0)); cr.set_source(g); cr.fill()
        path(); cr.set_source_rgba(*hexc(col, 1)); cr.set_line_width(6); cr.set_line_join(cairo.LINE_JOIN_ROUND); cr.stroke()
        cr.restore()
    if SHOW_IMB_STRIP:
      # ---- CE/PE quote-imbalance strip (replaced by the quote-gap scene; kept off)
      ic = BoxCam(cam.x0, cam.x1, -62, 62, IMB_PY0, IMB_PY1)
      sa = ease(seg(t, 0.8, 1.8))
      for lv, al in ((15, 0.55), (-15, 0.55), (0, 0.18)):
          cr.set_source_rgba(*hexc(N.AMBER if lv else "#ffffff", al * sa)); cr.set_line_width(2); cr.set_dash([12, 12] if lv else [4, 10])
          cr.move_to(0, ic.Y(lv)); cr.line_to(W, ic.Y(lv)); cr.stroke()
      cr.set_dash([])
      ii = np.clip(G_I[:k], -60, 60); ixs = cam.X(tt.astype(float)); iys = ic.Y(ii)
      cr.set_line_width(4); cr.set_line_join(cairo.LINE_JOIN_ROUND); cr.set_source_rgba(*hexc(IMB_COL, 0.95 * sa))
      pen = False
      for a, b, v in zip(ixs, iys, ii):
          if np.isnan(v): pen = False; continue
          if pen: cr.line_to(a, b)
          else: cr.move_to(a, b); pen = True
      cr.stroke()
      lastv = next((v for v in ii[::-1] if not np.isnan(v)), np.nan)
      if not np.isnan(ii[-1]):
          for r, al in ((30, 0.18), (12, 1.0)):
              cr.set_source_rgba(*hexc(IMB_COL, al * sa)); cr.arc(ixs[-1], iys[-1], r, 0, 2 * math.pi); cr.fill()
    hx, hy, hv = xs[-1], ys[-1], vv[-1]; col = GOLD if hv >= 0 else N.DN
    for r, al in ((50, 0.16), (26, 0.5), (12, 1.0)):
        cr.set_source_rgba(*hexc(col, al)); cr.arc(hx, hy, r, 0, 2 * math.pi); cr.fill()
    la = 1 - ease(seg(t, draw_end, draw_end + 0.5))
    text(tc, inr(hv), hx + 60, hy - 40, 52, (1, 1, 1, 0.95 * la), spacing=2)
    # racing clock, top right
    ca = ease(seg(t, 0.3, 1.3))
    text(tc, ist(head_t).strftime("%H:%M:%S"), W - 300, BAR + 125, 64, (1, 1, 1, 0.9 * ca * la + 0.0), spacing=6, anchor="r")
    text(tc, "IST", W - 300, BAR + 180, 30, (1, 1, 1, 0.5 * ca * la), spacing=6, anchor="r")
    text(tc, "GOLD   ·   MCX   ·   OPTIONS", 300, BAR + 120, 40, (1, 1, 1, 0.8 * ca), spacing=6)
    text(tc, "MTM   ·   LIVE   ·   KOTAK", 300, BAR + 175, 32, (1, 1, 1, 0.6 * ca), spacing=6)
    sa = ease(seg(t, 0.8, 1.8)) if SHOW_IMB_STRIP else 0.0
    lastv = np.nan
    if sa: text(tc, "CE / PE  QUOTE  IMBALANCE", 300, IMB_PY0 - 30, 30, (1, 1, 1, 0.62 * sa), spacing=5)
    if sa: text(tc, "±15%", W - 300, ic.Y(15) - 14, 28, (1, 0.78, 0.4, 0.75 * sa), spacing=3, anchor="r")
    if not np.isnan(lastv) and la > 0:
        text(tc, f"{lastv:+.0f}%", ixs[-1] + 44, iys[-1] + 12, 38, (1, 1, 1, 0.9 * la * sa), spacing=2)
    fa = ease(seg(t, draw_end + 0.5, draw_end + 1.5))
    if fa > 0:
        text(tc, inr(G_FINAL), W / 2, H - BAR - 120, 96, (1, 1, 1, fa), spacing=4, anchor="c", weight=cairo.FONT_WEIGHT_BOLD)
        text(tc, f"GOLD   ·   27 NOV   ·   CLOSED {G_END_LABEL}", W / 2, H - BAR - 50, 36, (1, 1, 1, 0.7 * fa), spacing=8, anchor="c")
    fade = ease(seg(t, 0, 0.6)) * (1 - ease(seg(t, dur - 0.6, dur)))
    return s, ts, fade

# ------------------------------------------------------------------ quote gap time-lapse (no headings)
def quote_frame(t, dur):
    s, cr, ts, tc = new_surfaces(); background(cr)
    draw_end = 3.4                                  # owner: hold THE SPREAD DECIDES ~2 s longer (drawing pace unchanged)
    head_t = lerp(Q_A, Q_B, ease(seg(t, 0.25, draw_end)))     # 2 h in ~3.4 s, same pace as the MTM charts
    k = max(2, int(np.searchsorted(Q_T, head_t)))
    win = 45 * 60; pb = ease(seg(t, draw_end - 0.9, draw_end + 0.6))
    fx1 = head_t + win * 0.2; fx0 = fx1 - win
    x0, x1 = lerp(fx0, Q_A - 120, pb), lerp(fx1, Q_B + 120, pb)
    ytop = Q_LIMIT * 1.25
    cam = BoxCam(x0, x1, -0.15, ytop, N.PY0 + 60, N.PY1 - 40)
    cr.rectangle(0, BAR, W, H - 2 * BAR); cr.clip()
    for lv in (1.0, 2.0):
        cr.set_source_rgba(1, 1, 1, 0.045); cr.set_line_width(2); cr.move_to(0, cam.Y(lv)); cr.line_to(W, cam.Y(lv)); cr.stroke()
    cr.set_source_rgba(*hexc(N.AMBER, 0.55)); cr.set_line_width(3); cr.set_dash([16, 14])
    cr.move_to(0, cam.Y(Q_LIMIT)); cr.line_to(W, cam.Y(Q_LIMIT)); cr.stroke(); cr.set_dash([])
    xs = cam.X(Q_T[:k])
    for j, col, lw in ((4, PE2_COL, 3.5), (1, CE2_COL, 3.5), (3, PE_COL, 6), (0, CE_COL, 6)):
        v = np.clip(Q_V[:k, j], 0, ytop * 0.98); ys = cam.Y(v)
        cr.set_source_rgba(*hexc(col, 0.95)); cr.set_line_width(lw); cr.set_line_join(cairo.LINE_JOIN_ROUND)
        pen = False
        for a, b, raw in zip(xs, ys, Q_V[:k, j]):
            if np.isnan(raw): pen = False; continue
            cr.line_to(a, b) if pen else cr.move_to(a, b); pen = True
        cr.stroke()
        if not np.isnan(v[-1]) and pb < 1:
            cr.set_source_rgba(*hexc(col, 0.9 * (1 - pb))); cr.arc(xs[-1], ys[-1], 9 if lw > 4 else 6, 0, 2 * math.pi); cr.fill()
    ta = ease(seg(t, draw_end - 0.2, draw_end + 0.6))
    if ta > 0:
        text(tc, "THE SPREAD DECIDES", W / 2, H - BAR - 70, 44, (1, 1, 1, 0.9 * ta), spacing=14, anchor="c")
    fade = ease(seg(t, 0, 0.45)) * (1 - ease(seg(t, dur - 0.45, dur)))
    return s, ts, fade

# ------------------------------------------------------------------ end card: the day's Kotak P&L
KOTAK_TOTAL = 62328          # Kotak Neo positions screen, 27-Nov, Profit/Loss = Realised +62,328, all flat (captured 28-Nov)
def end_frame(t, dur):
    s, cr, ts, tc = new_surfaces(); background(cr, warm=0.6)
    cnt = ease(seg(t, 0.35, 2.2)) ** 0.8
    val = KOTAK_TOTAL if cnt >= 1 else round(KOTAK_TOTAL * cnt / 7) * 7
    a = ease(seg(t, 0.2, 0.8))
    # soft halo behind the number
    g = cairo.RadialGradient(W / 2, H / 2, 10, W / 2, H / 2, 1100)
    g.add_color_stop_rgba(0, *hexc(N.GREEN, 0.10 * a)); g.add_color_stop_rgba(1, *hexc(N.GREEN, 0.0)); cr.set_source(g); cr.paint()
    text(tc, inr(val), W / 2, H / 2 + 60, 190, (1, 1, 1, a), spacing=6, anchor="c", weight=cairo.FONT_WEIGHT_BOLD)
    sa = ease(seg(t, 1.6, 2.4))
    text(tc, "NIFTY  +  GOLD  +  SENSEX   ·   27 NOV 2026", W / 2, H / 2 + 170, 40, (1, 1, 1, 0.72 * sa), spacing=10, anchor="c")
    fade = 1 - ease(seg(t, dur - 1.0, dur))
    return s, ts, fade

# ------------------------------------------------------------------ Kotak panel
KH = Image.open(os.path.join(HERE, "kotak", "header.png")).convert("RGB")
KB = Image.open(os.path.join(HERE, "kotak", "body.png")).convert("RGB")
CROPW = KH.width                                 # native-resolution capture, no scrollbar in frame
KH, KB = KH.crop((0, 0, CROPW, KH.height)), KB.crop((0, 0, CROPW, KB.height))
VIEW = 560                                      # visible body height (screenshot px)
PS = 1.85                                       # screenshot px -> 4K px
def find_coeffs(pa, pb):
    A = []
    for p1, p2 in zip(pa, pb):
        A.append([p1[0], p1[1], 1, 0, 0, 0, -p2[0] * p1[0], -p2[0] * p1[1]])
        A.append([0, 0, 0, p1[0], p1[1], 1, -p2[1] * p1[0], -p2[1] * p1[1]])
    return np.linalg.solve(np.array(A, float), np.array(pb, float).reshape(8))

_yy = np.linspace(0, 1, H, dtype=np.float32)[:, None]; _xx = np.linspace(0, 1, W, dtype=np.float32)[None, :]
DOF = np.clip(np.maximum(np.abs(_yy - 0.5) * 2 - 0.55, 0) * 2.2 + np.maximum(0.12 - _xx, 0) * 5, 0, 1)[..., None].astype(np.float32)
def kotak_frame(t, dur):
    s, cr, ts, tc = new_surfaces(); background(cr)
    sp = ease(seg(t, 1.0, dur - 2.5))
    off = int(sp * (KB.height - VIEW))
    panel = Image.new("RGB", (CROPW, KH.height + VIEW))
    panel.paste(KH, (0, 0)); panel.paste(KB.crop((0, off, CROPW, off + VIEW)), (0, KH.height))
    pw, ph = int(CROPW * PS), int(panel.height * PS)
    big = panel.resize((pw, ph), Image.LANCZOS)
    big = ImageEnhance.Sharpness(big).enhance(1.25)
    big = ImageEnhance.Brightness(big).enhance(1.3)
    big = ImageEnhance.Contrast(big).enhance(1.12)
    # gentle 3D tilt that slowly straightens, plus a slow push-in
    tilt = lerp(0.075, 0.025, ease(t / dur)); z = lerp(0.96, 1.04, ease(t / dur))
    cx, cy = W / 2 + lerp(40, -20, t / dur), H / 2 + 10
    # final push-in onto the header's Profit/Loss figure (native ~(50,125)), then the end card takes over
    pz = ease(seg(t, dur - 2.3, dur - 0.2))
    if pz > 0:
        z = lerp(z, 2.1, pz); tilt = lerp(tilt, 0.0, pz)
        px, py = 50 * PS * z, 125 * PS * z
        cx = lerp(cx, W / 2 + pw * z / 2 - px, pz); cy = lerp(cy, H / 2 + ph * z / 2 - py, pz)
    w2, h2 = pw * z, ph * z
    dst = [(cx - w2 / 2, cy - h2 / 2 + h2 * tilt * 0.5), (cx + w2 / 2, cy - h2 / 2),
           (cx + w2 / 2, cy + h2 / 2), (cx - w2 / 2, cy + h2 / 2 - h2 * tilt * 0.5)]
    src = [(0, 0), (pw, 0), (pw, ph), (0, ph)]
    coeffs = find_coeffs(dst, src)
    layer = big.transform((W, H), Image.PERSPECTIVE, coeffs, Image.BICUBIC, fillcolor=(0, 0, 0))
    mask = Image.new("L", big.size, 255).transform((W, H), Image.PERSPECTIVE, coeffs, Image.BICUBIC, fillcolor=0)
    # depth of field: soften the far edges of the panel (blur computed at 1/2 res)
    half = layer.resize((W // 2, H // 2), Image.BILINEAR).filter(ImageFilter.GaussianBlur(2.5)).resize((W, H), Image.BILINEAR)
    L = np.asarray(layer).astype(np.float32); B = np.asarray(half).astype(np.float32)
    L += (B - L) * DOF
    bg = np.ndarray((H, s.get_stride() // 4, 4), np.uint8, s.get_data())[:, :W]
    base = bg[:, :, 2::-1].astype(np.float32)
    # soft shadow under the panel (blur at 1/4 res)
    sh = mask.resize((W // 4, H // 4), Image.BILINEAR).filter(ImageFilter.GaussianBlur(15)).resize((W, H), Image.BILINEAR)
    sha = np.asarray(sh).astype(np.float32)[..., None] / 255
    base *= (1 - 0.6 * sha)
    ma = np.asarray(mask).astype(np.float32)[..., None] / 255
    out = base + (L - base) * ma
    bg[:, :, 2::-1] = np.clip(out, 0, 255).astype(np.uint8); bg[:, :, 3] = 255
    s.mark_dirty()
    ca = ease(seg(t, 0.4, 1.4))
    text(tc, "KOTAK   ·   POSITIONS   ·   27 NOV", 300, H - BAR - 46, 40, (1, 1, 1, 0.8 * ca), spacing=6)
    fade = ease(seg(t, 0, 0.6)) * (1 - ease(seg(t, dur - 0.9, dur)))
    return s, ts, fade

SCENES = [("gold", gold_frame, 10.5), ("quote", quote_frame, 6.5), ("kotak", kotak_frame, 8.5), ("end", end_frame, 4.2)]
TOTAL = sum(d for _, _, d in SCENES)
def frame_at(gt, k):
    acc = 0
    for name, fn, dur in SCENES:
        if gt < acc + dur:
            s, ts, fade = fn(gt - acc, dur)
            return post(s, ts, k, fade)
        acc += dur

def main():
    if sys.argv[1] == "preview":
        os.makedirs(os.path.join(HERE, "preview_gk"), exist_ok=True)
        for x in sys.argv[2:]:
            gt = float(x); Image.fromarray(frame_at(gt, int(gt * FPS))).save(os.path.join(HERE, "preview_gk", f"t{gt:05.2f}.png")); print("still", x, flush=True)
    else:
        import imageio_ffmpeg
        out = sys.argv[2]
        w = imageio_ffmpeg.write_frames(out, (W, H), fps=FPS, codec="libx264", pix_fmt_out="yuv420p", quality=None,
                                        output_params=["-crf", "12", "-preset", "slow", "-profile:v", "high", "-tune", "film",
                                                       "-movflags", "+faststart", "-x264-params", "colorprim=bt709:transfer=bt709:colormatrix=bt709"],
                                        macro_block_size=8)
        w.send(None); n = int(TOTAL * FPS)
        for k in range(n):
            w.send(frame_at(k / FPS, k).tobytes())
            if k % 24 == 0: print(f"{k}/{n}", flush=True)
        w.close(); print("WROTE", out, TOTAL, "s")

if __name__ == "__main__":
    main()
