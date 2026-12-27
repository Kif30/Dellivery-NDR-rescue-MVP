"""Tests for restricted server-mediated evaluator access, expiry, rate limits, and leakage prevention."""
import base64
import hashlib
import hmac
import json
import time

from fastapi.testclient import TestClient

from app import main
from app.db import store


def setup_env(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "eval_auth.db")
    monkeypatch.setattr(main, "APP_ENV", "production")
    monkeypatch.setattr(main, "API_ACCESS_TOKEN", "super-admin-token-xyz")
    monkeypatch.setattr(main, "EVALUATOR_ACCESS_TOKEN", "server-only-eval-key-abc")
    monkeypatch.setattr(main, "EVALUATOR_SESSION_SECRET", "eval-signing-secret-123")
    monkeypatch.setattr(main, "EVALUATOR_SESSION_TTL_SECONDS", 3600)
    monkeypatch.setattr(main, "EVALUATOR_RATE_LIMIT_PER_MINUTE", 50)
    main._eval_rate_buckets.clear()
    store.init_db()


def test_evaluator_session_exchange_and_read_only_isolation(monkeypatch, tmp_path):
    setup_env(monkeypatch, tmp_path)
    client = TestClient(main.app)

    # Wrong/missing evaluator key rejected
    assert client.post("/api/auth/evaluator-session").status_code == 401
    assert client.post("/api/auth/evaluator-session", headers={"X-Evaluator-Key": "wrong"}).status_code == 401

    # Valid exchange returns signed short-lived token, never leaking admin or evaluator master key
    ex = client.post("/api/auth/evaluator-session", headers={"X-Evaluator-Key": "server-only-eval-key-abc"})
    assert ex.status_code == 200
    data = ex.json()
    assert data["role"] == "evaluator"
    assert data["read_only"] is True
    assert data["token"].startswith("eval.")
    assert "super-admin-token-xyz" not in ex.text
    assert "server-only-eval-key-abc" not in ex.text

    eval_headers = {"Authorization": f"Bearer {data['token']}"}

    # Read-only operational endpoints allowed
    for path in ("/api/metrics", "/api/conversations", "/api/overview", "/api/brands", "/api/analytics", "/api/system/health", "/api/settings"):
        resp = client.get(path, headers=eval_headers)
        assert resp.status_code == 200, f"{path} returned {resp.status_code}"
        assert "super-admin-token-xyz" not in resp.text
        assert "server-only-eval-key-abc" not in resp.text

    # Audit logs and write endpoints blocked for evaluators (403)
    assert client.get("/api/audit-logs", headers=eval_headers).status_code == 403
    assert client.post("/api/ndr/sync", headers=eval_headers).status_code == 403
    assert client.post("/api/admin/retention/run", headers=eval_headers).status_code == 403
    assert client.put("/api/brands/test_b", json={"id": "test_b", "name": "B"}, headers=eval_headers).status_code == 403

    # Admin token retains full read/write access
    admin_headers = {"Authorization": "Bearer super-admin-token-xyz"}
    assert client.get("/api/audit-logs", headers=admin_headers).status_code == 200
    assert client.put("/api/brands/test_b", json={"id": "test_b", "name": "B"}, headers=admin_headers).status_code == 200


def test_evaluator_session_expiry_and_tampering(monkeypatch, tmp_path):
    setup_env(monkeypatch, tmp_path)
    client = TestClient(main.app)

    # Craft an already-expired signed evaluator token
    payload_b = json.dumps({"role": "evaluator", "exp": int(time.time()) - 10, "jti": "expired-1"}, separators=(",", ":")).encode("utf-8")
    payload_s = base64.urlsafe_b64encode(payload_b).decode("ascii").rstrip("=")
    sig = hmac.new(b"eval-signing-secret-123", payload_s.encode("ascii"), hashlib.sha256).hexdigest()
    expired_tok = f"eval.{payload_s}.{sig}"
    assert client.get("/api/metrics", headers={"Authorization": f"Bearer {expired_tok}"}).status_code == 401

    # Tampered signature rejected
    assert client.get("/api/metrics", headers={"Authorization": f"Bearer eval.{payload_s}.deadbeef"}).status_code == 401


def test_evaluator_rate_limit(monkeypatch, tmp_path):
    setup_env(monkeypatch, tmp_path)
    monkeypatch.setattr(main, "EVALUATOR_RATE_LIMIT_PER_MINUTE", 2)
    client = TestClient(main.app)
    tok = client.post("/api/auth/evaluator-session", headers={"X-Evaluator-Key": "server-only-eval-key-abc"}).json()["token"]
    h = {"Authorization": f"Bearer {tok}"}
    assert client.get("/api/metrics", headers=h).status_code == 200
    assert client.get("/api/metrics", headers=h).status_code == 200
    assert client.get("/api/metrics", headers=h).status_code == 429
