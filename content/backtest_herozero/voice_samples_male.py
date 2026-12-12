"""More male voice samples for the Hero-Zero seller reel (edge-tts). Only the script text is sent."""
import sys, asyncio, os
sys.stdout.reconfigure(encoding="utf-8")
import edge_tts
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results", "voice")
TEXT = ("I backtested five years of NIFTY options data. Hero-Zero buyers lose money eighty-five percent of the time. "
        "So I became the seller. Ten lakh rupees profit on ten lots, after all charges. "
        "Biggest drawdown? Just fifty-four thousand. And a profit in every single year. "
        "The rules are simple. On expiry day, at twelve thirty, sell the twenty rupee call and put. "
        "Exit a leg if its price doubles. "
        "Sixty-four percent win rate. A Sharpe ratio of two point six seven. "
        "And the stop-loss cut the worst day from one point four lakh to just twenty-six thousand. "
        "Be the casino. Not the gambler.")
VOICES = {"1_andrew": "en-US-AndrewMultilingualNeural", "2_brian": "en-US-BrianMultilingualNeural",
          "3_christopher": "en-US-ChristopherNeural", "4_guy": "en-US-GuyNeural",
          "5_ryan_uk": "en-GB-RyanNeural", "6_william_au": "en-AU-WilliamMultilingualNeural"}

async def main():
    for name, v in VOICES.items():
        await edge_tts.Communicate(TEXT, v, rate="+10%").save(os.path.join(OUT, f"male_{name}.mp3"))

asyncio.run(main())
