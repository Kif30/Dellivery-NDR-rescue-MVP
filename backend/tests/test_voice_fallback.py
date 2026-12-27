"""Focused tests for the no-response outbound voice fallback trigger."""
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app import main
from app.db import store


def setup_db(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "voice_fb.db")
    monkeypatch.setattr(main, "APP_ENV", "test")
    monkeypatch.setattr(main, "API_ACCESS_TOKEN", "")
    monkeypatch.setattr(main, "VOICE_PROVIDER", "mock")
    monkeypatch.setattr(main, "VOICE_NO_RESPONSE_TIMEOUT_MINUTES", 60)
    store.init_db()


def age_conversation(cid, minutes_ago=120):
    old_ts = (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).isoformat()
    with store.connect() as db:
        db.execute("UPDATE conversations SET created_at=?, updated_at=? WHERE id=?", (old_ts, old_ts, cid))
        db.execute("UPDATE messages SET created_at=? WHERE conversation_id=?", (old_ts, cid))


def test_fallback_eligibility_timeout_and_idempotency(monkeypatch, tmp_path):
    setup_db(monkeypatch, tmp_path)

    # 1. Eligible: old, unresolved, no customer reply
    store.create_conversation("c-ok", "AWB-OK", "en", "unreachable", "default")
    store.add_message("c-ok", "agent", "Hello")
    age_conversation("c-ok", 120)

    # 2. Too recent: must NOT call immediately
    store.create_conversation("c-new", "AWB-NEW", "en", "unreachable", "default")
    store.add_message("c-new", "agent", "Hello")

    # 3. Customer already replied
    store.create_conversation("c-rep", "AWB-REP", "en", "unreachable", "default")
    store.add_message("c-rep", "agent", "Hello")
    store.add_message("c-rep", "customer", "tomorrow")
    age_conversation("c-rep", 120)

    # 4. Opted out
    store.create_conversation("c-opt", "AWB-OPT", "en", "unreachable", "default")
    store.update_conversation("c-opt", opted_out=1)
    age_conversation("c-opt", 120)

    client = TestClient(main.app)
    r1 = client.post("/api/voice/fallback/run", json={})
    assert r1.status_code == 200
    data = r1.json()
    assert len(data["triggered"]) == 1
    assert data["triggered"][0]["conversation_id"] == "c-ok"
    assert data["triggered"][0]["status"] == "simulated_connected"
    assert data["triggered"][0]["live"] is False
    assert data["skipped"]["within_timeout"] == 1
    assert data["skipped"]["customer_replied"] == 1
    assert data["skipped"]["opted_out"] == 1

    # Second run must NOT duplicate the call
    r2 = client.post("/api/voice/fallback/run", json={})
    assert r2.status_code == 200
    assert r2.json()["triggered"] == []
    assert len(store.list_voice_sessions()) == 1


def test_fallback_live_guards_and_provider_failure(monkeypatch, tmp_path):
    setup_db(monkeypatch, tmp_path)
    monkeypatch.setattr(main, "VOICE_PROVIDER", "twilio")
    monkeypatch.setattr(main, "VOICE_REQUIRE_CONSENT", True)
    monkeypatch.setattr(main, "VOICE_DND_CHECK_ENABLED", True)
    monkeypatch.setattr(main, "is_within_calling_window", lambda: True)

    store.create_conversation("c-live-fb", "AWB-LFB", "en", "unreachable", "default")
    store.add_message("c-live-fb", "agent", "Hello")
    age_conversation("c-live-fb", 120)

    class FailingLive:
        is_live = True

        def initiate_outbound(self, session_id, language, to_number=None, callback_url=None):
            assert to_number == "+919999999999"
            raise RuntimeError("provider error")

    monkeypatch.setattr(main, "get_voice_provider", lambda name=None: FailingLive())
    client = TestClient(main.app)

    # Missing phone number -> skipped
    assert client.post("/api/voice/fallback/run", json={}).json()["skipped"]["missing_or_invalid_phone"] == 1
    # Missing consent -> skipped
    assert client.post("/api/voice/fallback/run", json={"phone_numbers": {"c-live-fb": "+919999999999"}}).json()["skipped"]["missing_consent"] == 1
    # Consent + DND clear -> calls provider, records failed safely
    store.set_voice_consent("c-live-fb", True, "web", dnd_status="clear")
    res = client.post("/api/voice/fallback/run", json={"phone_numbers": {"c-live-fb": "+919999999999"}}).json()
    assert res["triggered"][0]["status"] == "failed"
    assert res["failed_count"] == 1
    assert store.list_voice_sessions()[0]["status"] == "failed"


def test_manual_run_limits_to_one_and_targets_single_conversation(monkeypatch, tmp_path):
    setup_db(monkeypatch, tmp_path)
    for cid in ("c-1", "c-2", "c-3"):
        store.create_conversation(cid, f"AWB-{cid}", "en", "unreachable", "default")
        store.add_message(cid, "agent", "Hello")
        age_conversation(cid, 120)

    client = TestClient(main.app)

    # Default manual run (even if limit=5 is passed without bulk=True) creates AT MOST 1 session
    r1 = client.post("/api/voice/fallback/run", json={"limit": 5})
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["triggered_count"] == 1
    assert d1["eligible"] == 3
    assert d1["skipped"]["limit_reached"] == 2
    assert len(store.list_voice_sessions()) == 1

    # Explicit conversation_id can ONLY trigger that specific conversation
    r2 = client.post("/api/voice/fallback/run", json={"conversation_id": "c-2"})
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2["eligible"] in (0, 1)
    assert all(item["conversation_id"] == "c-2" for item in d2["triggered"])

    # Re-running the same conversation_id is idempotent (triggers 0)
    r3 = client.post("/api/voice/fallback/run", json={"conversation_id": "c-2"})
    assert r3.status_code == 200
    assert r3.json()["triggered_count"] == 0
