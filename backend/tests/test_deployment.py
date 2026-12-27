from fastapi.testclient import TestClient

from app import main


def test_root_route_reports_public_health_and_docs(monkeypatch, tmp_path):
    monkeypatch.setattr(main.store, "DB_PATH", tmp_path / "deployment.db")

    with TestClient(main.app) as client:
        response = client.get("/")

    assert response.status_code == 200
    assert response.json() == {
        "service": "Dellivery NDR Rescue API",
        "status": "ok",
        "health": "/health",
        "docs": "/docs",
    }


def test_cors_preflight_allows_local_frontend_authorization_header():
    with TestClient(main.app) as client:
        response = client.options(
            "/api/conversations",
            headers={
                "Origin": "http://localhost:3000",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "authorization",
            },
        )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:3000"
    assert "authorization" in response.headers["access-control-allow-headers"].lower()
