"""Alert messages to WhatsApp through Meta's WhatsApp Cloud API (official).

Settings live in deployment/.env on the VPS (the owner types them in; nothing secret is in the code):
  WHATSAPP_TOKEN     permanent access token of a Meta "system user" with whatsapp_business_messaging
  WHATSAPP_PHONE_ID  the sending number's "Phone number ID" (Meta app > WhatsApp > API Setup)
  WHATSAPP_TO        your WhatsApp number with country code, digits only, e.g. 9198xxxxxxxx
  WHATSAPP_TEMPLATE  approved template with one body variable, e.g. chart_alert: "Chart alert: {{1}}"
                     (empty = plain text, which WhatsApp only delivers within 24 h of your last message
                     to the sending number)
  WHATSAPP_LANG      the template's language code (default en)
  WHATSAPP_USERS     optional: comma-separated terminal logins allowed to send (default: all)

Sending never blocks the alert engine: messages go into a queue, a worker thread posts them, retrying
twice. /api/whatsapp shows whether it is set up and the last result (never the token).
"""
from __future__ import annotations

import json
import logging
import os
import queue
import re
import threading
import time
import urllib.error
import urllib.request

from .config import ist_now, load_env

log = logging.getLogger("charts.whatsapp")

API = "https://graph.facebook.com/v21.0/{phone_id}/messages"
MAX_LEN = 900               # a template variable may not exceed 1024 characters
RETRIES = 3
BACKOFF_S = (0, 5, 20)


def clean(text: str) -> str:
    """WhatsApp template variables may not hold new lines, tabs or more than 4 spaces in a row."""
    t = re.sub(r"[\r\n\t]+", " · ", text or "")
    t = re.sub(r" {2,}", " ", t).strip()
    return t[:MAX_LEN - 1] + "…" if len(t) > MAX_LEN else t


def alert_text(m: dict) -> str:
    """One line for an alert that fired (the dict the alert engine sends to the browser)."""
    parts = [f"🔔 {m.get('name') or m.get('text')}"]
    if m.get("name") and m.get("text") and m["text"] != m["name"]:
        parts.append(m["text"])
    v = m.get("value")
    if isinstance(v, (int, float)):
        parts.append(f"value {v:,.2f}".rstrip("0").rstrip("."))
    if m.get("tf"):
        parts.append(f"{m['tf']}")
    if m.get("time"):
        parts.append(f"{m['time']} IST")
    if m.get("message"):
        parts.append(m["message"])
    return clean(" · ".join(parts))


class WhatsApp:
    def __init__(self, post=None):
        self._post = post or self._http_post
        self.q: queue.Queue = queue.Queue(maxsize=500)
        self.status = {"configured": False, "sent": 0, "failed": 0, "last_ok": None, "last_error": None}
        self._started = False

    # settings ----------------------------------------------------------------
    def cfg(self) -> dict:
        load_env()
        g = lambda k, d="": (os.getenv(k) or d).strip()
        users = {u.strip().lower() for u in g("WHATSAPP_USERS").split(",") if u.strip()}
        return {"token": g("WHATSAPP_TOKEN"), "phone_id": g("WHATSAPP_PHONE_ID"),
                "to": re.sub(r"\D", "", g("WHATSAPP_TO")), "template": g("WHATSAPP_TEMPLATE"),
                "lang": g("WHATSAPP_LANG", "en"), "users": users}

    def configured(self, user: str | None = None) -> bool:
        c = self.cfg()
        ok = bool(c["token"] and c["phone_id"] and c["to"])
        return ok and (user is None or not c["users"] or user.lower() in c["users"])

    def public_status(self, user: str | None = None) -> dict:
        c = self.cfg()
        return {**self.status, "configured": self.configured(user),
                "mode": "template " + c["template"] if c["template"] else "plain text (24-hour window)",
                "to": ("…" + c["to"][-4:]) if c["to"] else None,
                "missing": [k for k, v in (("WHATSAPP_TOKEN", c["token"]), ("WHATSAPP_PHONE_ID", c["phone_id"]),
                                           ("WHATSAPP_TO", c["to"])) if not v]}

    # sending -----------------------------------------------------------------
    def send(self, user: str, text: str) -> bool:
        """Queue one message for this terminal user; False when not set up for them (or the queue is full)."""
        if not self.configured(user):
            return False
        self._ensure_worker()
        try:
            self.q.put_nowait(clean(text))
            return True
        except queue.Full:
            self.status["failed"] += 1
            self.status["last_error"] = "queue full — too many alerts at once"
            return False

    def payload(self, text: str, c: dict) -> dict:
        if c["template"]:
            return {"messaging_product": "whatsapp", "to": c["to"], "type": "template",
                    "template": {"name": c["template"], "language": {"code": c["lang"]},
                                 "components": [{"type": "body", "parameters": [{"type": "text", "text": text}]}]}}
        return {"messaging_product": "whatsapp", "to": c["to"], "type": "text", "text": {"body": text}}

    def deliver(self, text: str, sleep=time.sleep) -> bool:
        c = self.cfg()
        err = None
        for i in range(RETRIES):
            if BACKOFF_S[i]:
                sleep(BACKOFF_S[i])
            try:
                code, body = self._post(API.format(phone_id=c["phone_id"]), c["token"], self.payload(text, c))
            except Exception as e:
                err = f"{e.__class__.__name__}: {e}"
                continue
            if 200 <= code < 300:
                self.status["sent"] += 1
                self.status["last_ok"] = ist_now().isoformat(timespec="seconds")
                return True
            err = f"HTTP {code}: {_meta_error(body)}"
            if code in (400, 401, 403, 404):          # wrong token / template / number: retrying will not help
                break
        self.status["failed"] += 1
        self.status["last_error"] = f"{ist_now():%d-%b %H:%M:%S} {err}"
        log.warning("WhatsApp send failed: %s", err)
        return False

    @staticmethod
    def _http_post(url: str, token: str, body: dict):
        req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                     headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                return r.status, r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "replace")

    def _ensure_worker(self):
        if self._started:
            return
        self._started = True
        threading.Thread(target=self._worker, name="whatsapp", daemon=True).start()

    def _worker(self):
        while True:
            text = self.q.get()
            try:
                self.deliver(text)
            except Exception as e:
                log.exception("WhatsApp worker: %s", e)


def _meta_error(body: str) -> str:
    try:
        e = json.loads(body).get("error", {})
        return f"{e.get('message', '')} (code {e.get('code')})".strip()
    except Exception:
        return (body or "")[:200]
