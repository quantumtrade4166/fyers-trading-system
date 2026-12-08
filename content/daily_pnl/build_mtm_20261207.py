import json, pandas as pd, numpy as np
from datetime import datetime, timezone, timedelta
IST=timezone(timedelta(hours=5,minutes=30)); D="2026-12-07"
grid=pd.date_range(f"{D} 09:15:00",f"{D} 15:29:55",freq="5s")
def ts(hms): return pd.Timestamp(f"{D} {hms}")
# Kotak synthetic book
rows=[json.loads(l) for l in open("NIFTY_SYN2_LIVE.jsonl")]
s=pd.Series([r["mtm"] for r in rows],index=[datetime.fromtimestamp(r["t"],IST).replace(tzinfo=None) for r in rows])
s=s[~s.index.duplicated(keep="last")]
kotak=s.reindex(grid,method="ffill").fillna(0)
# prices
px=pd.read_csv("px_20261207.csv");px["dt"]=[datetime.fromtimestamp(t,IST).replace(tzinfo=None) for t in px.t]
P={k:g.set_index("dt").ltp.reindex(grid,method="ffill") for k,g in px.groupby("sym")}
def leg(sym,q,ein,eprice,tout,xprice):
    m=pd.Series(0.0,index=grid); a=ts(ein); b=ts(tout)
    live=(grid>=a)&(grid<b); m[live]=q*(eprice-P[sym][live]); m[grid>=b]=q*(eprice-xprice); return m
vwap=leg("26100CE",390,"09:29:18",17.55,"15:10:02",23.283333)+leg("25400PE",390,"09:29:18",19.4,"15:10:02",5.7)
dn=leg("26050CE",390,"09:30:00",21.75,"15:14:00",28.65)+leg("25450PE",390,"09:30:01",28.05,"15:00:00",8.7)+leg("25650PE",390,"15:00:01",26.4,"15:14:01",22.95)
df=pd.DataFrame({"kotak":kotak,"kite_vwap":vwap,"kite_dn":dn});df["kite"]=df.kite_vwap+df.kite_dn;df["total"]=df.kotak+df.kite
df.to_csv("mtm_curves_20261207.csv")
print(df.iloc[-1].round(1).to_dict())
for c in ["kotak","kite","total"]: print(c,"min",round(df[c].min()),df[c].idxmin().time(),"max",round(df[c].max()),df[c].idxmax().time())
print(df.loc[[ts(x) for x in ["09:20:00","09:45:00","10:30:00","10:57:00","12:00:00","13:30:00","14:44:00","14:50:00","15:15:00"]]].round(0))
print("nan",df.isna().sum().to_dict())
