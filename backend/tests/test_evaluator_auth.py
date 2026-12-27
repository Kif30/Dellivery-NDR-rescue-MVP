"""Tests for public read-only dashboard GET access and protected admin/write endpoints."""
from fastapi.testclient import TestClient

from app import main
from app.db import store


def setup_env(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "public_ro.db")
    monkeypatch.setattr(main, "APP_ENV", "production")
    monkeypatch.setattr(main, "API_ACCESS_TOKEN", "admin-secret-token-xyz")
    monkeypatch.setattr(main, "TMS_API_KEY", "secret-tms-key-999")
    monkeypatch.setattr(main, "GROQ_API_KEY", "secret-groq-key-888")
    store.init_db()


def test_public_read_only_gets_allowed_without_secrets(monkeypatch, tmp_path):
    setup_env(monkeypatch, tmp_path)
    client = TestClient(main.app)

    for path in (
        "/api/metrics",
        "/api/overview",
        "/api/analytics",
        "/api/brands",
        "/api/evaluation",
        "/api/conversations",
        "/api/voice/sessions",
        "/api/ndr/sync/status",
        "/api/system/health",
        "/api/settings",
    ):
        resp = client.get(path)
        assert resp.status_code == 200, f"{path} returned {resp.status_code}"
        assert "admin-secret-token-xyz" not in resp.text
        assert "secret-tms-key-999" not in resp.text
        assert "secret-groq-key-888" not in resp.text

    # Evaluator session endpoint removed (not publicly accessible)
    assert client.post("/api/auth/evaluator-session").status_code in (401, 404)
    assert client.post("/api/auth/evaluator-session", headers={"Authorization": "Bearer admin-secret-token-xyz"}).status_code == 404


def test_sensitive_gets_and_all_writes_remain_protected(monkeypatch, tmp_path):
    setup_env(monkeypatch, tmp_path)
    main._public_write_buckets.clear()
    store.create_conversation("c-ro", "AWB-RO", "en", "unreachable", "default")
    client = TestClient(main.app)

    # Demo interactive actions allowed for evaluators without token
    assert client.post("/api/conversations/c-ro/simulate", json={"text": "prepaid"}).status_code == 200
    assert client.post("/api/conversations/c-ro/takeover", json={"enabled": True}).status_code == 200
    assert client.post("/api/conversations/c-ro/operator-reply", json={"text": "Hi from ops"}).status_code == 200
    assert client.post("/api/conversations/c-ro/takeover", json={"enabled": False}).status_code == 200

    # Sensitive GETs stay protected
    assert client.get("/api/audit-logs").status_code == 401
    assert client.get("/api/voice/consent/c-ro").status_code == 401

    # Administrative/config/infrastructure write endpoints stay protected
    assert client.post("/api/admin/retention/run").status_code == 401
    assert client.put("/api/brands/test_b", json={"id": "test_b", "name": "B"}).status_code == 401
    assert client.post("/api/reminders/run").status_code == 401
    assert client.post("/api/voice/fallback/run", json={}).status_code == 401
    assert client.post("/api/voice/sessions", json={"conversation_id": "c-ro"}).status_code == 401
    assert client.post("/api/system/health/tms").status_code == 401

    # Admin token still has full access
    h = {"Authorization": "Bearer admin-secret-token-xyz"}
    assert client.get("/api/audit-logs", headers=h).status_code == 200
    assert client.get("/api/voice/consent/c-ro", headers=h).status_code == 200
    assert client.put("/api/brands/test_b", json={"id": "test_b", "name": "B"}, headers=h).status_code == 200


def test_public_demo_write_rate_limit(monkeypatch, tmp_path):
    setup_env(monkeypatch, tmp_path)
    main._public_write_buckets.clear()
    monkeypatch.setattr(main, "PUBLIC_WRITE_RATE_LIMIT_PER_MINUTE", 2)
    store.create_conversation("c-rl", "AWB-RL", "en", "unreachable", "default")
    client = TestClient(main.app)
    assert client.post("/api/conversations/c-rl/takeover", json={"enabled": True}).status_code == 200
    assert client.post("/api/conversations/c-rl/takeover", json={"enabled": False}).status_code == 200
    assert client.post("/api/conversations/c-rl/takeover", json={"enabled": True}).status_code == 429
