"""WhatsApp alert messages (whatsapp.py) — no real network: a fake post records what would be sent."""
import json

import pytest

from charts_terminal import whatsapp as W


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setattr(W, "load_env", lambda: None)
    for k in ("WHATSAPP_TOKEN", "WHATSAPP_PHONE_ID", "WHATSAPP_TO", "WHATSAPP_TEMPLATE", "WHATSAPP_LANG", "WHATSAPP_USERS"):
        monkeypatch.delenv(k, raising=False)
    return monkeypatch


def setup(env, **kw):
    base = {"WHATSAPP_TOKEN": "T0K", "WHATSAPP_PHONE_ID": "111", "WHATSAPP_TO": "+91 98765-43210",
            "WHATSAPP_TEMPLATE": "chart_alert"}
    for k, v in {**base, **kw}.items():
        env.setenv(k, v)


def test_clean_and_alert_text():
    assert W.clean("a\nb\t c     d") == "a · b · c d"
    assert len(W.clean("x" * 2000)) == W.MAX_LEN
    m = {"name": "Nifty breakout", "text": "NIFTY 50 Price crossing up 26000", "value": 26004.5, "tf": "5",
         "time": "14-Dec-2026 10:15:02", "message": "check\noptions"}
    t = W.alert_text(m)
    assert t == "🔔 Nifty breakout · NIFTY 50 Price crossing up 26000 · value 26,004.5 · 5 · 14-Dec-2026 10:15:02 IST · check · options"
    assert W.alert_text({"text": "X Price > 10", "value": 2950.0}) == "🔔 X Price > 10 · value 2,950"


def test_not_configured(env):
    wa = W.WhatsApp(post=lambda *a: pytest.fail("must not send"))
    assert not wa.configured() and wa.send("me@x", "hi") is False
    assert wa.public_status()["missing"] == ["WHATSAPP_TOKEN", "WHATSAPP_PHONE_ID", "WHATSAPP_TO"]


def test_template_message_sent(env):
    setup(env)
    sent = []
    wa = W.WhatsApp(post=lambda url, tok, body: sent.append((url, tok, body)) or (200, '{"messages":[{"id":"x"}]}'))
    assert wa.deliver("🔔 NIFTY crossed", sleep=lambda s: None)
    url, tok, body = sent[0]
    assert url == "https://graph.facebook.com/v21.0/111/messages" and tok == "T0K"
    assert body["to"] == "919876543210" and body["type"] == "template"
    assert body["template"]["name"] == "chart_alert" and body["template"]["language"] == {"code": "en"}
    assert body["template"]["components"][0]["parameters"][0]["text"] == "🔔 NIFTY crossed"
    st = wa.public_status()
    assert st["sent"] == 1 and st["to"] == "…3210" and "T0K" not in json.dumps(st)


def test_plain_text_mode_and_user_filter(env):
    setup(env, WHATSAPP_TEMPLATE="", WHATSAPP_USERS="Owner@x.com, b@y")
    wa = W.WhatsApp(post=lambda url, tok, body: (200, "{}"))
    assert wa.payload("hi", wa.cfg()) == {"messaging_product": "whatsapp", "to": "919876543210", "type": "text",
                                          "text": {"body": "hi"}}
    assert wa.configured("owner@x.com") and not wa.configured("other@z")


def test_errors_retry_and_stop(env):
    setup(env)
    calls = []

    def flaky(url, tok, body):
        calls.append(1)
        if len(calls) < 3:
            raise OSError("timed out")
        return 200, "{}"
    wa = W.WhatsApp(post=flaky)
    assert wa.deliver("x", sleep=lambda s: None) and len(calls) == 3          # retried twice, then sent

    calls.clear()
    bad = lambda url, tok, body: calls.append(1) or (401, json.dumps({"error": {"message": "Invalid OAuth access token", "code": 190}}))
    wa = W.WhatsApp(post=bad)
    assert not wa.deliver("x", sleep=lambda s: None) and len(calls) == 1      # bad token: no point retrying
    assert "Invalid OAuth access token (code 190)" in wa.status["last_error"] and wa.status["failed"] == 1
