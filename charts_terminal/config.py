"""charts_terminal/config.py — paths, ports, clocks. One place for every constant."""
import datetime as dt
import os
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
CACHE = DATA / "cache"            # history cache (parquet per token/interval)
MASTER = DATA / "master"          # instrument CSVs, one per exchange per day
STATIC = HERE / "static"
DB_PATH = DATA / "terminal.db"

PORT = int(os.getenv("CHARTS_PORT", "47710"))
HOST = os.getenv("CHARTS_HOST", "127.0.0.1")

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
IST_OFFSET = 19_800               # chart time = UTC epoch + this, so the axis reads IST

# Exchange session opens (IST). Intraday bars are anchored to these.
SESSION_OPEN = {"NSE": (9, 15), "NFO": (9, 15), "BSE": (9, 15), "BFO": (9, 15),
                "CDS": (9, 0), "MCX": (9, 0), "INDICES": (9, 15)}
SESSION_CLOSE = {"NSE": (15, 30), "NFO": (15, 30), "BSE": (15, 30), "BFO": (15, 30),
                 "CDS": (17, 0), "MCX": (23, 55), "INDICES": (15, 30)}

# Kite history: biggest window (days) per request, by Kite interval name
KITE_MAX_DAYS = {"minute": 60, "3minute": 100, "5minute": 100, "10minute": 100,
                 "15minute": 200, "30minute": 200, "60minute": 400, "day": 2000}
KITE_PACE_S = float(os.getenv("CHARTS_KITE_PACE_S", "1.0"))   # ≤ 1 history call per second: the API key is
                                  # shared with live engines (Kite allows 3/s for the whole key)
KITE_QUOTE_GAP_S = 1.1            # quote calls (board, chain) at least this far apart (Kite: 1/s per key)
QUOTE_MIN_S = 5.0                 # board / chain snapshots are reused for this long

# Live
BUS_HOST, BUS_PORT = "127.0.0.1", 47670
MAX_LIVE_TOKENS = 800             # distinct tokens per day this service may add to the shared Kite
                                  # socket (Kite allows 3000; the bus never unsubscribes at Kite)
SECONDS_BUFFER = 6 * 3600         # 1-second bars kept per watched token


def ist_now() -> dt.datetime:
    return dt.datetime.now(IST)


def load_env():
    try:
        from dotenv import load_dotenv
        load_dotenv(REPO / "deployment" / ".env")
    except Exception:
        pass


for _p in (DATA, CACHE, MASTER):
    _p.mkdir(parents=True, exist_ok=True)
