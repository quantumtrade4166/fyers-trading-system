"""Live crude MTM (MCX desk mirror of Kotak) -> results/mtm_crude_{DAY}.csv. Usage: build_crude.py 20261207 <json>"""
import sys, json, pandas as pd, datetime as dt
day, src = sys.argv[1], sys.argv[2]
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
d = json.load(open(src))
s = pd.Series([r[1] for r in d], index=[dt.datetime.fromtimestamp(r[0], IST).replace(tzinfo=None) for r in d])
s = s[~s.index.duplicated(keep="last")].resample("5s").last().ffill()
s.rename("crude").to_csv(f"results/mtm_crude_{day}.csv")
print(f"{s.index[0]} -> {s.index[-1]}  close {s.iloc[-1]:.0f}  peak {s.max():.0f}  low {s.min():.0f}")
