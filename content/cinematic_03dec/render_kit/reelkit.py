"""Shared toolkit for cinematic trading reels: canvas, camera, text, odometer, post FX.
4K working canvas (3840x2160, 2.39:1 letterbox). Pure functions of time so parallel workers can start anywhere.
"""
import os, sys, math
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(HERE, "..", "pylib"))
import numpy as np
try:
    if os.environ.get("REEL_ENGINE", "skia") == "skia": raise ImportError
    import cairo
except ImportError:
    import cairo_skia as cairo
from PIL import Image, ImageFilter

W, H = 3840, 2160
BAR = 276
FONT = "Segoe UI"                  # falls back to Helvetica Neue on the Mac
MED = getattr(cairo, "FONT_WEIGHT_MEDIUM", cairo.FONT_WEIGHT_NORMAL)
BOLD = cairo.FONT_WEIGHT_BOLD
UP, DN, AMBER, GREEN, GOLD, CYAN = "#d8eef2", "#e2566e", "#ffb547", "#3ee08f", "#f2c14e", "#7fd6e8"

def ease(x): x = min(max(x, 0.0), 1.0); return x * x * (3 - 2 * x)
def lerp(a, b, t): return a + (b - a) * t
def seg(t, a, b): return min(max((t - a) / (b - a), 0.0), 1.0)
def hexc(h, a=1.0): h = h.lstrip("#"); return (int(h[0:2], 16) / 255, int(h[2:4], 16) / 255, int(h[4:6], 16) / 255, a)

def inr_digits(n):
    s = f"{abs(int(round(n)))}"
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]; parts = []
        while len(head) > 2: parts.insert(0, head[-2:]); head = head[:-2]
        if head: parts.insert(0, head)
        s = ",".join(parts) + "," + tail
    return s
def inr(n): return ("−" if n < 0 else "+") + "₹" + inr_digits(n)

# ------------------------------------------------------------------ text
def _widths(cr, s, size, weight):
    cr.select_font_face(FONT, cairo.FONT_SLANT_NORMAL, weight); cr.set_font_size(size)
    return [cr.text_extents(ch).x_advance for ch in s]

def text(cr, s, x, y, size, rgba=(1, 1, 1, 1), spacing=0.0, anchor="l", weight=MED, shadow=0.55):
    """Crisp caption: medium weight + a soft offset shadow so it survives Instagram compression."""
    widths = _widths(cr, s, size, weight)
    total = sum(widths) + spacing * (len(s) - 1)
    x0 = x - total if anchor == "r" else (x - total / 2 if anchor == "c" else x)
    passes = ([(size * 0.045, size * 0.06, (0, 0, 0, shadow * rgba[3]))] if shadow else []) + [(0, 0, rgba)]
    for dx, dy, col in passes:
        cr.set_source_rgba(*col); xx = x0
        for ch, w in zip(s, widths):
            cr.move_to(xx + dx, y + dy); cr.show_text(ch); xx += w + spacing
    return total

def plate(cr, x0, y0, x1, y1, r=16, rgba=(0.02, 0.03, 0.045, 0.78)):
    cr.new_path() if hasattr(cr, "new_path") else None
    cr.move_to(x0 + r, y0); cr.line_to(x1 - r, y0); cr.arc(x1 - r, y0 + r, r, -math.pi / 2, 0)
    cr.line_to(x1, y1 - r); cr.arc(x1 - r, y1 - r, r, 0, math.pi / 2); cr.line_to(x0 + r, y1)
    cr.arc(x0 + r, y1 - r, r, math.pi / 2, math.pi); cr.line_to(x0, y0 + r); cr.arc(x0 + r, y0 + r, r, math.pi, 1.5 * math.pi)
    cr.close_path(); cr.set_source_rgba(*rgba); cr.fill()

def chip(cr, s, x, y, size, alpha, accent=None, spacing=2, anchor="l"):
    """Label on a dark rounded plate (optional coloured edge). (x, y) = text baseline start."""
    w = sum(_widths(cr, s, size, MED)) + spacing * (len(s) - 1)
    if anchor == "c": x -= w / 2
    elif anchor == "r": x -= w
    px, py = size * 0.5, size * 0.38
    plate(cr, x - px, y - size * 0.98 - py * 0.4, x + w + px, y + py, r=size * 0.32, rgba=(0.02, 0.03, 0.045, 0.80 * alpha))
    if accent:
        cr.set_source_rgba(*hexc(accent, 0.95 * alpha)); cr.rectangle(x - px, y - size * 0.98 - py * 0.4, size * 0.12, size * 0.98 + py * 1.4); cr.fill()
    text(cr, s, x, y, size, (1, 1, 1, 0.97 * alpha), spacing=spacing, shadow=0)
    return w

def odometer(cr, value, x, y, size, rgba=(1, 1, 1, 1), anchor="r", spacing=4):
    """Rolling-digit rupee counter. value is a float; digits roll like a mechanical counter."""
    v = abs(value); sign = "−" if value < -0.5 else "+"
    s = sign + "₹" + inr_digits(math.floor(v))
    wid = _widths(cr, s, size, BOLD)
    dw = max(_widths(cr, "0", size, BOLD)[0], 1)
    # fixed-width digits keep the number from wobbling while it rolls
    cells = [(ch, dw if ch.isdigit() else w) for ch, w in zip(s, wid)]
    total = sum(w for _, w in cells) + spacing * (len(cells) - 1)
    x0 = x - total if anchor == "r" else (x - total / 2 if anchor == "c" else x)
    ndig = sum(ch.isdigit() for ch in s)
    cr.save(); cr.rectangle(x0 - 10, y - size * 0.80, total + 20, size * 0.80 + size * 0.10); cr.clip()   # one digit cell tall
    di = 0
    for ch, w in cells:
        if ch.isdigit():
            place = ndig - 1 - di; di += 1
            unit = 10 ** place
            frac = 0.0 if place < 2 else max(0.0, ((v % unit) / unit - 0.85) / 0.15)   # ones/tens snap, hundreds+ roll
            frac = ease(frac) if place else frac
            d0 = int(ch); d1 = (d0 + 1) % 10
            off = frac * size * 0.95
            for d, dy in ((d0, -off), (d1, size * 0.95 - off)):
                if -size < dy < size:
                    cx = x0 + (w - _widths(cr, str(d), size, BOLD)[0]) / 2
                    text(cr, str(d), cx, y + dy, size, rgba, weight=BOLD, shadow=0)
        else:
            text(cr, ch, x0, y, size, rgba, weight=BOLD, shadow=0.5)
        x0 += w + spacing
    cr.restore()
    return total

# ------------------------------------------------------------------ canvas / camera
def new_surfaces():
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H); t = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    return s, cairo.Context(s), t, cairo.Context(t)

def background(cr, warm=0.0, cool=0.0):
    g = cairo.RadialGradient(W * 0.55, H * 0.45, 100, W * 0.55, H * 0.5, W * 0.75)
    g.add_color_stop_rgb(0, 0.045 + warm * 0.02, 0.07 + cool * 0.01, 0.09 + cool * 0.02)
    g.add_color_stop_rgb(1, 0.008, 0.012, 0.018)
    cr.set_source(g); cr.paint()

class Box:
    """Maps data (x: time, y: value) into a screen box px0..px1 / py0..py1."""
    def __init__(s, x0, x1, y0, y1, px0, px1, py0, py1):
        s.x0, s.x1, s.y0, s.y1, s.px0, s.px1, s.py0, s.py1 = x0, x1, y0, y1, px0, px1, py0, py1
    def X(s, v): return s.px0 + (v - s.x0) / (s.x1 - s.x0) * (s.px1 - s.px0)
    def Y(s, p): return s.py1 - (p - s.y0) / (s.y1 - s.y0) * (s.py1 - s.py0)

def smooth_envelope(T, V, window_s, grid_s=5.0, blur_s=240.0):
    """Deterministic, jitter-free camera range: rolling min/max over the last window_s, then gaussian-smoothed.
    Returns (grid_t, lo, hi) to np.interp into."""
    g = np.arange(T[0], T[-1] + grid_s, grid_s)
    vg = np.interp(g, T, V)
    n = max(1, int(window_s / grid_s))
    lo = np.array([vg[max(0, i - n):i + 1].min() for i in range(len(g))])
    hi = np.array([vg[max(0, i - n):i + 1].max() for i in range(len(g))])
    k = max(1, int(blur_s / grid_s)); ker = np.exp(-0.5 * (np.arange(-3 * k, 3 * k + 1) / k) ** 2); ker /= ker.sum()
    pad = lambda a: np.concatenate([np.full(3 * k, a[0]), a, np.full(3 * k, a[-1])])
    lo = np.convolve(pad(lo), ker, "valid"); hi = np.convolve(pad(hi), ker, "valid")
    return g, np.minimum(lo, vg), np.maximum(hi, vg)

def time_map(T, weights_fn, n=4000):
    """Market time -> progress 0..1 with per-market-second weights (slow-mo > 1, fast-forward < 1)."""
    g = np.linspace(T[0], T[-1], n)
    w = np.array([weights_fn(x) for x in g])
    c = np.concatenate([[0], np.cumsum((w[1:] + w[:-1]) / 2 * np.diff(g))]); c /= c[-1]
    return lambda u: float(np.interp(u, c, g))

def draw_line(cr, xs, ys, col, width, alpha=1.0, gaps=None):
    cr.set_source_rgba(*hexc(col, alpha)); cr.set_line_width(width); cr.set_line_join(cairo.LINE_JOIN_ROUND)
    pen = False
    for i, (a, b) in enumerate(zip(xs, ys)):
        if gaps is not None and gaps[i]: pen = False; continue
        if pen: cr.line_to(a, b)
        else: cr.move_to(a, b); pen = True
    cr.stroke()

def signed_area_line(cr, box, T, V, up_col=GREEN, dn_col=DN, width=6, fill=0.28):
    xs, ys = box.X(T), box.Y(V); yz = box.Y(0)
    def path():
        cr.move_to(xs[0], ys[0])
        for a, b in zip(xs[1:], ys[1:]): cr.line_to(a, b)
    for above, col in ((True, up_col), (False, dn_col)):
        cr.save(); (cr.rectangle(0, 0, W, yz) if above else cr.rectangle(0, yz, W, H)); cr.clip()
        path(); cr.line_to(xs[-1], yz); cr.line_to(xs[0], yz); cr.close_path()
        g = cairo.LinearGradient(0, box.py0 if above else box.py1, 0, yz)
        g.add_color_stop_rgba(0, *hexc(col, fill)); g.add_color_stop_rgba(1, *hexc(col, 0.0)); cr.set_source(g); cr.fill()
        path(); cr.set_source_rgba(*hexc(col, 1)); cr.set_line_width(width); cr.set_line_join(cairo.LINE_JOIN_ROUND); cr.stroke()
        cr.restore()
    return xs, ys

def head_dot(cr, x, y, col, scale=1.0):
    for r, al in ((50, 0.16), (26, 0.5), (12, 1.0)):
        cr.set_source_rgba(*hexc(col, al)); cr.arc(x, y, r * scale, 0, 2 * math.pi); cr.fill()

def dashed_h(cr, box, yval, col, alpha, width=3, dash=(18, 14)):
    cr.set_source_rgba(*hexc(col, alpha)); cr.set_line_width(width); cr.set_dash(list(dash))
    cr.move_to(box.px0 - 200, box.Y(yval)); cr.line_to(box.px1 + 260, box.Y(yval)); cr.stroke(); cr.set_dash([])

# ------------------------------------------------------------------ post FX
_yy, _xx = np.mgrid[0:H, 0:W].astype(np.float32)
VIG16 = (np.clip(1.08 - 0.55 * (((_xx - W / 2) / (W / 2)) ** 2 + ((_yy - H / 2) / (H / 2)) ** 2), 0.25, 1)[..., None] * 256).astype(np.uint16)
del _yy, _xx
_n = np.arange(256) / 255.0
LUT = [np.clip(255 * (_n + c1 * (1 - _n) ** 3 + c2 * _n ** 2), 0, 255).astype(np.uint8)
       for c1, c2 in ((0.0, 0.02), (0.018, 0.008), (0.03, -0.01))]
GRAIN_SIGMA = float(os.environ.get("REEL_GRAIN", "0"))     # owner: no grain (keeps text crisp on Instagram)

def _bgra(surf):
    return np.ndarray((H, surf.get_stride() // 4, 4), np.uint8, surf.get_data())[:, :W]

def post(s, ts, k, fade=1.0):
    s.flush(); ts.flush()
    rgb = np.ascontiguousarray(_bgra(s)[:, :, 2::-1])
    small = np.asarray(Image.fromarray(rgb).reduce(4)).astype(np.int16)
    sm = np.clip((small - 70) * 1.6, 0, 255).astype(np.uint8)
    glow = np.asarray(Image.fromarray(sm).filter(ImageFilter.GaussianBlur(14)).resize((W, H), Image.BILINEAR))
    out = rgb.astype(np.uint16); out += (glow.astype(np.uint16) * 166) >> 8
    np.minimum(out, 255, out=out); o8 = out.astype(np.uint8)
    for c in range(3): o8[..., c] = LUT[c][o8[..., c]]
    o8 = ((o8.astype(np.uint16) * VIG16) >> 8).astype(np.uint8)
    if GRAIN_SIGMA > 0:
        g = np.random.default_rng(1000 + k).normal(0, GRAIN_SIGMA, (H // 2, W // 2))
        o8 = np.clip(o8.astype(np.int16) + np.repeat(np.repeat(np.rint(g).astype(np.int16), 2, 0), 2, 1)[..., None], 0, 255).astype(np.uint8)
    t = _bgra(ts); al = t[:, :, 3]
    rows = np.where(al.max(1) > 0)[0]
    if len(rows):                       # text layer composited after the effects: stays razor sharp
        r0, r1 = rows[0], rows[-1] + 1
        A = al[r0:r1, :, None].astype(np.float32) / 255
        o8[r0:r1] = np.clip(o8[r0:r1] * (1 - A) + t[r0:r1, :, 2::-1].astype(np.float32), 0, 255).astype(np.uint8)
    if fade < 0.999: o8 = (o8.astype(np.float32) * fade).astype(np.uint8)
    o8[:BAR] = 0; o8[H - BAR:] = 0
    return o8

# ------------------------------------------------------------------ broker panel + end card (shared by every reel)
from PIL import ImageEnhance
def _find_coeffs(pa, pb):
    A = []
    for p1, p2 in zip(pa, pb):
        A.append([p1[0], p1[1], 1, 0, 0, 0, -p2[0] * p1[0], -p2[0] * p1[1]])
        A.append([0, 0, 0, p1[0], p1[1], 1, -p2[1] * p1[0], -p2[1] * p1[1]])
    return np.linalg.solve(np.array(A, float), np.array(pb, float).reshape(8))
_yy = np.linspace(0, 1, H, dtype=np.float32)[:, None]; _xx = np.linspace(0, 1, W, dtype=np.float32)[None, :]
_DOF = np.clip(np.maximum(np.abs(_yy - 0.5) * 2 - 0.55, 0) * 2.2 + np.maximum(0.12 - _xx, 0) * 5, 0, 1)[..., None].astype(np.float32)

def broker_panel_scene(header_png, body_png, caption, pnl_xy=(50, 125), view=560, ps=1.85, hold=2.0):
    """Real broker positions screen: header fixed, rows scroll, gentle tilt, then a push-in onto the P&L figure
    (pnl_xy = its position in the native header image) that holds `hold` seconds before the end card."""
    KH = Image.open(header_png).convert("RGB"); KB = Image.open(body_png).convert("RGB")
    CW = KH.width; VIEW = min(view, KB.height)
    def frame(t, dur):
        s, cr, ts, tc = new_surfaces(); background(cr)
        push_end = dur - 0.2 - hold
        sp = ease(seg(t, 1.0, push_end - 2.3))
        off = int(sp * (KB.height - VIEW))
        panel = Image.new("RGB", (CW, KH.height + VIEW))
        panel.paste(KH, (0, 0)); panel.paste(KB.crop((0, off, CW, off + VIEW)), (0, KH.height))
        pw, ph = int(CW * ps), int(panel.height * ps)
        big = panel.resize((pw, ph), Image.LANCZOS)
        big = ImageEnhance.Sharpness(big).enhance(1.25); big = ImageEnhance.Brightness(big).enhance(1.3); big = ImageEnhance.Contrast(big).enhance(1.12)
        tilt = lerp(0.075, 0.025, ease(t / dur)); z = lerp(0.96, 1.04, ease(t / dur))
        cx, cy = W / 2 + lerp(40, -20, t / dur), H / 2 + 10
        pz = ease(seg(t, push_end - 2.1, push_end))
        if pz > 0:
            z = lerp(z, 2.1, pz); tilt = lerp(tilt, 0.0, pz)
            px, py = pnl_xy[0] * ps * z, pnl_xy[1] * ps * z
            cx = lerp(cx, W / 2 + pw * z / 2 - px, pz); cy = lerp(cy, H / 2 + ph * z / 2 - py, pz)
        w2, h2 = pw * z, ph * z
        dst = [(cx - w2 / 2, cy - h2 / 2 + h2 * tilt * 0.5), (cx + w2 / 2, cy - h2 / 2), (cx + w2 / 2, cy + h2 / 2), (cx - w2 / 2, cy + h2 / 2 - h2 * tilt * 0.5)]
        coeffs = _find_coeffs(dst, [(0, 0), (pw, 0), (pw, ph), (0, ph)])
        layer = big.transform((W, H), Image.PERSPECTIVE, coeffs, Image.BICUBIC, fillcolor=(0, 0, 0))
        mask = Image.new("L", big.size, 255).transform((W, H), Image.PERSPECTIVE, coeffs, Image.BICUBIC, fillcolor=0)
        half = layer.resize((W // 2, H // 2), Image.BILINEAR).filter(ImageFilter.GaussianBlur(2.5)).resize((W, H), Image.BILINEAR)
        L = np.asarray(layer).astype(np.float32); B = np.asarray(half).astype(np.float32); L += (B - L) * _DOF * (1 - pz)
        bg = _bgra(s); base = bg[:, :, 2::-1].astype(np.float32)
        sh = mask.resize((W // 4, H // 4), Image.BILINEAR).filter(ImageFilter.GaussianBlur(15)).resize((W, H), Image.BILINEAR)
        base *= (1 - 0.6 * np.asarray(sh).astype(np.float32)[..., None] / 255)
        ma = np.asarray(mask).astype(np.float32)[..., None] / 255
        bg[:, :, 2::-1] = np.clip(base + (L - base) * ma, 0, 255).astype(np.uint8); bg[:, :, 3] = 255
        s.mark_dirty()
        ca = ease(seg(t, 0.4, 1.4)) * (1 - pz)
        text(tc, caption, 300, H - BAR - 56, 48, (1, 1, 1, 0.85 * ca), spacing=7)
        fade = ease(seg(t, 0, 0.6)) * (1 - ease(seg(t, dur - 0.6, dur)))
        return s, ts, fade
    return frame

def end_card_scene(total, line):
    """Day total counting up (odometer), small line under it."""
    def frame(t, dur):
        s, cr, ts, tc = new_surfaces(); background(cr, warm=0.6)
        cnt = ease(seg(t, 0.35, 2.3))
        a = ease(seg(t, 0.2, 0.8))
        g = cairo.RadialGradient(W / 2, H / 2, 10, W / 2, H / 2, 1100)
        g.add_color_stop_rgba(0, *hexc(GREEN if total >= 0 else DN, 0.10 * a)); g.add_color_stop_rgba(1, *hexc(GREEN, 0.0)); cr.set_source(g); cr.paint()
        odometer(tc, total * cnt, W / 2, H / 2 + 60, 200, (1, 1, 1, a), anchor="c", spacing=6)
        sa = ease(seg(t, 1.7, 2.5))
        text(tc, line, W / 2, H / 2 + 190, 46, (1, 1, 1, 0.78 * sa), spacing=12, anchor="c")
        fade = 1 - ease(seg(t, dur - 1.0, dur))
        return s, ts, fade
    return frame
