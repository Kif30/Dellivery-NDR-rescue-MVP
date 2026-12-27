"""Regression tests for all verified audit defects (mocked HTTP, no live external calls)."""
import base64
import hashlib
import hmac
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app import main
from app.db import store
from app.integrations import messaging, voice


def setup_db(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "audit_fixes.db")
    monkeypatch.setattr(main, "APP_ENV", "test")
    monkeypatch.setattr(main, "API_ACCESS_TOKEN", "")
    monkeypatch.setattr(main, "VOICE_PROVIDER", "mock")
    monkeypatch.setattr(voice, "VOICE_PROVIDER", "mock")
    monkeypatch.setattr(voice, "VOICE_WEBHOOK_SECRET", "")
    monkeypatch.setattr(main, "is_within_calling_window", lambda: True)
    store.init_db()


def test_twilio_and_exotel_outbound_mocked_http(monkeypatch):
    captured = {}

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, data=None, auth=None, **kwargs):
            captured["url"] = url
            captured["data"] = data
            captured["auth"] = auth
            req = httpx.Request("POST", url)
            if "twilio" in url:
                return httpx.Response(201, json={"sid": "CA12345"}, request=req)
            return httpx.Response(200, json={"Call": {"Sid": "EXO999"}}, request=req)

    monkeypatch.setattr(httpx, "Client", FakeClient)
    monkeypatch.setattr(voice, "TWILIO_ACCOUNT_SID", "AC_TEST")
    monkeypatch.setattr(voice, "TWILIO_AUTH_TOKEN", "TOK_TEST")
    monkeypatch.setattr(voice, "TWILIO_FROM_NUMBER", "+15550001")
    tw = voice.TwilioVoiceProvider()
    res_tw = tw.initiate_outbound("sess-1", "en", to_number="+919999999999", callback_url="https://example.com/cb")
    assert res_tw["provider_call_id"] == "CA12345"
    assert res_tw["status"] == "initiated"
    assert captured["data"]["To"] == "+919999999999"
    assert captured["data"]["StatusCallback"] == "https://example.com/cb"

    monkeypatch.setattr(voice, "EXOTEL_API_KEY", "ekey")
    monkeypatch.setattr(voice, "EXOTEL_API_TOKEN", "etok")
    monkeypatch.setattr(voice, "EXOTEL_SID", "esid")
    monkeypatch.setattr(voice, "EXOTEL_CALLER_ID", "080123456")
    ex = voice.ExotelVoiceProvider()
    res_ex = ex.initiate_outbound("sess-2", "hi", to_number="+919888888888", callback_url="https://example.com/ex")
    assert res_ex["provider_call_id"] == "EXO999"
    assert captured["data"]["From"] == "+919888888888"
    assert captured["data"]["CustomField"] == "sess-2"


def test_voice_consent_dnd_and_failure_do_not_fake_success(monkeypatch, tmp_path):
    setup_db(monkeypatch, tmp_path)
    store.create_conversation("c-live", "AWB-LIVE", "en", "unreachable", "default")
    monkeypatch.setattr(main, "VOICE_PROVIDER", "twilio")
    monkeypatch.setattr(main, "VOICE_REQUIRE_CONSENT", True)
    monkeypatch.setattr(main, "VOICE_DND_CHECK_ENABLED", True)
    monkeypatch.setattr(main, "is_within_calling_window", lambda: True)
    client = TestClient(main.app)

    # Blocked without consent
    assert client.post("/api/voice/sessions", json={"conversation_id": "c-live", "to_number": "+919999999999"}).status_code == 409

    # Consent given, but DND unknown -> still safely blocked
    client.post("/api/voice/consent", json={"conversation_id": "c-live", "consented": True, "source": "web", "dnd_status": "unknown"})
    assert client.post("/api/voice/sessions", json={"conversation_id": "c-live", "to_number": "+919999999999"}).status_code == 409

    # Consent + DND clear, provider throws -> records failed (never simulated success)
    client.post("/api/voice/consent", json={"conversation_id": "c-live", "consented": True, "source": "web", "dnd_status": "clear"})
    passed_args = {}

    class FailingTwilio:
        is_live = True

        def initiate_outbound(self, session_id, language, to_number=None, callback_url=None):
            passed_args["to_number"] = to_number
            passed_args["callback_url"] = callback_url
            raise RuntimeError("upstream 500")

        def synthesize(self, text, language):
            return {"audio_available": False}

    monkeypatch.setattr(main, "get_voice_provider", lambda name=None: FailingTwilio())
    resp = client.post("/api/voice/sessions", json={
        "conversation_id": "c-live",
        "to_number": "+919999999999",
        "callback_url": "https://example.com/status",
    })
    assert resp.status_code == 200
    assert resp.json()["status"] == "failed"
    assert passed_args == {"to_number": "+919999999999", "callback_url": "https://example.com/status"}


def test_whatsapp_outbound_errors_and_nested_inbound_webhook(monkeypatch, tmp_path):
    setup_db(monkeypatch, tmp_path)

    class ErrorClient:
        status = 200

        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, **kwargs):
            req = httpx.Request("POST", url)
            if self.status == 200:
                return httpx.Response(200, json={"messages": [{"id": "wamid.123"}]}, request=req)
            return httpx.Response(self.status, json={"error": "failed"}, request=req)

    monkeypatch.setattr(httpx, "Client", ErrorClient)
    wa = messaging.WhatsAppCloudProvider(access_token="tok", phone_number_id="123")
    assert wa.send_message("919999999999", "Hello")["provider_message_id"] == "wamid.123"

    for code in (401, 429, 500):
        ErrorClient.status = code
        with pytest.raises(httpx.HTTPStatusError):
            wa.send_message("919999999999", "Hello")

    # Meta nested inbound payload entry[].changes[].value.messages[]
    nested = {
        "entry": [{
            "changes": [{
                "value": {
                    "messages": [{
                        "id": "wamid.in.1",
                        "from": "919999999999",
                        "text": {"body": "tomorrow morning"},
                    }]
                }
            }]
        }]
    }
    client = TestClient(main.app)
    r1 = client.post("/api/webhooks/messaging", json=nested)
    assert r1.status_code == 200
    assert r1.json()["message_id"] == "wamid.in.1"
    r2 = client.post("/api/webhooks/messaging", json=nested)
    assert r2.status_code == 200 and r2.json()["duplicate"] is True


def test_tms_webhook_fails_closed_in_production(monkeypatch, tmp_path):
    setup_db(monkeypatch, tmp_path)
    monkeypatch.setattr(main, "APP_ENV", "production")
    monkeypatch.setattr(main, "TMS_WEBHOOK_SECRET", "")
    client = TestClient(main.app)
    resp = client.post("/api/webhooks/tms", json={"awb": "AWB-PROD-1"})
    assert resp.status_code == 401


def test_official_twilio_signature_and_voice_status_dedupe(monkeypatch, tmp_path):
    setup_db(monkeypatch, tmp_path)
    url = "https://example.com/api/webhooks/voice/status"
    params = {"CallStatus": "completed", "CallDuration": "45"}
    token = "twilio-auth-secret"
    raw_str = url + "CallDuration45CallStatuscompleted"
    sig = base64.b64encode(hmac.new(token.encode("utf-8"), raw_str.encode("utf-8"), hashlib.sha1).digest()).decode("ascii")
    assert voice.TwilioVoiceProvider.verify_twilio_signature(url, params, sig, auth_token=token) is True
    assert voice.TwilioVoiceProvider.verify_twilio_signature(url, params, "bad-sig", auth_token=token) is False

    # Repeated voice status callbacks must not append duplicate timeline events
    store.create_conversation("c-vd", "AWB-VD", "en", "unreachable", "default")
    client = TestClient(main.app)
    sid = client.post("/api/voice/sessions", json={"conversation_id": "c-vd"}).json()["session_id"]
    cb_payload = {"event_id": "cb-1", "session_id": sid, "status": "completed", "duration_seconds": 30}
    r1 = client.post("/api/webhooks/voice/status", json=cb_payload)
    r2 = client.post("/api/webhooks/voice/status", json=cb_payload)
    assert r1.status_code == 200 and r1.json()["duplicate"] is False
    assert r2.status_code == 200 and r2.json()["duplicate"] is True
    events = [e for e in store.get_timeline("AWB-VD") if e["event_type"] == "voice_call_completed"]
    assert len(events) == 1


def test_audit_logs_cover_all_operator_actions(monkeypatch, tmp_path):
    setup_db(monkeypatch, tmp_path)
    store.create_conversation("c-aud", "AWB-AUD", "en", "unreachable", "default")
    client = TestClient(main.app)
    headers = {"X-Operator-Id": "ops-alice"}

    client.post("/api/conversations/c-aud/takeover", json={"enabled": True}, headers=headers)
    client.post("/api/conversations/c-aud/operator-reply", json={"text": "Checking now"}, headers=headers)
    client.put("/api/brands/brand_z", json={"id": "brand_z", "name": "Brand Z", "supported_languages": ["en"], "default_language": "en"}, headers=headers)
    client.post("/api/voice/consent", json={"conversation_id": "c-aud", "consented": True, "source": "ivr", "dnd_status": "clear"}, headers=headers)
    client.post("/api/admin/retention/run", headers=headers)

    logs = client.get("/api/audit-logs").json()
    actions = {row["action"] for row in logs}
    assert {"takeover_changed", "operator_reply_sent", "brand_updated", "voice_consent_updated", "retention_run"} <= actions
    assert all(row["actor"] == "unverified:ops-alice" for row in logs)
    assert "Checking now" not in json.dumps(logs)
