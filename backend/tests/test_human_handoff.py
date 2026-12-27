"""Regression tests for customer-requested human-agent escalation."""
import json
import pytest
from fastapi.testclient import TestClient

from app import main
from app.agents import agent
from app.db import store


def setup_db(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "handoff.db")
    monkeypatch.setattr(main, "APP_ENV", "test")
    monkeypatch.setattr(main, "API_ACCESS_TOKEN", "")
    store.init_db()


@pytest.mark.parametrize("text", [
    "I want to talk to a person.",
    "Can I speak to a human?",
    "Connect me to an agent.",
    "Let me talk to customer support.",
    "I don't want to talk to a bot.",
    "Transfer me to someone.",
    "Get me a real person.",
    "Human please.",
    "Mujhe kisi insaan se baat karni hai.",
    "Customer care se connect karo.",
    "मुझे किसी इंसान से बात करनी है",
    "நான் மனிதருடன் பேச வேண்டும்",
])
def test_human_handoff_intent_multilingual(text):
    assert agent.detect_intent(text) == "human_handoff"


def test_human_handoff_escalates_pauses_ai_and_skips_tms(monkeypatch, tmp_path):
    setup_db(monkeypatch, tmp_path)
    store.create_conversation("c-hh", "AWB-HH", "en", "unreachable", "default")
    store.add_message("c-hh", "agent", "Hello, would you like to reschedule?")
    store.update_conversation(
        "c-hh",
        state="awaiting_slot",
        outcome_json=json.dumps({"type": "reattempt_pending", "date": "2026-12-28", "slot": None}),
    )

    class FailIfTmsCalled:
        async def write(self, *args, **kwargs):
            raise AssertionError("No TMS writeback should happen on human handoff request")

    monkeypatch.setattr(main, "TMSClient", FailIfTmsCalled)
    client = TestClient(main.app)

    r1 = client.post("/api/conversations/c-hh/messages", json={"text": "Can I speak to a human please?"})
    assert r1.status_code == 200
    msg = r1.json()["messages"][0]["text"]
    assert "connect you with a human support agent" in msg.lower()
    assert "flagged for human assistance" in msg.lower()

    conv = store.get_conversation("c-hh")
    assert conv["state"] == "needs_human"
    assert conv["human_takeover"] == 1
    outcome = json.loads(conv["outcome_json"])
    assert outcome["escalation_reason"] == "CUSTOMER_REQUESTED_HUMAN"
    assert outcome["date"] == "2026-12-28"  # Existing shipment context preserved!

    timeline = store.get_timeline("AWB-HH")
    assert any(
        e["event_type"] == "human_handoff_requested"
        and e["details"].get("reason") == "CUSTOMER_REQUESTED_HUMAN"
        for e in timeline
    )

    # Automated AI simulation must stay paused after handoff
    sim_resp = client.post("/api/conversations/c-hh/simulate", json={"text": "hello again"})
    assert sim_resp.status_code == 409

    # Reminders must skip escalated conversation
    assert main.run_reminders()["reminders_sent"] == 0
