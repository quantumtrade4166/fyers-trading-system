"""
charts_terminal/access.py — the terminal's own login lock (second lock behind Cloudflare Access).

Same rules as the MCX desk (live_trading_options/mcx_terminal/access.py, whose verifier this reuses):
  * EXTERNAL request (came through Cloudflare, or Host is not localhost) must carry Cloudflare Access's
    signed token, verified against the team's keys, the application AUD and expiry.
  * FAIL CLOSED: without CHARTS_ACCESS_TEAM/AUD (falls back to the MCX_ACCESS_* values) every external
    request is refused (HTTP 403 / websocket close 4403).
  * Local requests (on the VPS or through an SSH tunnel) are allowed as user "local".
The verified e-mail becomes scope["charts_user"] — the only identity the terminal trusts (a plain
header a caller could type is never used).
"""
from __future__ import annotations

import logging
import os
import time

from .config import load_env

log = logging.getLogger("charts.access")


def _env(k: str) -> str:
    return (os.getenv(f"CHARTS_ACCESS_{k}") or os.getenv(f"MCX_ACCESS_{k}") or "").strip()


class ChartsAccess:
    """Pure ASGI middleware (HTTP + WebSocket)."""

    def __init__(self, app, team: str | None = None, aud: str | None = None, emails: str | None = None):
        load_env()
        # the MCX verifier: same JWT checks, tested there (test_terminal.test_access_guard)
        from live_trading_options.mcx_terminal.access import AccessGuard
        self.app = app
        self.g = AccessGuard(app, team if team is not None else _env("TEAM"),
                             aud if aud is not None else _env("AUD"),
                             emails if emails is not None else _env("EMAILS"))
        self._denied_log_at = 0.0
        if not (self.g.team and self.g.aud):
            log.warning("login lock NOT configured (CHARTS_ACCESS_* / MCX_ACCESS_*): outside visitors refused")

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        h = self.g._headers(scope)
        if not self.g.is_external(h):
            scope["charts_user"] = "local"
            return await self.app(scope, receive, send)
        ok, why = await self.g._verify_cached(self.g.token_of(h))
        if ok:
            scope["charts_user"] = why or "unknown"
            return await self.app(scope, receive, send)
        now = time.time()
        if now - self._denied_log_at > 30:
            self._denied_log_at = now
            log.warning("refused %s %s from %s: %s", scope["type"], scope.get("path"),
                        h.get("cf-connecting-ip", "?"), why)
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 4403})
            return
        body = f"403 - Charts terminal: {why}".encode()
        await send({"type": "http.response.start", "status": 403,
                    "headers": [(b"content-type", b"text/plain; charset=utf-8"),
                                (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})
