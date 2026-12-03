"""
options/breeze/to_qrec.py — turn a Breeze 1-second day into a .qrec tick file the CE/PE engine replays.

Why: replay_syn.run_day plays .qrec ticks through the REAL Synthetic To-and-Fro code (same strategy, same
PaperBook fills, same charges). Breeze 1-second bars have no bid / ask, so each bar close becomes one tick
with a modelled spread around it (measured on our own SENSEX expiry-day recordings 19/26-Nov-2026):

    mid <= 400  : spread = max(0.05, 0.2% of price)   (real median 0.05 under Rs 20, ~0.2% up to Rs 400)
    mid  > 400  : spread = 1.3% of price               (deep ITM, rarely traded by the book)
    rounded UP to the 0.05 tick. `--spread-mult` scales it (1.0 = measured median, 2.0 = stress).

Input   data/BREEZE_OPTIONS/{IDX}_1S/{date}/options_1s.parquet + index_1s.parquet
Output  data/quotes_breeze/{date}/{IDX}.qrec   (keys "bse_fo|84000CE", spot key as in config.UNDERLYINGS)

    .venv\\Scripts\\python.exe -m options.breeze.to_qrec SENSEX 2026-11-26 [more dates] [--spread-mult 1.0]
"""
import sys
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

import argparse
import json
import math
import struct
import zlib
from pathlib import Path

import numpy as np
import pandas as pd

from live_trading_options.cepe_imbalance import config as C

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "data" / "BREEZE_OPTIONS"
OUT = ROOT / "data" / "quotes_breeze"
IST_OFF = 5.5 * 3600
SEG = {"NIFTY": "nse_fo", "SENSEX": "bse_fo"}


def epoch(ts: pd.Series) -> pd.Series:
    """IST-naive bar start -> epoch seconds at the END of that second."""
    return (ts - pd.Timestamp("1970-01-01")).dt.total_seconds() - IST_OFF + 0.999


def spread(px: np.ndarray, mult: float) -> np.ndarray:
    s = np.where(px <= 400, np.maximum(0.05, 0.002 * px), 0.013 * px) * mult
    return np.ceil(np.round(s / 0.05, 6)) * 0.05


def convert(idx: str, date: str, mult: float = 1.0, out=OUT) -> Path:
    d = SRC / f"{idx}_1S" / date
    o = pd.read_parquet(d / "options_1s.parquet")
    ix = pd.read_parquet(d / "index_1s.parquet")
    exp = str(pd.Timestamp(o["expiry"].iloc[0]).date())
    seg, spot = SEG[idx], C.UNDERLYINGS[idx]["spot"]

    o = o.sort_values(["datetime", "strike_price", "option_type"])
    o["kind"] = np.where(o["option_type"].str.upper().str.startswith("C"), "CE", "PE")
    o["key"] = seg + "|" + o["strike_price"].astype(str) + o["kind"]
    o["cumvol"] = o.groupby("key")["volume"].cumsum()
    # bar labelled hh:mm:ss covers that second; its close is known at the end of it
    o["t"] = o["datetime"].astype("int64") / 1e6 - IST_OFF + 0.999 if o["datetime"].dtype.str.endswith("[us]") \
        else o["datetime"].astype("int64") / 1e9 - IST_OFF + 0.999
    px = o["close"].to_numpy(float)
    sp = spread(px, mult)
    bid = np.maximum(0.05, np.round((px - sp / 2) / 0.05) * 0.05)
    ask = np.round((bid + sp) / 0.05) * 0.05
    o["bid"], o["ask"] = bid.round(2), ask.round(2)

    ix = ix.sort_values("datetime")
    ix_t = epoch(ix["datetime"]).to_numpy()

    meta_all = {k: [f"{idx}{exp}{int(s)}{kd}", kd, exp, float(s)]
                for k, s, kd in o[["key", "strike_price", "kind"]].drop_duplicates().itertuples(index=False)}
    meta_all[spot] = [spot, "SPOT", "", 0]
    # The replay chain keeps a strike only if BOTH its CE and PE are listed. The download fetched calls and
    # puts over different ranges (deep ITM skipped), so e.g. 83000 PE existed without 83000 CE and the book
    # could not sell 83000 PE (26-Nov OTM 2: "no price for PE 83000", every later adjustment missed).
    # List the missing side too - it just never gets a price.
    extra = {}
    for k, (sym, kd, e, st) in list(meta_all.items()):
        if kd in ("CE", "PE"):
            other = "PE" if kd == "CE" else "CE"
            ko = f"{seg}|{int(st)}{other}"
            if ko not in meta_all:
                extra[ko] = [f"{idx}{exp}{int(st)}{other}", other, exp, st]
    meta_all.update(extra)

    rows_ix = [[round(t, 3), spot, float(c), None, None, None, None, None, None]
               for t, c in zip(ix_t, ix["close"].to_numpy(float))]
    rows_o = [[round(t, 3), k, float(c), float(b), float(a), 1000, 1000, int(v), None]
              for t, k, c, b, a, v in zip(o["t"].to_numpy(), o["key"].to_numpy(), px, o["bid"].to_numpy(),
                                          o["ask"].to_numpy(), o["cumvol"].to_numpy())]
    rows = sorted(rows_ix + rows_o, key=lambda r: (r[0], r[1] != spot))

    p = out / date / f"{idx}.qrec"
    p.parent.mkdir(parents=True, exist_ok=True)
    seen = set(extra)
    with open(p, "wb") as f:
        z = zlib.compress(json.dumps({"meta": extra, "rows": []}, separators=(",", ":")).encode(), 6)
        f.write(struct.pack("<I", len(z)) + z)
        CH = 20_000
        for i in range(0, len(rows), CH):
            chunk = rows[i:i + CH]
            meta = {}
            for r in chunk:
                if r[1] not in seen:
                    seen.add(r[1])
                    meta[r[1]] = meta_all[r[1]]
            z = zlib.compress(json.dumps({"meta": meta, "rows": chunk}, separators=(",", ":")).encode(), 6)
            f.write(struct.pack("<I", len(z)) + z)
    return p


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("idx")
    ap.add_argument("dates", nargs="+")
    ap.add_argument("--spread-mult", type=float, default=1.0)
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    for dd in a.dates:
        p = convert(a.idx.upper(), dd, a.spread_mult, Path(a.out) if a.out else OUT)
        print(f"{dd}: {p}  {p.stat().st_size / 1e6:.1f} MB", flush=True)
