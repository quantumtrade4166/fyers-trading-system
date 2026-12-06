"""NSE end-of-day prices for the chain / F&O board when Kite is not logged in."""
import datetime as dt
import sys

sys.stdout.reconfigure(encoding="utf-8")

from charts_terminal import eod as E

HEAD = ("TradDt,BizDt,Sgmt,Src,FinInstrmTp,FinInstrmId,ISIN,TckrSymb,SctySrs,XpryDt,FininstrmActlXpryDt,StrkPric,"
        "OptnTp,FinInstrmNm,OpnPric,HghPric,LwPric,ClsPric,LastPric,PrvsClsgPric,UndrlygPric,SttlmPric,OpnIntrst,"
        "ChngInOpnIntrst,TtlTradgVol,TtlTrfVal,TtlNbOfTxsExctd,SsnId,NewBrdLotQty,Rmks,Rsvd1,Rsvd2,Rsvd3,Rsvd4\n")
FO = HEAD + (
    "2026-12-04,2026-12-04,FO,NSE,IDF,58875,,NIFTY,,2026-12-29,2026-12-29,,,NIFTY26DECFUT,25799.30,25919.00,25580.00,"
    "25843.60,25830.80,25789.30,25698.90,25843.60,12010310,-89050,75010,1,1,F1,65,,,,,\n"
    "2026-12-04,2026-12-04,FO,NSE,IDO,1,,NIFTY,,2026-12-15,2026-12-15,25200.00,PE,X,100.00,150.90,58.00,"
    "64.80,66.25,90.00,25698.90,64.80,680940,86710,49664,1,1,F1,65,,,,,\n")
CM = HEAD + ("2026-12-04,2026-12-04,CM,NSE,STK,2885,INE,RELIANCE,EQ,,,,,R,1335.50,1346.70,1322.60,1341.60,1341.60,"
             "1335.70,,1341.60,,,16641669,1,1,F1,1,,,,,\n")


def test_eod_quotes(tmp_path, monkeypatch):
    monkeypatch.setattr(E, "DIR", tmp_path)
    monkeypatch.setattr(E, "ist_now", lambda: dt.datetime(2026, 12, 6, 18, 0))      # Sunday
    asked = []

    def fetch(seg, d):
        asked.append((seg, d))
        return (FO if seg == "fo" else CM).encode() if d == dt.date(2026, 12, 4) else None
    f = E.EodFiles(fetch=fetch)
    got = f.fo_quotes("NIFTY")
    assert got["date"] == dt.date(2026, 12, 4) and got["spot"] == 25698.9
    put = got["quotes"][("2026-12-15", 25200.0, "PE")]
    assert put["last_price"] == 64.8 and put["ohlc"]["close"] == 90.0
    assert put["volume"] == 49664 * 65 and put["oi"] == 680940 and put["prev_oi"] == 680940 - 86710
    fut = got["quotes"][("2026-12-29", None, "FUT")]
    assert fut["last_price"] == 25843.6
    assert all(d.weekday() < 5 for _, d in asked)                                    # no weekend requests
    n = len(asked)
    f2 = E.EodFiles(fetch=lambda *a: (_ for _ in ()).throw(AssertionError("must use the saved file")))
    assert f2.fo_quotes("NIFTY")["spot"] == 25698.9
    d, eq = f.equity_quotes()
    assert eq["RELIANCE"]["last_price"] == 1341.6 and eq["RELIANCE"]["ohlc"]["close"] == 1335.7
    assert len(asked) == n + 1                                                       # cash file: one more call
    assert E.label(d) == "NSE end-of-day close 04-Dec-2026"
