from app import main
from app.db import store


def setup_analytics(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "analytics.db")
    store.init_db()


def test_analytics_counts_only_successful_rescues_and_handles_zero_cost(monkeypatch, tmp_path):
    setup_analytics(monkeypatch, tmp_path)
    store.create_conversation("rescued", "AWB1", "en", "unreachable", "default")
    store.update_conversation("rescued", state="resolved", outcome_json='{"type":"reattempt"}')
    store.create_conversation("returned", "AWB2", "en", "refused", "default")
    store.update_conversation("returned", state="refused", outcome_json='{"type":"rto"}')
    store.create_conversation("pending", "AWB3", "en", "address_issue", "default")
    store.add_timeline("AWB3", "writeback_failed", {"action":"address"})
    result = main.build_analytics()
    assert result["total_ndr_shipments"] == 3
    assert result["rescued_shipments"] == 1
    assert result["rto_shipments"] == 1
    assert result["pending_shipments"] == 1
    assert result["failed_writebacks"] == 1
    assert result["financial"]["estimated_cost_per_rescued"] is None
    assert result["financial"]["estimated_roi_percent"] is None


def test_analytics_empty_denominators_are_safe(monkeypatch, tmp_path):
    setup_analytics(monkeypatch, tmp_path)
    result = main.build_analytics()
    assert result["rescue_rate"] == 0
    assert result["resolution_rate"] == 0
    assert result["average_resolution_seconds"] is None
    assert result["median_resolution_seconds"] is None
