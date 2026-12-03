"""
mcx_terminal/test_journal.py — the Algo journal reads LIVE book-days from the CE/PE engine's saved files.

    .venv\\Scripts\\python.exe -m pytest -q live_trading_options/mcx_terminal/test_journal.py
"""
import json

from live_trading_options.mcx_terminal import journal as J


def _book(root, date, book, trades, positions, events=(), hist=()):
    d = root / "books" / date
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{book}_trades.jsonl").write_text("".join(json.dumps(t) + "\n" for t in trades), encoding="utf-8")
    (d / f"{book}.json").write_text(json.dumps({"positions": {str(i): p for i, p in enumerate(positions)}}), encoding="utf-8")
    (d / f"{book}_events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
    if hist:
        h = root / "history" / date
        h.mkdir(parents=True, exist_ok=True)
        (h / f"{book}.jsonl").write_text("".join(json.dumps(x) + "\n" for x in hist), encoding="utf-8")


def _t(time, side, kind, strike, lots, price, reason):
    return {"time": time, "side": side, "kind": kind, "strike": strike, "lots": lots, "price": price, "reason": reason,
            "symbol": f"X{strike}{kind}", "expiry": "2026-12-03"}


def test_rows_pnl_exits_and_only_live_books(tmp_path, monkeypatch):
    monkeypatch.setattr(J, "CEPE_DATA", tmp_path)
    monkeypatch.setattr(J, "CACHE", tmp_path / "cache")
    monkeypatch.setattr(J, "NOTES", tmp_path / "notes.json")
    J._memo.clear()
    trades = [_t("14:45:00.1", "SELL", "CE", 84000, 7, 190, "entry [1/1]"), _t("14:45:00.2", "SELL", "PE", 83200, 7, 170, "entry [1/1]"),
              _t("14:53:00.1", "SELL", "CE", 83800, 7, 230, "entry again [1/1]"),
              _t("15:20:00.1", "BUY", "CE", 84000, 7, 150, "exit time 15:20:00")]
    pos = [{"lots": 0, "realized": -1000.0, "unit_value": 20}, {"lots": 0, "realized": -500.5, "unit_value": 20}]
    ev = [{"time": "14:40:00", "event": "params", "lots": 7, "mtm_stop": 25000, "start_otm": 2},
          {"time": "14:45:00", "event": "start"}, {"time": "14:52:01", "event": "order_failed", "error": "boom"},
          {"time": "14:52:01", "event": "live_fault", "fault": "boom"}, {"time": "14:52:02", "event": "live_halted"},
          {"time": "14:53:04", "event": "start"}, {"time": "15:20:00", "event": "exit_time", "mtm": -1500.5},
          {"time": "15:20:01", "event": "session_end_square_off"}]
    hist = [{"t": 1796202900 + i, "mtm": v} for i, v in enumerate([0, 900, -2000, -1500.5])]
    _book(tmp_path, "2026-12-02", "SENSEX_SYN2_LIVE", trades, pos, ev, hist)
    _book(tmp_path, "2026-12-02", "SENSEX_SYN2", trades, pos)                 # paper: never in the journal
    _book(tmp_path, "2026-12-01", "NIFTY_SYN_LIVE", [], [])                   # armed, never traded: not a day
    rows = J.build()["rows"]
    assert [(r["date"], r["book"]) for r in rows] == [("2026-12-02", "SENSEX_SYN2_LIVE")]
    r = rows[0]
    assert r["strategy"] == "Premium" and r["und"] == "SENSEX" and r["lots"] == 7 and r["dte"] == 1
    assert r["strikes"] == 1                                                    # first entry only, not the re-entry
    assert r["gross"] == -1500.5 and r["net"] <= r["gross"]
    assert [x["why"] for x in r["exits"]] == ["fault halt", "exit time"]       # session-end mark dropped
    assert len(r["faults"]) == 1 and r["restarts"] == 1
    assert r["mtm_high"] == 900 and r["mtm_low"] == -2000
    assert r["params"]["mtm_stop"] == 25000
    assert J.curve("2026-12-02", "SENSEX_SYN2_LIVE")["points"]
    assert J.curve("2026-12-02", "../x") is None and J.fills("bad", "SENSEX_SYN2_LIVE") is None


def test_notes_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(J, "NOTES", tmp_path / "notes.json")
    assert J.save_note("2026-12-02", " changed OTM mid-trade ")["note"] == "changed OTM mid-trade"
    assert J.load_notes() == {"2026-12-02": "changed OTM mid-trade"}
    J.save_note("2026-12-02", "")
    assert J.load_notes() == {}


def test_kotak_check_and_owner_figure(tmp_path, monkeypatch):
    monkeypatch.setattr(J, "CEPE_DATA", tmp_path)
    monkeypatch.setattr(J, "CACHE", tmp_path / "cache")
    monkeypatch.setattr(J, "NOTES", tmp_path / "notes.json")
    monkeypatch.setattr(J, "KOTAK", tmp_path / "kotak.json")
    J._memo.clear()
    o = lambda side, sym, q, avg: {"side": side, "symbol": sym, "filled": q, "avg": avg, "oid": "1"}
    tr = [_t("09:15:00", "SELL", "CE", 100, 1, 50, "entry"), _t("10:00:00", "BUY", "CE", 100, 1, 40, "exit")]
    for t in tr:
        t["order_ids"] = ["1"]
    _book(tmp_path, "2026-12-01", "NIFTY_SYN2_LIVE", tr, [{"lots": 0, "realized": 650.0, "unit_value": 65}])
    (tmp_path / "books" / "2026-12-01" / "NIFTY_SYN2_LIVE_live.json").write_text(json.dumps(
        {"orders": [o("SELL", "X100CE", 65, 50), o("BUY", "X100CE", 65, 40)]}), encoding="utf-8")
    # 25-Nov-like: Kotak shows the leg never bought back; the book wrote it off at screen price
    tr2 = [_t("09:15:00", "SELL", "CE", 100, 1, 50, "entry"),
           {**_t("10:08:00", "BUY", "CE", 100, 1, 30, "FAULT: Kotak holds 0 short - closed outside the book?"), "order_ids": None}]
    tr2[0]["order_ids"] = ["2"]
    _book(tmp_path, "2026-11-25", "SENSEX_SYN2_LIVE", tr2, [{"lots": 0, "realized": 400.0, "unit_value": 20}])
    (tmp_path / "books" / "2026-11-25" / "SENSEX_SYN2_LIVE_live.json").write_text(json.dumps(
        {"orders": [o("SELL", "X100CE", 20, 50)]}), encoding="utf-8")
    rows = {r["date"]: r for r in J.build()["rows"]}
    assert rows["2026-12-01"]["check"]["verified"] and rows["2026-12-01"]["check"]["kotak_gross"] == 650.0
    bad = rows["2026-11-25"]["check"]
    assert not bad["verified"] and "outside the engine" in bad["why"] and "open" in bad["why"]
    J.save_kotak("2026-11-25", "SENSEX_SYN2_LIVE", "-1,234.5", "")
    r = {x["date"]: x for x in J.build()["rows"]}["2026-11-25"]
    assert r["gross"] == -1234.5 and r["book_gross"] == 400.0 and r["kotak"]["gross"] == -1234.5
    J.save_kotak("2026-11-25", "SENSEX_SYN2_LIVE", "", "")
    assert {x["date"]: x for x in J.build()["rows"]}["2026-11-25"]["gross"] == 400.0
