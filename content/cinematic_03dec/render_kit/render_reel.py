"""Generic reel renderer (parallel-safe: every frame is a pure function of time).

  python render_reel.py info
  python render_reel.py still <sec> <out.png>
  python render_reel.py worker <start> <end> <out>
Env: REEL_SCENES (module, default dec03_scenes), REEL_FPS (60), REEL_OUT ("WxH" downscale, e.g. 1920x1080),
     REEL_ENCODER (x264 | hevc_vt | preview), REEL_GRAIN (0).
"""
import os, sys, importlib
sys.stdout.reconfigure(encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import numpy as np
from PIL import Image
import reelkit as K
M = importlib.import_module(os.environ.get("REEL_SCENES", "dec03_scenes"))
FPS = int(os.environ.get("REEL_FPS", "60"))
OUT = tuple(map(int, os.environ["REEL_OUT"].split("x"))) if os.environ.get("REEL_OUT") else None
TOTAL = sum(d for _, _, d in M.SCENES); NFR = int(round(TOTAL * FPS))

def render(k):
    gt = k / FPS; acc = 0
    for name, fn, dur in M.SCENES:
        if gt < acc + dur or name == M.SCENES[-1][0]:
            s, ts, fade = fn(min(gt - acc, dur - 1e-6), dur)
            f = K.post(s, ts, k, fade)
            return np.asarray(Image.fromarray(f).resize(OUT, Image.LANCZOS)) if OUT else f
        acc += dur

def main():
    mode = sys.argv[1]
    if mode == "info": print(NFR, TOTAL, [(n, d) for n, _, d in M.SCENES]); return
    if mode == "still":
        Image.fromarray(render(int(float(sys.argv[2]) * FPS))).save(sys.argv[3]); return
    import imageio_ffmpeg
    a, b, out = int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
    w, h = OUT or (K.W, K.H)
    enc = os.environ.get("REEL_ENCODER", "x264")
    if enc == "hevc_vt":
        codec, pix, params = "hevc_videotoolbox", "p010le", ["-profile:v", "main10", "-b:v", "160M", "-tag:v", "hvc1", "-g", str(2 * FPS)]
    elif enc == "preview":
        codec, pix, params = "libx264", "yuv420p", ["-crf", "20", "-preset", "veryfast", "-g", str(2 * FPS)]
    else:
        codec, pix, params = "libx264", "yuv420p", ["-crf", "12", "-preset", "slow", "-tune", "animation", "-g", str(2 * FPS)]
    params += ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv"]
    wr = imageio_ffmpeg.write_frames(out, (w, h), fps=FPS, codec=codec, pix_fmt_out=pix, quality=None, output_params=params, macro_block_size=8)
    wr.send(None)
    for k in range(a, b):
        wr.send(np.ascontiguousarray(render(k)).tobytes())
        if (k - a) % 30 == 0: print(f"{k - a}/{b - a}", flush=True)
    wr.close(); print("WROTE", out, flush=True)

if __name__ == "__main__":
    main()
