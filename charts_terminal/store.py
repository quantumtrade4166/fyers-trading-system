"""
charts_terminal/store.py — per-user persistence in one SQLite file.

Everything the user arranges (workspaces, layouts, watchlists, F&O favourites, drawings per symbol,
indicator templates, chart settings, alerts) is a JSON document keyed by (user, kind, key).
`user` is the Cloudflare Access e-mail on the VPS, "local" on the PC — users never see each other's rows.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time

from .config import DB_PATH

KINDS = {"workspace", "watchlist", "drawings", "indtemplate", "settings", "alert", "alertlog", "prefs", "basket",
         "paperbook"}
SERVER_ONLY = {"paperbook"}         # written by the server only (the paper book), never by a page


class Store:
    def __init__(self, path=DB_PATH):
        self.path = str(path)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("""CREATE TABLE IF NOT EXISTS docs (
            user TEXT NOT NULL, kind TEXT NOT NULL, key TEXT NOT NULL,
            body TEXT NOT NULL, updated REAL NOT NULL,
            PRIMARY KEY (user, kind, key))""")

    @staticmethod
    def _check(kind: str):
        if kind not in KINDS:
            raise ValueError(f"unknown kind {kind!r}")

    def get(self, user: str, kind: str, key: str):
        self._check(kind)
        with self._lock:
            r = self._db.execute("SELECT body FROM docs WHERE user=? AND kind=? AND key=?",
                                 (user, kind, key)).fetchone()
        return json.loads(r[0]) if r else None

    def put(self, user: str, kind: str, key: str, body) -> float:
        self._check(kind)
        now = time.time()
        txt = json.dumps(body, separators=(",", ":"))
        if len(txt) > 5_000_000:
            raise ValueError("document too large")
        with self._lock:
            self._db.execute("INSERT INTO docs(user,kind,key,body,updated) VALUES(?,?,?,?,?) "
                             "ON CONFLICT(user,kind,key) DO UPDATE SET body=excluded.body, "
                             "updated=excluded.updated", (user, kind, key, txt, now))
        return now

    def delete(self, user: str, kind: str, key: str) -> bool:
        self._check(kind)
        with self._lock:
            c = self._db.execute("DELETE FROM docs WHERE user=? AND kind=? AND key=?", (user, kind, key))
        return c.rowcount > 0

    def list(self, user: str, kind: str, with_body: bool = False) -> list[dict]:
        self._check(kind)
        with self._lock:
            rows = self._db.execute(
                f"SELECT key, updated{', body' if with_body else ''} FROM docs "
                "WHERE user=? AND kind=? ORDER BY updated DESC", (user, kind)).fetchall()
        out = []
        for r in rows:
            d = {"key": r[0], "updated": r[1]}
            if with_body:
                d["body"] = json.loads(r[2])
            out.append(d)
        return out

    def all_users(self, kind: str) -> list[tuple[str, str, dict]]:
        """(user, key, body) for every user — used by the server-side alert engine only."""
        self._check(kind)
        with self._lock:
            rows = self._db.execute("SELECT user, key, body FROM docs WHERE kind=?", (kind,)).fetchall()
        return [(u, k, json.loads(b)) for u, k, b in rows]
