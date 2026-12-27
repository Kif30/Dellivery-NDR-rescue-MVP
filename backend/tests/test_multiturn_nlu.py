"""Multi-turn NLU tests for context retention, corrections, negation, and LLM validation."""
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app.agents import agent
from app.db import store
from app.integrations.llm import validate_llm_result

IST = ZoneInfo("Asia/Kolkata")


def setup_db(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "multiturn.db")
    store.init_db()
    monkeypatch.setattr(agent, "_now_ist", lambda: datetime(2026, 12, 23, 10, 0, tzinfo=IST))


def test_validate_llm_result_rejects_malformed_outputs():
    with pytest.raises(ValueError):
        validate_llm_result("not a dict")
    with pytest.raises(ValueError):
        validate_llm_result({"intent": "hack_system", "confidence": 0.9})
    with pytest.raises(ValueError):
        validate_llm_result({"intent": "reschedule", "confidence": 1.5})


def test_context_history_and_pending_passed_to_understand_message(monkeypatch, tmp_path):
    setup_db(monkeypatch, tmp_path)
    store.create_conversation("c-ctx", "AWB-CTX", "en", "unreachable", "default")
    store.add_message("c-ctx", "agent", "When would you like your delivery?")
    store.add_message("c-ctx", "customer", "Call me at 9876543210 if needed")

    captured = {}

    def fake_understand(message, language="unknown", state="started", history=None, pending=None):
        captured["message"] = message
        captured["history"] = history
        captured["state"] = state
        return {
            "intent": "unclear",
            "confidence": 0.5,
            "detected_language": "en",
            "date_text": "",
            "slot": "unknown",
            "confirmation_status": "none",
            "address_line1": "",
            "address_city": "",
            "address_pincode": "",
            "address_landmark": "",
            "needs_clarification": True,
            "missing_information": ["date"],
            "recommended_action": "ask_clarification",
        }

    monkeypatch.setattr(agent, "understand_message", fake_understand)
    agent.response("c-ctx", "delivery thoda late karna")
    assert captured["history"] is not None
    assert len(captured["history"]) == 2
    assert "9876543210" not in str(captured["history"])
    assert "[PHONE]" in str(captured["history"])


def test_negated_address_and_uncertain_confirmation_are_safe(monkeypatch, tmp_path):
    setup_db(monkeypatch, tmp_path)
    store.create_conversation("c-neg", "AWB-NEG", "en", "unreachable", "default")
    assert agent.detect_intent("Don't change my address") != "address"

    # Put conversation in awaiting_slot_confirmation
    store.update_conversation(
        "c-neg",
        state="awaiting_slot_confirmation",
        outcome_json='{"type":"reattempt_pending","date":"2026-12-24","slot":"morning"}',
    )
    # Uncertain reply must NOT trigger TMS action
    r_uncertain = agent.response("c-neg", "maybe later, I need more time")
    assert isinstance(r_uncertain[0], str)
    assert store.get_conversation("c-neg")["state"] == "awaiting_slot_confirmation"

    # Negative reply cancels confirmation cleanly
    r_no = agent.response("c-neg", "no")
    assert isinstance(r_no[0], str)
    assert store.get_conversation("c-neg")["state"] == "open"


def test_mid_flow_date_correction_updates_pending_and_reconfirms(monkeypatch, tmp_path):
    setup_db(monkeypatch, tmp_path)
    store.create_conversation("c-corr", "AWB-CORR", "en", "unreachable", "default")

    # Turn 1: tomorrow morning
    r1 = agent.response("c-corr", "Tomorrow morning")
    assert "2026-12-24" in r1[0] and "morning" in r1[0].lower()
    assert store.get_conversation("c-corr")["state"] == "awaiting_slot_confirmation"

    # Turn 2: change date to Friday (keeps morning slot!)
    r2 = agent.response("c-corr", "Actually, make it Friday instead")
    assert "2026-12-25" in r2[0] and "morning" in r2[0].lower()
    assert store.get_conversation("c-corr")["state"] == "awaiting_slot_confirmation"

    # Turn 3: confirm -> emits reattempt with corrected date and preserved slot
    r3 = agent.response("c-corr", "yes, that's correct")
    assert isinstance(r3[0], dict) and r3[0]["__action"] == "reattempt"
    assert r3[0]["payload"]["date"] == "2026-12-25"
    assert r3[0]["payload"]["slot"] == "morning"
