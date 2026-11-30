# Render kit v3: 27-Nov cinematic video (4K, 60 fps, landscape)

Brief for Claude Code on the Mac. All numbers come from real records. Do not change any data.

## What it makes
One ~50.5 s video, 3840x2160, 60 fps, 2.39:1 letterbox, light film grain, glow, small white captions:
1. Opener: "FRIDAY · 27 NOV 2026"
2. NIFTY 25800 CE 5-min candles (no indicators). Live SELL 296.00 at 09:55, BUY 231.80 at 12:52 (Kotak D, 3 lots)
3. Nifty live MTM curve, ending on +₹12,519
4. Gold (MCX terminal, live) MTM time-lapse 15:48 → 23:15, ending on +₹51,175 (realized, all flat)
5. Gold quote gap (bid–ask %), CE/PE engine market data: ATM CE + CE+1 (light green), ATM PE + PE−1 (red),
   20:45 → 22:45, 3% limit dashed. No headings. Text at the end: "THE SPREAD DECIDES", held ~2 s
6. Kotak Neo positions panel (final, 42 rows, native-resolution captures), scroll, then a push-in onto Profit/Loss
7. End card: +₹62,328 counting up, "NIFTY + GOLD + SENSEX · 27 NOV 2026"

## Files
`render60.py`, `nifty_scenes.py`, `gold_kotak_scenes.py`, `cairo_skia.py` (the drawing engine, Skia-based),
`raw/` (2026-11-27_STATE.json, 2026-11-27_kotak_d.json, 2026-11-27_mtm.jsonl, mtm_live_2026-11-27.json,
live_book_2026-11-27.json, cepe_GOLD_quote.jsonl), `kotak/header.png`, `kotak/body.png`

## Setup
venv with numpy, pillow, imageio-ffmpeg, skia-python. pycairo is NOT needed: the scenes fall back to
`cairo_skia.py` automatically. The font falls back from "Segoe UI" to "Helvetica Neue" automatically, and the
₹ sign uses a per-glyph system fallback.

## Check first
```bash
REEL_ENGINE=skia python render60.py still 11.6 test_chart.png     # Nifty chart, captions
REEL_ENGINE=skia python render60.py still 30.3 test_gold.png      # Gold end frame with ₹51,175
REEL_ENGINE=skia python render60.py still 46.5 test_end.png       # end card +₹62,328
```
Look at both: the captions must be readable and the ₹ sign must render (not a box).

## Render
Env: `REEL_ENGINE=skia REEL_ENCODER=hevc_vt` (Apple hardware HEVC Main10 at 160 Mbps; 10-bit avoids banding).
16 GB RAM: use **3 workers max** (each is about 2–3 GB). Frames total: `python render60.py info` (3030 at 60 fps, 50.5 s).
Example split (Kotak frames 2136–2646 are the slowest, so they get the smallest chunk):
```bash
python render60.py worker 0 1100 p0.mov &
python render60.py worker 1100 2268 p1.mov &
python render60.py worker 2268 3030 p2.mov &
wait
```
Join (stream copy, no re-encode) with the imageio-ffmpeg binary:
`ffmpeg -f concat -safe 0 -i list.txt -c copy -tag:v hvc1 cinematic_27nov_4k60_master.mov`

## Deliverables (keep on the Mac)
1. `cinematic_27nov_4k60_master.mov`: HEVC 10-bit master
2. `cinematic_27nov_4k60_instagram.mp4`: H.264 high profile 4K60 for upload. Use `h264_videotoolbox -b:v 80M`,
   or `libx264 -crf 14 -preset slow -pix_fmt yuv420p`, plus `-movflags +faststart`
3. A 1080p preview under 25 MB, so the owner can view it on the phone over Remote Control
No audio: the owner adds the song in Instagram.
