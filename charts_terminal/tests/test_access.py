"""Deploy prep — the login lock: outside visitors need a valid Cloudflare Access token; identity = its e-mail."""
import asyncio
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from charts_terminal.access import ChartsAccess

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class _K:
    def get_signing_key_from_jwt(self, t):
        return type("K", (), {"key": KEY.public_key()})()


def tok(aud="AUD1", email="me@x.com", exp=3600):
    return jwt.encode({"aud": aud, "email": email, "exp": int(time.time()) + exp,
                       "iss": "https://team1.cloudflareaccess.com"}, KEY, algorithm="RS256")


def make(team="team1", aud="AUD1"):
    seen = []

    async def inner(scope, receive, send):
        seen.append(scope.get("charts_user"))
    g = ChartsAccess(inner, team=team, aud=aud, emails="")
    g.g._keys = lambda: _K()
    return g, seen


def run(g, headers, typ="http"):
    sent = []

    async def send(m):
        sent.append(m)
    asyncio.run(g({"type": typ, "path": "/", "headers": [(k.encode(), v.encode()) for k, v in headers.items()]},
                  None, send))
    return sent


def test_lock():
    g, seen = make()
    run(g, {"host": "127.0.0.1:47710"})
    assert seen == ["local"]
    s = run(g, {"host": "charts.trading.contact", "cf-ray": "x"})
    assert s[0]["status"] == 403 and len(seen) == 1
    # a typed e-mail header is not an identity
    s = run(g, {"host": "charts.trading.contact", "cf-access-authenticated-user-email": "me@x.com"})
    assert s[0]["status"] == 403 and len(seen) == 1
    run(g, {"host": "charts.trading.contact", "cf-ray": "x", "cf-access-jwt-assertion": tok(email="Me@X.com")})
    assert seen[-1] == "me@x.com"
    run(g, {"host": "charts.trading.contact", "cookie": "CF_Authorization=" + tok(email="b@y.com")})
    assert seen[-1] == "b@y.com"
    s = run(g, {"host": "charts.trading.contact", "cf-access-jwt-assertion": tok(aud="OTHER")})
    assert s[0]["status"] == 403
    s = run(g, {"host": "charts.trading.contact", "cf-access-jwt-assertion": tok(exp=-60)})
    assert s[0]["status"] == 403
    s = run(g, {"host": "charts.trading.contact", "cf-ray": "x"}, typ="websocket")
    assert s == [{"type": "websocket.close", "code": 4403}]


def test_fail_closed():
    g, seen = make(team="", aud="")
    s = run(g, {"host": "charts.trading.contact", "cf-access-jwt-assertion": tok()})
    assert s[0]["status"] == 403 and seen == []
    run(g, {"host": "localhost:47710"})
    assert seen == ["local"]


def test_server_uses_verified_user():
    from charts_terminal import server
    req = type("R", (), {"scope": {"charts_user": "A@B.com"},
                         "headers": {"cf-access-authenticated-user-email": "evil@x.com"}})()
    assert server.user_of(req) == "a@b.com"
    assert server.user_of(type("R", (), {"scope": {}})()) == "local"
    assert any(m.cls is ChartsAccess for m in server.app.user_middleware)
