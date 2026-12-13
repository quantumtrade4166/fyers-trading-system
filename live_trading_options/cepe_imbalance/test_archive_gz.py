"""cepe_imbalance/test_archive_gz.py — owner 13-Dec-2026: finished days' MTM history is gzipped on the VPS
(tools/data_archive/archive.py) and every reader still sees the same rows; settings changes record the desk login."""
import gzip
import json
import types

import asyncio

from live_trading_options.cepe_imbalance import config as C
from live_trading_options.cepe_imbalance import days
from live_trading_options.cepe_imbalance import engine as ENG
from live_trading_options.cepe_imbalance import service as S
from live_trading_options.cepe_imbalance import st_sim


def _post(path, body, headers=None):
    """Plain ASGI POST to the service app -> (status, parsed JSON)."""
    raw = json.dumps(body).encode()
    hdrs = [(b"content-type", b"application/json"), (b"content-length", str(len(raw)).encode())]
    hdrs += [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "http",
             "path": path, "raw_path": path.encode(), "query_string": b"", "root_path": "", "headers": hdrs,
             "client": ("127.0.0.1", 1), "server": ("127.0.0.1", 80)}
    sent, out = [False], {"status": 0, "body": b""}

    async def receive():
        if sent[0]:
            return {"type": "http.disconnect"}
        sent[0] = True
        return {"type": "http.request", "body": raw, "more_body": False}

    async def send(m):
        if m["type"] == "http.response.start":
            out["status"] = m["status"]
        elif m["type"] == "http.response.body":
            out["body"] += m.get("body", b"")

    asyncio.run(S.app(scope, receive, send))
    return out["status"], json.loads(out["body"] or b"{}")


def _rows(n=500):
    return [{"t": 1000.0 + i * 0.5, "mtm": float((i * 37) % 900 - 450), "imb": None} for i in range(n)]


def _write(path, rows, gz=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(r) + "\n" for r in rows)
    if gz:
        with gzip.open(path.with_name(path.name + ".gz"), "wt", encoding="utf-8") as fh:
            fh.write(text)
    else:
        path.write_text(text, encoding="utf-8")


def test_days_reads_gz_history_same_rows_and_stats(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "DATA", tmp_path)
    days._cache.clear()
    rows = _rows()
    _write(tmp_path / "history" / "2026-11-02" / "NIFTY_SYN2_LIVE.jsonl", rows)
    _write(tmp_path / "history" / "2026-11-03" / "NIFTY_SYN2_LIVE.jsonl", rows, gz=True)
    assert days.history("2026-11-02", "NIFTY_SYN2_LIVE") == rows
    assert days.history("2026-11-03", "NIFTY_SYN2_LIVE") == rows
    a = days.hist_stats("2026-11-02", "NIFTY_SYN2_LIVE")
    b = days.hist_stats("2026-11-03", "NIFTY_SYN2_LIVE")
    for k in ("n", "mtm_high", "mtm_low", "last_mtm", "ds"):
        assert a[k] == b[k]
    assert days.resolve(tmp_path / "history" / "2026-11-03" / "NIFTY_SYN2_LIVE.jsonl").name.endswith(".gz")
    assert days.history("2026-11-04", "NIFTY_SYN2_LIVE") == []                     # missing day: empty, no error


def test_plain_file_wins_while_both_exist_and_truncated_gz_never_raises(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "DATA", tmp_path)
    days._cache.clear()
    p = tmp_path / "history" / "2026-11-05" / "X.jsonl"
    _write(p, _rows(10))
    _write(p, _rows(20), gz=True)
    assert len(days.history("2026-11-05", "X")) == 10                              # mid-compression: plain first
    p.unlink()
    g = p.with_name("X.jsonl.gz")
    g.write_bytes(g.read_bytes()[:-30])                                           # damaged gzip
    days._cache.clear()
    assert isinstance(days.history("2026-11-05", "X"), list)


def test_journal_digest_from_gz(tmp_path, monkeypatch):
    from live_trading_options.mcx_terminal import journal as J
    monkeypatch.setattr(J, "CEPE_DATA", tmp_path)
    monkeypatch.setattr(J, "CACHE", tmp_path / "cache")
    J._memo.clear()
    rows = [{"t": 1796701502.0 + i, "mtm": float(i % 50 - 20)} for i in range(400)]
    _write(tmp_path / "history" / "2026-11-02" / "NIFTY_SYN2_LIVE.jsonl", rows)
    _write(tmp_path / "history" / "2026-11-03" / "NIFTY_SYN2_LIVE.jsonl", rows, gz=True)
    a, b = J.digest("2026-11-02", "NIFTY_SYN2_LIVE"), J.digest("2026-11-03", "NIFTY_SYN2_LIVE")
    assert a and b
    for k in ("hi", "lo", "last", "curve"):
        assert a[k] == b[k]


def test_st_sim_sees_gz_history(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "DATA", tmp_path)
    _write(tmp_path / "history" / "2026-11-03" / "NIFTY.jsonl", _rows(5), gz=True)
    assert days.resolve(tmp_path / "history" / "2026-11-03" / "NIFTY.jsonl").exists()
    assert hasattr(st_sim, "sim_digest")


def test_runner_event_records_the_desk_login():
    r = types.SimpleNamespace(events=[], persist=False)
    tok = ENG.ACTOR.set("owner@example.com")
    try:
        ENG.Runner.event(r, "params", lots=5)
    finally:
        ENG.ACTOR.reset(tok)
    ENG.Runner.event(r, "adjust", action="roll")                                  # strategy thread: no login
    assert r.events[0]["by"] == "owner@example.com" and r.events[0]["lots"] == 5
    assert "by" not in r.events[1]
    tok = ENG.ACTOR.set("someone")
    try:
        ENG.Runner.event(r, "live_arm", armed=True, by="risk watchdog")           # an explicit "by" is kept
    finally:
        ENG.ACTOR.reset(tok)
    assert r.events[2]["by"] == "risk watchdog"


def test_service_passes_the_header_to_the_engine(monkeypatch):
    seen = {}

    def set_params(name, changes):
        seen["who"] = ENG.ACTOR.get()
        return {"ok": True}

    monkeypatch.setattr(S, "E", types.SimpleNamespace(runners={"NIFTY_SYN2": None}, set_params=set_params))
    monkeypatch.setattr(S, "_name", lambda n: n)
    monkeypatch.setattr(C, "ROLE", "live")
    assert _post("/params/NIFTY_SYN2", {"lots": 3}, {"X-Cepe-User": "a@b.c"})[1]["ok"]
    assert seen["who"] == "a@b.c"
    _post("/params/NIFTY_SYN2", {"lots": 3})
    assert seen["who"] == ""


def test_paper_engine_forwards_the_login_to_the_live_engine(monkeypatch):
    got = {}

    def fake(method, path, body=None, timeout=5.0, user=""):
        got.update(method=method, path=path, user=user)
        return 200, b'{"ok": true}', "application/json"

    monkeypatch.setattr(S, "_live_call", fake)
    monkeypatch.setattr(C, "ROLE", "paper")
    st, _ = _post("/params/NIFTY_SYN2_LIVE", {"lots": 2}, {"X-Cepe-User": "owner@x.y"})
    assert st == 200 and got["user"] == "owner@x.y" and got["path"] == "/params/NIFTY_SYN2_LIVE"


def test_desk_sends_the_login_header(monkeypatch):
    from live_trading_options.mcx_terminal import algo as A
    sent = {}

    class _R:
        status = 200

        def read(self):
            return b"{}"

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_open(req, timeout=0):
        sent["hdr"] = dict(req.header_items())
        return _R()

    monkeypatch.setattr(A.urllib.request, "urlopen", fake_open)
    A._fetch("POST", "params/NIFTY_SYN2_LIVE", "", b"{}", "owner@x.y")
    assert sent["hdr"].get("X-cepe-user") == "owner@x.y"
    A._fetch("GET", "state", "", b"", "owner@x.y")
    assert "X-cepe-user" not in sent["hdr"]
