"""Tests for GET /api/overview real backend aggregation and IST date filtering."""
from datetime import datetime, timezone

from fastapi.testclient import TestClient

from app import main
from app.db import store


def setup_db(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "overview.db")
    monkeypatch.setattr(main, "API_ACCESS_TOKEN", "")
    store.init_db()


def test_overview_empty_database(monkeypatch, tmp_path):
    setup_db(monkeypatch, tmp_path)
    client = TestClient(main.app)
    resp = client.get("/api/overview")
    assert resp.status_code == 200
    data = resp.json()
    assert data["kpis"] == {
        "open_ndr_shipments": 0,
        "contacted_customers": 0,
        "verified_rescued_shipments": 0,
        "pending_customer_responses": 0,
        "human_intervention_required": 0,
        "rto_cases": 0,
    }
    assert data["performance"]["contact_rate_percent"] is None
    assert data["performance"]["resolution_rate_percent"] is None
    assert data["performance"]["verified_rescue_rate_percent"] is None
    assert data["performance"]["average_resolution_seconds"] is None
    assert data["financial"]["cost_per_verified_rescued"] is None
    assert data["priority_queue"] == []
    assert data["recent_activity"] == []


def test_overview_counts_only_verified_rescues(monkeypatch, tmp_path):
    setup_db(monkeypatch, tmp_path)

    # 1. Verified rescue: resolved + outcome + matching timeline event
    store.create_conversation("c-verified", "AWB-VER", "en", "unreachable", "default")
    store.add_message("c-verified", "agent", "Hello")
    store.update_conversation("c-verified", state="resolved", outcome_json='{"type":"reattempt"}')
    store.add_timeline("AWB-VER", "reattempt_scheduled", {"conversation_id": "c-verified"})

    # 2. Unverified resolved: NO timeline event -> MUST NOT count as rescued
    store.create_conversation("c-unver", "AWB-UNV", "en", "unreachable", "default")
    store.add_message("c-unver", "agent", "Hello")
    store.update_conversation("c-unver", state="resolved", outcome_json='{"type":"reattempt"}')

    # 3. RTO case
    store.create_conversation("c-rto", "AWB-RTO", "en", "refused", "default")
    store.add_message("c-rto", "agent", "Hello")
    store.update_conversation("c-rto", state="refused", outcome_json='{"type":"rto"}')
    store.add_timeline("AWB-RTO", "rto_confirmed", {"conversation_id": "c-rto"})

    # 4. Human takeover case
    store.create_conversation("c-human", "AWB-HUM", "en", "address_issue", "default")
    store.update_conversation("c-human", state="needs_human", human_takeover=1)

    # 5. Failed writeback on open shipment (not contacted yet)
    store.create_conversation("c-fail", "AWB-FAIL", "en", "address_issue", "default")
    store.add_timeline("AWB-FAIL", "writeback_failed", {"action": "address"})

    data = TestClient(main.app).get("/api/overview").json()
    assert data["kpis"]["open_ndr_shipments"] == 2
    assert data["kpis"]["contacted_customers"] == 3
    assert data["kpis"]["verified_rescued_shipments"] == 1
    assert data["kpis"]["human_intervention_required"] == 1
    assert data["kpis"]["pending_customer_responses"] == 1
    assert data["kpis"]["rto_cases"] == 1
    assert data["performance"]["failed_writebacks"] == 1
    # Priority order: human takeover first, then failed writeback
    assert [p["awb"] for p in data["priority_queue"]] == ["AWB-HUM", "AWB-FAIL"]


def test_overview_ist_date_filtering(monkeypatch, tmp_path):
    setup_db(monkeypatch, tmp_path)

    # 2026-12-26 18:35 UTC == 2026-12-27 00:05 IST (belongs to 2026-12-27 IST!)
    store.create_conversation(
        "c-ist-new", "AWB-IST-27", "en", "unreachable", "default",
        ndr_created_at="2026-12-26T18:35:00+00:00",
    )
    # 2026-12-26 18:25 UTC == 2026-12-26 23:55 IST (belongs to 2026-12-26 IST!)
    store.create_conversation(
        "c-ist-old", "AWB-IST-26", "en", "unreachable", "default",
        ndr_created_at="2026-12-26T18:25:00+00:00",
    )

    client = TestClient(main.app)
    r27 = client.get("/api/overview?preset=custom&start_date=2026-12-27&end_date=2026-12-27").json()
    assert r27["performance"]["total_shipments"] == 1
    assert r27["priority_queue"][0]["awb"] == "AWB-IST-27"

    r26 = client.get("/api/overview?preset=custom&start_date=2026-12-26&end_date=2026-12-26").json()
    assert r26["performance"]["total_shipments"] == 1
    assert r26["priority_queue"][0]["awb"] == "AWB-IST-26"
