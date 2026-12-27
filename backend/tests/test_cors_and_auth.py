"""Tests for CORS preflight (including Vercel preview origin) and Bearer auth enforcement."""
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.testclient import TestClient

from app import main
from app.db import store

VERCEL_PREVIEW = "https://dellivery-ndr-rescue-mvp-794f-3gd6boq89-kif30s-projects.vercel.app"


def build_cors_test_client(origins, origin_regex=None):
    """Build a lightweight clone of main.app middleware order with explicit test origins."""
    test_app = FastAPI()

    test_app.middleware("http")(main.protect_operations)
    test_app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_origin_regex=origin_regex,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "X-Operator-Id"],
    )

    @test_app.get("/api/metrics")
    def _metrics():
        return {"ok": True}

    @test_app.post("/api/ndr/sync")
    def _sync():
        return {"ok": True}

    return TestClient(test_app)


def test_auth_missing_invalid_and_valid_token(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "auth.db")
    monkeypatch.setattr(main, "APP_ENV", "production")
    monkeypatch.setattr(main, "API_ACCESS_TOKEN", "expected-secret-token")
    store.init_db()

    client = TestClient(main.app)
    # Public read-only dashboard GET is open for evaluation
    assert client.get("/api/metrics").status_code == 200
    # Protected audit & write endpoints enforce admin Bearer token
    assert client.get("/api/audit-logs").status_code == 401
    assert client.get("/api/audit-logs", headers={"Authorization": "Bearer wrong-token"}).status_code == 401
    ok = client.get("/api/audit-logs", headers={"Authorization": "Bearer expected-secret-token"})
    assert ok.status_code == 200


def test_cors_preflight_allows_vercel_origin_and_authorization(monkeypatch):
    monkeypatch.setattr(main, "API_ACCESS_TOKEN", "expected-secret-token")
    client = build_cors_test_client([VERCEL_PREVIEW])

    # GET /api/metrics preflight
    opt_metrics = client.options(
        "/api/metrics",
        headers={
            "Origin": VERCEL_PREVIEW,
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization",
        },
    )
    assert opt_metrics.status_code in (200, 204)
    assert opt_metrics.headers.get("access-control-allow-origin") == VERCEL_PREVIEW
    assert "authorization" in opt_metrics.headers.get("access-control-allow-headers", "").lower()

    # POST /api/ndr/sync preflight
    opt_sync = client.options(
        "/api/ndr/sync",
        headers={
            "Origin": VERCEL_PREVIEW,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization, content-type",
        },
    )
    assert opt_sync.status_code in (200, 204)
    assert opt_sync.headers.get("access-control-allow-origin") == VERCEL_PREVIEW
    assert "authorization" in opt_sync.headers.get("access-control-allow-headers", "").lower()

    # Disallowed origin must still be rejected with 400
    bad = client.options(
        "/api/ndr/sync",
        headers={
            "Origin": "https://evil.example.com",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization",
        },
    )
    assert bad.status_code == 400
