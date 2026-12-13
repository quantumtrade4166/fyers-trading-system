"""
mcx_terminal/algo.py — the "Algo" tab (owner 23-Nov-2026): the SYNTHETIC TO-AND-FRO strategy on NIFTY / SENSEX.

The strategy runs inside the CE/PE engine (live_trading_options/cepe_imbalance, books NIFTY_SYN / SENSEX_SYN
paper on :47690 and NIFTY_SYN_LIVE / SENSEX_SYN_LIVE live on :47691 - the paper engine forwards *_LIVE paths).
This module only serves the page (/algo) and a NARROW proxy (/algo/api/...) to that engine:
  * only the four SYN books can be read or controlled through it (nothing else of the CE/PE engine)
  * arming LIVE needs the owner's Cloudflare email (same list as the MCX desk's LIVE arm)
The desk's own Access lock (access.py) already guards every path here.
"""
import asyncio
import contextvars
import json
import os
import re
import urllib.error
import urllib.request

from fastapi import Request
from fastapi.responses import FileResponse, JSONResponse, Response

from live_trading_options.mcx_terminal import audit
from live_trading_options.mcx_terminal import config as C

ENGINE = os.getenv("CEPE_URL", "http://127.0.0.1:47690")
BOOK = re.compile(r"^(NIFTY|SENSEX)_SYN2?(_LIVE)?$")       # _SYN = Synthetic (V1), _SYN2 = Premium (V2)
DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
GET_BOOK = {"history", "positions", "trades", "events", "live", "pnl", "chain", "hedge"}
POST_BOOK = {"control", "params", "auto", "reset", "order", "hedge"}      # hedge = owner 7-Dec timed hedge buys


_USER = contextvars.ContextVar("algo_user", default="")   # owner 13-Dec: desk login -> engine "by" on events


def _fetch(method, path, qs, body, user=None):
    url = f"{ENGINE}/{path}" + (f"?{qs}" if qs else "")
    hdr = {"Content-Type": "application/json"}
    user = _USER.get() if user is None else user
    if user and method == "POST":
        hdr["X-Cepe-User"] = str(user)[:60].encode("ascii", "replace").decode()   # owner 13-Dec: "by" on events
    req = urllib.request.Request(url, data=body if method == "POST" else None, method=method, headers=hdr)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def _bad(msg, code=400):
    return JSONResponse({"ok": False, "error": msg}, status_code=code)


def _allowed(method, parts):
    """(ok, why) for /algo/api/<parts...>."""
    if not parts:
        return False, "no path"
    head = parts[0]
    if method == "GET":
        if parts == ["state"] or parts == ["days"] or parts == ["health"]:
            return True, ""
        if head == "day" and len(parts) == 2 and (parts[1] == "live" or DAY.match(parts[1])):
            return True, ""
        if head in GET_BOOK and len(parts) == 2 and BOOK.match(parts[1].upper()):
            return True, ""
    if method == "POST":
        if head in POST_BOOK and len(parts) == 2 and BOOK.match(parts[1].upper()):
            if head in ("reset", "order") and parts[1].upper().endswith("_LIVE"):
                return False, "not on a LIVE book"
            return True, ""
        if head == "live" and len(parts) == 3 and parts[2] == "arm" and BOOK.match(parts[1].upper()) \
                and parts[1].upper().endswith("_LIVE"):
            return True, ""
    return False, f"{method} /{'/'.join(parts)} is not available on the Algo tab"


def _only_syn(raw: bytes, key: str) -> bytes:
    try:
        doc = json.loads(raw)
    except ValueError:
        return raw
    if isinstance(doc, dict) and isinstance(doc.get(key), list):
        doc[key] = [u for u in doc[key] if isinstance(u, dict) and BOOK.match(str(u.get("name", "")).upper())]
    return json.dumps(doc).encode()


def register(app, owner_users):
    """Add /algo + /algo/api/* to the desk's FastAPI app. owner_users() -> set of emails allowed to arm."""

    @app.get("/algo")
    async def algo_page():
        return FileResponse(C.STATIC / "algo.html", headers={"Cache-Control": "no-cache"})

    # ── trading journal (owner 3-Dec): every LIVE book-day's closed P&L, read from the saved files ──
    from live_trading_options.mcx_terminal import journal as J

    @app.get("/algo/journal")
    async def journal_page():
        return FileResponse(C.STATIC / "journal.html", headers={"Cache-Control": "no-cache"})

    @app.get("/algo/journal.json")
    async def journal_data():
        live_rows = []
        try:                                              # today's running MTM (engine forwards the live books)
            code, raw = await asyncio.to_thread(_fetch, "GET", "day/live", "", b"")
            if code == 200:
                live_rows = json.loads(raw).get("rows") or []
        except (urllib.error.URLError, OSError, ValueError):
            pass
        try:
            doc = await asyncio.to_thread(J.build, live_rows)
        except Exception as e:                            # never a blank page: say what broke
            return _bad(f"journal: {type(e).__name__}: {e}", 500)
        return JSONResponse(doc, headers={"Cache-Control": "no-store"})

    @app.get("/algo/journal/curve")
    async def journal_curve(date: str = "", book: str = ""):
        doc = await asyncio.to_thread(J.curve, date, book.upper())
        return JSONResponse(doc) if doc is not None else _bad("bad date or book")

    @app.get("/algo/journal/fills")
    async def journal_fills(date: str = "", book: str = ""):
        doc = await asyncio.to_thread(J.fills, date, book.upper())
        return JSONResponse({"fills": doc}) if doc is not None else _bad("bad date or book")

    @app.post("/algo/journal/note")
    async def journal_note(request: Request):
        try:
            doc = json.loads(await request.body() or b"{}")
            out = J.save_note(str(doc.get("date", "")), str(doc.get("note", "")))
        except ValueError as e:
            return _bad(str(e))
        try:
            audit.write("algo", user=request.scope.get("mcx_user", "local"), op="journal/note", body=doc)
        except Exception:
            pass
        return out

    @app.post("/algo/journal/kotak")
    async def journal_kotak(request: Request):
        """Owner types Kotak's own P&L for a book-day (contract note) - it replaces the book's figure."""
        user = request.scope.get("mcx_user", "local")
        if user not in owner_users():
            return _bad(f"{user} may not change Kotak P&L", 403)
        try:
            doc = json.loads(await request.body() or b"{}")
            out = J.save_kotak(str(doc.get("date", "")), str(doc.get("book", "")).upper(), doc.get("gross"), doc.get("net"))
        except ValueError as e:
            return _bad(str(e))
        try:
            audit.write("algo", user=user, op="journal/kotak", body=doc)
        except Exception:
            pass
        return out

    @app.api_route("/algo/api/{path:path}", methods=["GET", "POST"])
    async def algo_api(path: str, request: Request):
        parts = [p for p in path.strip("/").split("/") if p]
        ok, why = _allowed(request.method, parts)
        if not ok:
            return _bad(why, 403)
        user = request.scope.get("mcx_user", "local")
        _USER.set(str(user))
        body = await request.body() if request.method == "POST" else b""
        if request.method == "POST":
            try:
                doc = json.loads(body or b"{}")
            except ValueError:
                return _bad("bad JSON")
            if parts[0] == "live" or (parts[0] == "hedge" and parts[1].upper().endswith("_LIVE")):
                if user not in owner_users():           # live hedges are real orders: owner only
                    return _bad(f"{user} may not {'arm LIVE' if parts[0] == 'live' else 'change LIVE hedges'}", 403)
                doc["by"] = str(user)[:40]
                body = json.dumps(doc).encode()
            try:
                audit.write("algo", user=user, op="/".join(parts), body=doc)
            except Exception:
                pass
        try:
            code, raw = await asyncio.to_thread(_fetch, request.method, "/".join(parts), str(request.url.query), body)
        except (urllib.error.URLError, OSError) as e:
            return _bad(f"strategy engine not reachable ({type(e).__name__}) - it runs as VPS task CepeImbalance", 503)
        if parts == ["state"]:
            raw = _only_syn(raw, "underlyings")
        elif parts[0] == "day":
            raw = _only_syn(raw, "rows")
        return Response(content=raw, status_code=code, media_type="application/json")
