"""Tests for TMS/messaging/voice webhooks, compliance checks, production auth guard, and retention."""
import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from app import main
from app.db import store
from app.integrations.voice import is_within_calling_window


def sign(body: bytes, secret: str) -> str:
    return "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def setup_db(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "full.db")
    monkeypatch.setattr(main, "APP_ENV", "test")
    monkeypatch.setattr(main, "API_ACCESS_TOKEN", "")
    from app.integrations import voice as voice_mod
    monkeypatch.setattr(main, "VOICE_PROVIDER", "mock")
    monkeypatch.setattr(voice_mod, "VOICE_PROVIDER", "mock")
    monkeypatch.setattr(voice_mod, "VOICE_WEBHOOK_SECRET", "")
    monkeypatch.setattr(main, "is_within_calling_window", lambda: True)
    store.init_db()


def test_tms_webhook_signature_idempotency_and_ingestion(monkeypatch, tmp_path):
    setup_db(monkeypatch, tmp_path)
    monkeypatch.setattr(main, "TMS_WEBHOOK_SECRET", "wh-secret")
    client = TestClient(main.app)

    payload = {
        "event_id": "evt-100",
        "event_type": "ndr.created",
        "data": {
            "awb": "AWB-WH-1",
            "ndr_id": "NDR-WH-1",
            "reason_code": "CUSTOMER_NOT_REACHABLE",
            "customer": {"name": "Meera", "preferred_language": "en"},
        },
    }
    raw = json.dumps(payload).encode("utf-8")

    # Missing or invalid signature rejected
    assert client.post("/api/webhooks/tms", content=raw).status_code == 401
    assert client.post("/api/webhooks/tms", content=raw, headers={"X-TMS-Signature": "bad"}).status_code == 401

    # Malformed JSON rejected
    bad_raw = b"{not-json"
    assert client.post("/api/webhooks/tms", content=bad_raw, headers={"X-TMS-Signature": sign(bad_raw, "wh-secret")}).status_code == 400

    # Valid signed webhook creates conversation
    r1 = client.post("/api/webhooks/tms", content=raw, headers={"X-TMS-Signature": sign(raw, "wh-secret")})
    assert r1.status_code == 200 and r1.json()["created"] is True

    # Duplicate event is idempotently ignored
    r2 = client.post("/api/webhooks/tms", content=raw, headers={"X-TMS-Signature": sign(raw, "wh-secret")})
    assert r2.status_code == 200 and r2.json()["duplicate"] is True
    assert len(store.list_conversations()) == 1


def test_messaging_webhook_inbound_opt_out_and_dedupe(monkeypatch, tmp_path):
    setup_db(monkeypatch, tmp_path)
    monkeypatch.setattr(main, "WHATSAPP_WEBHOOK_VERIFY_TOKEN", "verify-tok")
    store.create_conversation("c-msg", "AWB-MSG", "en", "unreachable", "default")
    client = TestClient(main.app)

    # Meta GET verification challenge
    v_ok = client.get("/api/webhooks/messaging?hub.mode=subscribe&hub.verify_token=verify-tok&hub.challenge=12345")
    assert v_ok.status_code == 200 and v_ok.json() == 12345
    assert client.get("/api/webhooks/messaging?hub.mode=subscribe&hub.verify_token=wrong&hub.challenge=1").status_code == 403

    # Inbound message processed via mock provider
    body = json.dumps({"message_id": "m-1", "conversation_id": "c-msg", "from": "919999999999", "text": "prepaid"}).encode("utf-8")
    r1 = client.post("/api/webhooks/messaging", content=body)
    assert r1.status_code == 200 and r1.json()["delivered"] == 1
    assert store.get_conversation("c-msg")["state"] == "awaiting_prepaid_confirmation"

    # Duplicate message ignored
    r2 = client.post("/api/webhooks/messaging", content=body)
    assert r2.status_code == 200 and r2.json()["duplicate"] is True

    # Opted-out conversation skips reply delivery
    store.update_conversation("c-msg", opted_out=1, state="opted_out")
    body2 = json.dumps({"message_id": "m-2", "conversation_id": "c-msg", "from": "919999999999", "text": "hello"}).encode("utf-8")
    r3 = client.post("/api/webhooks/messaging", content=body2)
    assert r3.status_code == 200 and r3.json()["skipped"] == "opted_out"


def test_voice_status_webhook_and_calling_window(monkeypatch, tmp_path):
    setup_db(monkeypatch, tmp_path)
    store.create_conversation("c-v", "AWB-V", "en", "unreachable", "default")
    client = TestClient(main.app)

    started = client.post("/api/voice/sessions", json={"conversation_id": "c-v"}).json()
    sid = started["session_id"]

    # High-confidence transcript updates transcript & advances conversation
    t_resp = client.post(f"/api/voice/sessions/{sid}/transcript", json={"text": "prepaid", "confidence": 0.95})
    assert t_resp.status_code == 200
    assert store.get_conversation("c-v")["state"] == "awaiting_prepaid_confirmation"

    # Status callback marks call busy
    cb = client.post("/api/webhooks/voice/status", json={"session_id": sid, "status": "busy", "duration_seconds": 12})
    assert cb.status_code == 200
    assert store.list_voice_sessions()[0]["status"] == "busy"
    assert store.list_voice_sessions()[0]["duration_seconds"] == 12

    # Asia/Kolkata calling window checks
    ist = ZoneInfo("Asia/Kolkata")
    assert is_within_calling_window(datetime(2026, 12, 27, 10, 0, tzinfo=ist)) is True
    assert is_within_calling_window(datetime(2026, 12, 27, 23, 0, tzinfo=ist)) is False


def test_production_auth_guard_and_retention_purge(monkeypatch, tmp_path):
    setup_db(monkeypatch, tmp_path)
    monkeypatch.setattr(main, "APP_ENV", "production")
    monkeypatch.setattr(main, "API_ACCESS_TOKEN", "")
    client = TestClient(main.app)
    assert client.get("/api/audit-logs").status_code == 503
    assert client.post("/api/admin/retention/run").status_code == 503

    # With token configured, retention deletes only old closed conversations
    monkeypatch.setattr(main, "API_ACCESS_TOKEN", "prod-token")
    monkeypatch.setattr(main, "DATA_RETENTION_DAYS", 30)
    old_ts = (datetime.now(timezone.utc) - timedelta(days=45)).isoformat()
    store.create_conversation("c-old-closed", "AWB-OLD-C", "en", "unreachable", "default")
    store.update_conversation("c-old-closed", state="resolved")
    store.create_conversation("c-old-open", "AWB-OLD-O", "en", "unreachable", "default")
    with store.connect() as db:
        db.execute("UPDATE conversations SET updated_at=? WHERE id IN ('c-old-closed','c-old-open')", (old_ts,))

    resp = client.post(
        "/api/admin/retention/run",
        headers={"Authorization": "Bearer prod-token", "X-Operator-Id": "admin-1"},
    )
    assert resp.status_code == 200
    assert resp.json()["deleted_conversations"] == 1
    assert store.get_conversation("c-old-closed") is None
    assert store.get_conversation("c-old-open") is not None
    logs = client.get("/api/audit-logs", headers={"Authorization": "Bearer prod-token"}).json()
    assert logs[0]["actor"] == "unverified:admin-1"
    assert logs[0]["action"] == "retention_run"
