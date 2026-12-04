"""Tiny cairo-compatible layer on top of skia-python — only what the reel scenes use.

Pixel layout matches cairo ImageSurface ARGB32 on little-endian: BGRA, premultiplied,
backed by a numpy array, so get_data()/get_stride() work exactly like pycairo.
Text: per-glyph fallback (e.g. the ₹ sign) via the system font manager.
"""
import math, sys
import numpy as np
import skia

FORMAT_ARGB32 = 0
FONT_SLANT_NORMAL = 0
FONT_WEIGHT_NORMAL, FONT_WEIGHT_BOLD, FONT_WEIGHT_MEDIUM = 0, 1, 2
LINE_JOIN_MITER, LINE_JOIN_ROUND, LINE_JOIN_BEVEL = 0, 1, 2
version = "skia-shim " + skia.__version__
def cairo_version_string(): return version

_JOIN = {0: skia.Paint.kMiter_Join, 1: skia.Paint.kRound_Join, 2: skia.Paint.kBevel_Join}

class ImageSurface:
    def __init__(self, fmt, w, h):
        self.w, self.h = w, h
        self.arr = np.zeros((h, w, 4), np.uint8)
        self.surface = skia.Surface(self.arr, colorType=skia.kBGRA_8888_ColorType, alphaType=skia.kPremul_AlphaType)
    def get_data(self): return self.arr.data
    def get_stride(self): return self.w * 4
    def flush(self): self.surface.flushAndSubmit() if hasattr(self.surface, "flushAndSubmit") else None
    def mark_dirty(self): self.surface.notifyContentWillChange(skia.Surface.kRetain_ContentChangeMode)

def _c(r, g, b, a=1.0):
    return skia.Color4f(float(r), float(g), float(b), float(a)).toColor()

class _Gradient:
    def __init__(self): self.stops = []
    def add_color_stop_rgb(self, o, r, g, b): self.stops.append((o, _c(r, g, b, 1)))
    def add_color_stop_rgba(self, o, r, g, b, a): self.stops.append((o, _c(r, g, b, a)))

class LinearGradient(_Gradient):
    def __init__(self, x0, y0, x1, y1): super().__init__(); self.p = (x0, y0, x1, y1)
    def shader(self):
        x0, y0, x1, y1 = self.p
        if abs(x1 - x0) < 1e-6 and abs(y1 - y0) < 1e-6: y1 += 1e-3
        s = sorted(self.stops)
        return skia.GradientShader.MakeLinear([skia.Point(x0, y0), skia.Point(x1, y1)], [c for _, c in s], [o for o, _ in s])

class RadialGradient(_Gradient):
    def __init__(self, cx0, cy0, r0, cx1, cy1, r1): super().__init__(); self.p = (cx0, cy0, r0, cx1, cy1, r1)
    def shader(self):
        cx0, cy0, r0, cx1, cy1, r1 = self.p; s = sorted(self.stops)
        return skia.GradientShader.MakeTwoPointConical(skia.Point(cx0, cy0), r0, skia.Point(cx1, cy1), r1, [c for _, c in s], [o for o, _ in s])

# fonts -------------------------------------------------------------------------------
_FACE_PREF = ["Segoe UI", "Helvetica Neue", "SF Pro Text", "Inter", "Arial"]
_tf_cache, _fallback_cache = {}, {}
def _style(bold):
    if bold == 2: return skia.FontStyle(500, skia.FontStyle.kNormal_Width, skia.FontStyle.kUpright_Slant)
    return skia.FontStyle.Bold() if bold else skia.FontStyle.Normal()
def _typeface(family, bold):
    key = (family, bold)
    if key not in _tf_cache:
        style = _style(bold)
        tf = None
        for fam in [family] + _FACE_PREF:
            t = skia.Typeface.MakeFromName(fam, style)
            if t is not None and t.getFamilyName().lower() == fam.lower():
                tf = t; break
        _tf_cache[key] = tf or skia.Typeface.MakeDefault()
    return _tf_cache[key]
def _for_char(tf, ch, bold):
    if tf.unicharToGlyph(ord(ch)) != 0: return tf
    key = (tf.getFamilyName(), ch, bold)
    if key not in _fallback_cache:
        style = _style(bold)
        fb = skia.FontMgr().matchFamilyStyleCharacter(tf.getFamilyName(), style, ["en"], ord(ch))
        _fallback_cache[key] = fb or tf
    return _fallback_cache[key]

class _Extents:
    def __init__(self, adv): self.x_advance = adv

class Context:
    def __init__(self, surf):
        self.s = surf; self.cv = surf.surface.getCanvas()
        self.path = skia.Path(); self.pt = (0.0, 0.0)
        self.color = _c(0, 0, 0, 1); self.shader = None
        self.lw = 2.0; self.dash = None; self.join = LINE_JOIN_MITER
        self.family, self.bold, self.size = "Segoe UI", False, 10.0
        self._stack = []
    # state
    def save(self):
        self.cv.save(); self._stack.append((self.color, self.shader, self.lw, self.dash, self.join, self.family, self.bold, self.size))
    def restore(self):
        self.cv.restore(); (self.color, self.shader, self.lw, self.dash, self.join, self.family, self.bold, self.size) = self._stack.pop()
    def set_source_rgb(self, r, g, b): self.color, self.shader = _c(r, g, b, 1), None
    def set_source_rgba(self, r, g, b, a=1.0): self.color, self.shader = _c(r, g, b, a), None
    def set_source(self, grad): self.shader = grad.shader()
    def set_line_width(self, w): self.lw = float(w)
    def set_dash(self, d, offset=0.0): self.dash = (list(map(float, d)), float(offset)) if d else None
    def set_line_join(self, j): self.join = j
    # path
    def move_to(self, x, y): self.path.moveTo(float(x), float(y)); self.pt = (float(x), float(y))
    def line_to(self, x, y): self.path.lineTo(float(x), float(y)); self.pt = (float(x), float(y))
    def close_path(self): self.path.close()
    def new_path(self): self.path = skia.Path()
    def rectangle(self, x, y, w, h): self.path.addRect(skia.Rect.MakeXYWH(float(x), float(y), float(w), float(h)))
    def arc(self, xc, yc, r, a1, a2):
        if abs((a2 - a1) - 2 * math.pi) < 1e-6: self.path.addCircle(float(xc), float(yc), float(r))
        else:
            self.path.arcTo(skia.Rect.MakeLTRB(xc - r, yc - r, xc + r, yc + r), math.degrees(a1), math.degrees(a2 - a1), False)
    def _paint(self, stroke):
        p = skia.Paint(AntiAlias=True)
        if self.shader is not None: p.setShader(self.shader)
        else: p.setColor(self.color)
        if stroke:
            p.setStyle(skia.Paint.kStroke_Style); p.setStrokeWidth(self.lw); p.setStrokeJoin(_JOIN[self.join])
            p.setStrokeCap(skia.Paint.kButt_Cap)
            if self.dash: p.setPathEffect(skia.DashPathEffect.Make(self.dash[0], self.dash[1]))
        return p
    def stroke(self): self.cv.drawPath(self.path, self._paint(True)); self.path = skia.Path()
    def fill(self): self.cv.drawPath(self.path, self._paint(False)); self.path = skia.Path()
    def paint(self): self.cv.drawPaint(self._paint(False))
    def clip(self): self.cv.clipPath(self.path, skia.ClipOp.kIntersect, True); self.path = skia.Path()
    # text (cairo "toy" API)
    def select_font_face(self, family, slant=0, weight=0): self.family, self.bold = family, (weight if weight in (1, 2) else 0)
    def set_font_size(self, size): self.size = float(size)
    def _font(self, ch):
        f = skia.Font(_for_char(_typeface(self.family, self.bold), ch, self.bold), self.size)
        f.setEdging(skia.Font.Edging.kAntiAlias); f.setSubpixel(True); f.setHinting(skia.FontHinting.kNone)
        f.setLinearMetrics(True)
        return f
    def text_extents(self, s):
        return _Extents(sum(self._font(ch).measureText(ch) for ch in s))
    def show_text(self, s):
        x, y = self.pt; p = self._paint(False)
        for ch in s:
            f = self._font(ch); self.cv.drawString(ch, x, y, f, p); x += f.measureText(ch)
        self.pt = (x, y)
