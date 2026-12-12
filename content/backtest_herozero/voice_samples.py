"""Voice-over samples for the Hero-Zero seller reel (Microsoft neural voices via edge-tts). Script text only is sent."""
import sys, asyncio, os
sys.stdout.reconfigure(encoding="utf-8")
import edge_tts
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results", "voice")
LINES = [
    "I backtested five years of NIFTY options data. Hero-Zero buyers lose, eighty-five percent of the time.",
    "So I became the seller. Ten lakh profit, on ten lots, after all charges.",
    "Biggest drawdown? Just fifty-four thousand.",
    "Profit, in every single year.",
    "The rules. On expiry day, at twelve thirty, sell the twenty rupee call and put. Exit a leg if its price doubles.",
    "Sixty-four percent win rate. Sharpe ratio, two point six seven.",
    "The stop-loss cut the worst day, from one point four lakh, to twenty-six thousand.",
    "Be the casino. Not the gambler.",
]
TEXT = " ".join(LINES)
VOICES = {"prabhat_male": "en-IN-PrabhatNeural", "neerja_female": "en-IN-NeerjaNeural"}

async def main():
    for name, v in VOICES.items():
        path = os.path.join(OUT, f"voice_sample_{name}.mp3")
        await edge_tts.Communicate(TEXT, v, rate="+15%").save(path)
        print("wrote", path)

asyncio.run(main())
