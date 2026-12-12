"""Andrew voice-over for the Hero-Zero reel, one clip per slide (edge-tts; only the script text is sent).
Writes results/voice/andrew_line{i}.mp3 and results/voice/andrew_timing.json:
  {"lines": [secs...], "scene_durs": [secs...], "lead": 0.25}
Scene length = max(visual minimum, lead + voice + tail) so every line finishes on its own slide.
The reel script (--voice) reads the timing and mixes the clips at each slide's start."""
import sys, asyncio, os, json, subprocess
sys.stdout.reconfigure(encoding="utf-8")
import edge_tts, imageio_ffmpeg

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "results", "voice")
FF = imageio_ffmpeg.get_ffmpeg_exe()
VOICE, RATE = "en-US-AndrewMultilingualNeural", "+10%"
LEAD, TAIL = 0.2, 0.35
LINES = [
    "So, I went through five years of NIFTY options data... and here's what I found. Hero-Zero buyers? They lose money eighty-five percent of the time.",
    "So I thought, okay, what if I just... become the seller? Ten lakh profit. On ten lots. After all the charges.",
    "And the biggest drawdown was only fifty-four thousand.",
    "Profit, every single year.",
    "The rules are really simple. On expiry day, at twelve thirty, you sell the twenty rupee call and the put. If a leg doubles, you exit. That's it.",
    "Sixty-four percent win rate. An average win of about nine thousand three hundred rupees. An expectancy ratio of two point eight three. And a Sharpe of two point six seven.",
    "And honestly, the stop-loss is what saved it. The worst day went from minus one point four lakh... to just twenty-six thousand.",
    "So yeah. Be the casino. Not the gambler.",
]
VISUAL_MIN = [4.2, 4.2, 4.4, 4.0, 5.0, 5.0, 5.0, 3.2]   # slides need at least this long for their animations


def secs(path):
    r = subprocess.run([FF, "-i", path, "-f", "null", "-"], capture_output=True, text=True).stderr
    t = [l for l in r.split("time=")][-1].split()[0]
    h, m, s = t.split(":"); return int(h) * 3600 + int(m) * 60 + float(s)


async def main():
    for i, t in enumerate(LINES):
        path = os.path.join(OUT, f"andrew_line{i}.mp3")
        for attempt in range(5):
            try:
                await edge_tts.Communicate(t, VOICE, rate=RATE).save(path); break
            except Exception as e:
                print(f"line {i} attempt {attempt + 1} failed: {type(e).__name__}"); await asyncio.sleep(5 * (attempt + 1))
        else:
            sys.exit(f"line {i}: voice service kept failing")
        await asyncio.sleep(1.5)

asyncio.run(main())
lens = [secs(os.path.join(OUT, f"andrew_line{i}.mp3")) for i in range(len(LINES))]
durs = [round(max(v, LEAD + l + TAIL), 2) for v, l in zip(VISUAL_MIN, lens)]
json.dump(dict(lines=lens, scene_durs=durs, lead=LEAD), open(os.path.join(OUT, "andrew_timing.json"), "w"), indent=1)
for i, (l, d) in enumerate(zip(lens, durs)):
    print(f"slide {i}: voice {l:5.2f}s  -> slide {d:5.2f}s")
print(f"total {sum(durs):.1f}s")
