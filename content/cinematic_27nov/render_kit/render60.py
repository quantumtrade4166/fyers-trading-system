"""4K 60 fps renderer for the 27-Nov cinematic video (Nifty + Gold + Kotak), parallel-friendly.

  python render60.py info                         -> total frames
  python render60.py still <sec> <out.png>        -> one frame
  python render60.py worker <start> <end> <out.mp4>
"""
import sys, os
sys.stdout.reconfigure(encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(HERE, "..", "pylib"))
import numpy as np
from PIL import Image, ImageFilter
import nifty_scenes as N
import gold_kotak_scenes as GK

FPS = 60
N.FPS = FPS
W, H, BAR = N.W, N.H, N.BAR
TIMELINE = [(n, f, d, "n") for n, f, d in N.SCENES] + [(n, f, d, "g") for n, f, d in GK.SCENES]
TOTAL = sum(d for _, _, d, _ in TIMELINE)
NFR = int(round(TOTAL * FPS))

# ---- fast post: same look as nifty_scenes.post, integer maths + LUTs
_n = np.arange(256) / 255.0
LUT = [np.clip(255 * (_n + c1 * (1 - _n) ** 3 + c2 * _n ** 2), 0, 255).astype(np.uint8)
       for c1, c2 in ((0.0, 0.02), (0.018, 0.008), (0.03, -0.01))]
VIG16 = (N.VIG * 256).astype(np.uint16)
GRAIN_SIGMA = float(os.environ.get("REEL_GRAIN", "2.2"))   # light, fresh every frame (fine detail stays crisp)
def grain(k):
    g = np.random.default_rng(1000 + k).normal(0, GRAIN_SIGMA, (H // 2, W // 2)).astype(np.float32)
    return np.repeat(np.repeat(np.rint(g).astype(np.int16), 2, 0), 2, 1)[..., None]

def bgra(surf):
    return np.ndarray((H, surf.get_stride() // 4, 4), np.uint8, surf.get_data())[:, :W]

def fast_post(s, ts, k, fade):
    s.flush(); ts.flush()
    a = bgra(s); rgb = np.ascontiguousarray(a[:, :, 2::-1])
    small = np.asarray(Image.fromarray(rgb).reduce(4)).astype(np.int16)
    sm = np.clip((small - 70) * 1.6, 0, 255).astype(np.uint8)
    glow = np.asarray(Image.fromarray(sm).filter(ImageFilter.GaussianBlur(14)).resize((W, H), Image.BILINEAR))
    out = rgb.astype(np.uint16); out += (glow.astype(np.uint16) * 166) >> 8
    np.minimum(out, 255, out=out); o8 = out.astype(np.uint8)
    for c in range(3): o8[..., c] = LUT[c][o8[..., c]]
    out = (o8.astype(np.uint16) * VIG16) >> 8
    out = out.astype(np.int16) + grain(k)
    np.clip(out, 0, 255, out=out); o8 = out.astype(np.uint8)
    t = bgra(ts); al = t[:, :, 3]
    rows = np.where(al.max(1) > 0)[0]
    if len(rows):
        r0, r1 = rows[0], rows[-1] + 1
        A = al[r0:r1, :, None].astype(np.float32) / 255
        T = t[r0:r1, :, 2::-1].astype(np.float32)          # premultiplied by cairo
        o8[r0:r1] = np.clip(o8[r0:r1] * (1 - A) + T, 0, 255).astype(np.uint8)
    if fade < 0.999: o8 = (o8.astype(np.float32) * fade).astype(np.uint8)
    o8[:BAR] = 0; o8[H - BAR:] = 0
    return o8

def locate(k):
    gt = k / FPS; acc = 0
    for name, fn, dur, mod in TIMELINE:
        if gt < acc + dur: return name, fn, dur, mod, gt - acc
        acc += dur
    name, fn, dur, mod = TIMELINE[-1][:4]; return name, fn, dur, mod, dur - 1e-6

def render(k):
    name, fn, dur, mod, lt = locate(k)
    s, ts, fade = (fn(lt, dur) + (1.0,))[:3] if name == "opener" else fn(lt, dur)
    return fast_post(s, ts, k, fade)

def warm(upto):
    for k in range(upto):
        name, fn, dur, mod, lt = locate(k)
        if name == "chart": N.chart_cam(lt)

def main():
    mode = sys.argv[1]
    if mode == "info": print(NFR, TOTAL); return
    if mode == "still":
        k = int(float(sys.argv[2]) * FPS); warm(k); Image.fromarray(render(k)).save(sys.argv[3]); return
    import imageio_ffmpeg
    a, b, out = int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
    warm(a)
    enc = os.environ.get("REEL_ENCODER", "x264")
    if enc == "hevc_vt":      # Apple hardware HEVC, 10-bit master (no banding in dark gradients)
        codec, pix, params = "hevc_videotoolbox", "p010le", ["-profile:v", "main10", "-b:v", "160M", "-maxrate", "220M",
                                                             "-tag:v", "hvc1", "-g", "120", "-allow_sw", "0"]
    elif enc == "prores":
        codec, pix, params = "prores_videotoolbox", "p210le", ["-profile:v", "hq"]
    else:
        codec, pix, params = "libx264", "yuv420p", ["-crf", "12", "-preset", "slow", "-profile:v", "high", "-tune", "film",
                                                    "-g", "120", "-threads", "3"]
    params += ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv"]
    w = imageio_ffmpeg.write_frames(out, (W, H), fps=FPS, codec=codec, pix_fmt_out=pix, quality=None,
                                    output_params=params, macro_block_size=8)
    w.send(None)
    for k in range(a, b):
        w.send(render(k).tobytes())
        if (k - a) % 30 == 0: print(f"{k - a}/{b - a}", flush=True)
    w.close(); print("WROTE", out, flush=True)

if __name__ == "__main__":
    main()
