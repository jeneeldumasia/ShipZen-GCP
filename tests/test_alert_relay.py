"""The Alertmanager relay (infra/system/alert-relay/relay.py): message text and channels.

Standard library only, like the relay itself. Telegram and Resend are faked by
replacing urllib.request.urlopen, so nothing leaves the machine.
"""
import importlib.util
import io
import json
import pathlib
import urllib.error

import pytest

RELAY = pathlib.Path(__file__).resolve().parents[1] / "infra" / "system" / "alert-relay" / "relay.py"


@pytest.fixture
def relay(tmp_path, monkeypatch):
    secrets = tmp_path / "secrets"
    secrets.mkdir()
    text = tmp_path / "alert-text.json"
    text.write_text(json.dumps({"problems": {"AppCrashLooping": "An app keeps crashing"},
                                "severity": {"critical": "urgent"}}))
    monkeypatch.setenv("SECRET_DIR", str(secrets))
    monkeypatch.setenv("TEXT_FILE", str(text))
    spec = importlib.util.spec_from_file_location("alert_relay_under_test", RELAY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.secrets = secrets
    module.sent = []
    module.answers = {}

    class _Resp:
        def __init__(self, status):
            self.status = status

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def fake_urlopen(req, timeout=None):
        host = "telegram" if "telegram" in req.full_url else "resend"
        module.sent.append((host, req.full_url, dict(req.header_items()), json.loads(req.data)))
        answer = module.answers.get(host, 200)
        if isinstance(answer, Exception):
            raise answer
        if answer >= 400:
            raise urllib.error.HTTPError(req.full_url, answer, "no", {}, io.BytesIO())
        return _Resp(answer)

    monkeypatch.setattr(module.urllib.request, "urlopen", fake_urlopen)
    return module


def _set(relay, **fields):
    for name, value in fields.items():
        (relay.secrets / name).write_text(value)


FIRING = {"alerts": [{"status": "firing",
                      "labels": {"alertname": "AppCrashLooping", "namespace": "shop", "severity": "critical"},
                      "annotations": {"summary": "Restarted 5 times in 10 minutes"}}]}


def test_the_message_uses_plain_words(relay):
    text = relay.format_message(FIRING)
    assert text.splitlines()[0] == "ShipZen: 1 problem"
    assert "🔴 An app keeps crashing (shop) [urgent]" in text
    assert "Restarted 5 times" in text
    resolved = {"alerts": [dict(FIRING["alerts"][0], status="resolved")]}
    assert relay.format_message(resolved).splitlines()[:2] == ["ShipZen: fixed", "✅ An app keeps crashing (shop)"]


def test_a_long_burst_is_cut_with_a_count(relay):
    many = {"alerts": [dict(FIRING["alerts"][0]) for _ in range(relay.MAX_ALERTS + 3)]}
    text = relay.format_message(many)
    assert text.count("🔴") == relay.MAX_ALERTS and "…and 3 more" in text
    assert len(text) <= 1200


def test_nothing_configured_accepts_and_sends_nothing(relay):
    assert relay.send("ShipZen: 1 problem") is True
    assert relay.sent == []


def test_telegram_only(relay):
    _set(relay, bot_token="123:abc", chat_id="42")
    assert relay.send("ShipZen: 1 problem\nx") is True
    [(host, url, _, body)] = relay.sent
    assert host == "telegram" and "bot123:abc" in url and body["chat_id"] == "42"


def test_email_goes_to_each_address_with_the_first_line_as_subject(relay):
    _set(relay, resend_api_key="re_key", alert_email="a@example.com, b@example.com")
    assert relay.send("ShipZen: 1 problem\ndetail") is True
    [(host, _, headers, body)] = relay.sent
    assert host == "resend" and headers["Authorization"] == "Bearer re_key"
    assert body["to"] == ["a@example.com", "b@example.com"]
    assert body["subject"] == "ShipZen: 1 problem" and body["text"].endswith("detail")


def test_email_needs_both_the_key_and_an_address(relay):
    _set(relay, resend_api_key="re_key", alert_email="")
    assert relay.email_settings() is None
    _set(relay, resend_api_key="", alert_email="a@example.com")
    assert relay.email_settings() is None


@pytest.mark.parametrize("telegram, resend, ok", [
    (200, 200, True),
    (502, 200, True),    # email got it: no retry, so email isn't sent twice
    (200, 503, True),
    (502, 503, False),   # neither: Alertmanager retries
    (429, OSError("down"), False),
    (401, 503, True),    # a bad token won't fix itself; retrying can't help
])
def test_alertmanager_retries_only_when_no_channel_got_it(relay, telegram, resend, ok):
    _set(relay, bot_token="t", chat_id="c", resend_api_key="k", alert_email="a@example.com")
    relay.answers = {"telegram": telegram, "resend": resend}
    assert relay.send("ShipZen: 1 problem") is ok
    assert [s[0] for s in relay.sent] == ["telegram", "resend"]


def test_the_bot_token_is_never_logged(relay, caplog):
    _set(relay, bot_token="secret-token", chat_id="c")
    relay.answers = {"telegram": 401}
    relay.send("x")
    relay.answers = {"telegram": OSError("secret-token in a URL")}
    relay.send("x")
    assert "Telegram answered 401" in caplog.text
    assert "secret-token" not in caplog.text
