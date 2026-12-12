"""Conversational-script voice samples (edge-tts). Only the script text is sent."""
import sys, asyncio, os
sys.stdout.reconfigure(encoding="utf-8")
import edge_tts
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results", "voice")
TEXT = ("So, I went through five years of NIFTY options data... and here's what I found. "
        "Hero-Zero buyers? They lose money eighty-five percent of the time. "
        "So I thought, okay, what if I just... become the seller? "
        "Ten lakh profit. On ten lots. After all the charges. "
        "And the biggest drawdown was only fifty-four thousand. Profit, every single year. "
        "The rules are really simple. On expiry day, at twelve thirty, you sell the twenty rupee call and the put. "
        "If a leg doubles, you exit. That's it. "
        "Sixty-four percent win rate, and a Sharpe of two point six seven. "
        "And honestly, the stop-loss is what saved it. The worst day went from minus one point four lakh... to just twenty-six thousand. "
        "So yeah. Be the casino. Not the gambler.")
VOICES = {"andrew": "en-US-AndrewMultilingualNeural", "brian": "en-US-BrianMultilingualNeural"}

async def main():
    for name, v in VOICES.items():
        await edge_tts.Communicate(TEXT, v, rate="+5%").save(os.path.join(OUT, f"talk_{name}.mp3"))

asyncio.run(main())
