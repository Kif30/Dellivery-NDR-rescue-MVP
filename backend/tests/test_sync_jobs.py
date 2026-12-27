"""Tests for background NDR sync jobs, incremental persistence, retries, recovery, and dedupe."""
import asyncio

from fastapi.testclient import TestClient

from app import main
from app.db import store


def setup_db(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "sync_jobs.db")
    monkeypatch.setattr(main, "APP_ENV", "test")
    monkeypatch.setattr(main, "API_ACCESS_TOKEN", "")
    store.init_db()


def test_sync_job_returns_202_and_persists_incrementally_across_pages(monkeypatch, tmp_path):
    setup_db(monkeypatch, tmp_path)

    class PagedTMS:
        async def fetch_ndr_page(self, page=1, per_page=50):
            if page == 1:
                return [{"awb": "AWB-P1", "ndr_id": "NDR-P1", "reason_code": "CUSTOMER_NOT_REACHABLE"}], 2
            if page == 2:
                return [{"awb": "AWB-P2", "ndr_id": "NDR-P2", "reason_code": "ADDRESS_ISSUE"}], None
            return [], None

    monkeypatch.setattr(main, "TMSClient", PagedTMS)
    client = TestClient(main.app)

    resp = client.post("/api/ndr/sync")
    assert resp.status_code == 202
    job_id = resp.json()["job_id"]
    assert resp.json()["already_running"] is False

    status = client.get(f"/api/ndr/sync/status/{job_id}").json()
    assert status["status"] == "completed"
    assert status["pages_fetched"] == 2
    assert status["records_processed"] == 2
    assert status["records_saved"] == 2
    assert status["errors"] == []

    # Second run is idempotent — no duplicates
    resp2 = client.post("/api/ndr/sync")
    assert resp2.status_code == 202
    status2 = client.get(f"/api/ndr/sync/status/{resp2.json()['job_id']}").json()
    assert status2["status"] == "completed"
    assert status2["records_saved"] == 0
    assert len(store.list_conversations()) == 2


def test_sync_job_saves_partial_progress_on_page_failure(monkeypatch, tmp_path):
    setup_db(monkeypatch, tmp_path)

    class PartialFailTMS:
        async def fetch_ndr_page(self, page=1, per_page=50):
            if page == 1:
                return [{"awb": "AWB-PARTIAL", "ndr_id": "NDR-PARTIAL", "reason_code": "COD_NOT_READY"}], 2
            raise RuntimeError("Simulated TMS 500 exhausted retries")

    monkeypatch.setattr(main, "TMSClient", PartialFailTMS)
    client = TestClient(main.app)

    job_id = client.post("/api/ndr/sync").json()["job_id"]
    status = client.get(f"/api/ndr/sync/status/{job_id}").json()
    assert status["status"] == "completed_with_errors"
    assert status["pages_fetched"] == 1
    assert status["records_saved"] == 1
    assert len(status["errors"]) == 1
    assert status["errors"][0]["page"] == 2
    # Page 1 record WAS persisted despite page 2 failure!
    assert store.get_conversation_by_ndr_id("NDR-PARTIAL") is not None


def test_sync_job_prevents_concurrent_duplicates_and_recovers_on_restart(monkeypatch, tmp_path):
    setup_db(monkeypatch, tmp_path)
    store.create_sync_job("existing-job-1")
    client = TestClient(main.app)

    resp = client.post("/api/ndr/sync")
    assert resp.status_code == 202
    assert resp.json()["job_id"] == "existing-job-1"
    assert resp.json()["already_running"] is True

    # Simulate service restart recovering stale running job
    recovered = store.recover_stale_sync_jobs()
    assert recovered == 1
    job = store.get_sync_job("existing-job-1")
    assert job["status"] == "failed"
    assert job["finished_at"] is not None
    assert store.get_active_sync_job() is None

    # Starting a new sync job after recovery must succeed cleanly
    class RecoveryTMS:
        async def fetch_ndr_page(self, page=1, per_page=50):
            return [{"awb": "AWB-AFTER-RESTART", "ndr_id": "NDR-AFTER-RESTART", "reason_code": "CUSTOMER_NOT_REACHABLE"}], None

    monkeypatch.setattr(main, "TMSClient", RecoveryTMS)
    resp2 = client.post("/api/ndr/sync")
    assert resp2.status_code == 202
    assert resp2.json()["already_running"] is False
    assert resp2.json()["job_id"] != "existing-job-1"
    status2 = client.get(f"/api/ndr/sync/status/{resp2.json()['job_id']}").json()
    assert status2["status"] == "completed"
    assert status2["records_saved"] == 1
    assert store.get_conversation_by_ndr_id("NDR-AFTER-RESTART") is not None


def test_sync_endpoints_require_auth_when_token_configured(monkeypatch, tmp_path):
    setup_db(monkeypatch, tmp_path)
    monkeypatch.setattr(main, "API_ACCESS_TOKEN", "sync-secret")
    client = TestClient(main.app)
    assert client.post("/api/admin/retention/run").status_code == 401
    assert client.get("/api/ndr/sync/status").status_code == 200
