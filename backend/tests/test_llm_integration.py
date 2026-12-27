from app.agents import agent


def test_groq_classifies_unknown_message(monkeypatch):
    monkeypatch.setattr(
        agent,
        "classify_message",
        lambda message, language: {
            "intent": "reschedule",
            "confidence": 0.98,
            "date_text": "tomorrow",
            "slot": "morning",
        },
    )

    result = agent.get_intent(
        "Can you bring my parcel tomorrow morning?",
        "en",
        "open",
    )

    assert result == "reattempt"


def test_groq_receives_masked_pii(monkeypatch):
    captured = {}

    def fake_classifier(message, language):
        captured["message"] = message
        return {"intent": "address", "confidence": 0.95}

    monkeypatch.setattr(agent, "classify_message", fake_classifier)

    agent.get_intent(
        "My phone is 9876543210. Please correct my delivery details.",
        "en",
        "open",
    )

    assert "9876543210" not in captured["message"]
    assert "[PHONE]" in captured["message"]


def test_low_confidence_returns_unknown(monkeypatch):
    monkeypatch.setattr(
        agent,
        "classify_message",
        lambda message, language: {
            "intent": "prepaid",
            "confidence": 0.40,
        },
    )

    assert agent.get_intent("Something unclear", "en", "open") == "unknown"


def test_deterministic_stop_does_not_call_groq(monkeypatch):
    def fail_if_called(*args, **kwargs):
        raise AssertionError("Groq should not be called for STOP")

    monkeypatch.setattr(agent, "classify_message", fail_if_called)

    assert agent.get_intent("STOP", "en", "open") == "stop"
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from app.agents import agent


def test_groq_extracts_relative_delivery_date(monkeypatch):
    monkeypatch.setattr(
        agent,
        "classify_message",
        lambda message, language: {
            "intent": "reschedule",
            "confidence": 0.98,
            "date_text": "tomorrow",
            "slot": "morning",
        },
    )

    result = agent.get_intent_details(
        "Can you deliver tomorrow morning?",
        "en",
        "open",
    )

    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    expected = today + timedelta(days=1)

    if expected.weekday() == 6:
        assert agent.resolve_delivery_date("tomorrow") is None
    else:
        assert result["intent"] == "reattempt"
        assert result["slot"] == "morning"
        assert agent.resolve_delivery_date(result["date_text"]) == expected.isoformat()


def test_groq_extracts_day_after_tomorrow(monkeypatch):
    monkeypatch.setattr(
        agent,
        "classify_message",
        lambda message, language: {
            "intent": "reschedule",
            "confidence": 0.98,
            "date_text": "day after tomorrow",
            "slot": "evening",
        },
    )

    result = agent.get_intent_details(
        "Bring it day after tomorrow evening",
        "en",
        "open",
    )

    assert result["intent"] == "reattempt"
    assert result["slot"] == "evening"
    assert agent.resolve_delivery_date(result["date_text"]) is not None


def test_delivery_date_outside_allowed_window_is_rejected():
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    invalid_date = (today + timedelta(days=4)).isoformat()

    assert agent.resolve_delivery_date(invalid_date) is None

def test_delivery_date_is_preserved_across_messages(monkeypatch):
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    import json

    # Find a valid delivery date within the allowed window.
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()

    target = next(
        today + timedelta(days=i)
        for i in range(1, 4)
        if (today + timedelta(days=i)).weekday() != 6
    )

    # Simulate a conversation stored in the database.
    conversation = {
        "id": "test-conversation",
        "language": "en",
        "state": "open",
        "opted_out": 0,
        "outcome_json": None,
    }

    def fake_get_conversation(cid):
        return conversation.copy()

    def fake_update_conversation(cid, **kwargs):
        conversation.update(kwargs)

    monkeypatch.setattr(
        agent.store,
        "get_conversation",
        fake_get_conversation,
    )

    monkeypatch.setattr(
        agent.store,
        "update_conversation",
        fake_update_conversation,
    )

    # First message: customer provides a date but no slot.
    monkeypatch.setattr(
        agent,
        "classify_message",
        lambda message, language: {
            "intent": "reschedule",
            "confidence": 0.98,
            "date_text": target.isoformat(),
            "slot": "unknown",
        },
    )

    first_reply = agent.response(
        "test-conversation",
        f"Can you deliver on {target.isoformat()}?",
    )

    assert conversation["state"] == "awaiting_slot"

    saved = json.loads(conversation["outcome_json"])
    assert saved["date"] == target.isoformat()
    assert saved["slot"] is None

    # Second message: customer provides only the missing slot.
    monkeypatch.setattr(
        agent,
        "classify_message",
        lambda message, language: {
            "intent": "reschedule",
            "confidence": 0.98,
            "date_text": None,
            "slot": "morning",
        },
    )

    second_reply = agent.response(
        "test-conversation",
        "Morning",
    )

    # Previously collected date must survive.
    saved = json.loads(conversation["outcome_json"])

    assert conversation["state"] == "awaiting_slot_confirmation"
    assert saved["date"] == target.isoformat()
    assert saved["slot"] == "morning"

    # The agent must request confirmation, not schedule immediately.
    assert "confirm" in second_reply[0].lower()
def test_reattempt_requires_explicit_confirmation(monkeypatch):
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    import json

    # Find a valid delivery date within the challenge's allowed window.
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()

    target = next(
        today + timedelta(days=i)
        for i in range(1, 4)
        if (today + timedelta(days=i)).weekday() != 6
    )

    # Simulate a database conversation.
    conversation = {
        "id": "confirmation-test",
        "language": "en",
        "state": "open",
        "opted_out": 0,
        "outcome_json": None,
    }

    monkeypatch.setattr(
        agent.store,
        "get_conversation",
        lambda cid: conversation.copy(),
    )

    def fake_update(cid, **kwargs):
        conversation.update(kwargs)

    monkeypatch.setattr(
        agent.store,
        "update_conversation",
        fake_update,
    )

    # Simulate Groq extracting the date and slot.
    monkeypatch.setattr(
        agent,
        "classify_message",
        lambda message, language: {
            "intent": "reschedule",
            "confidence": 0.99,
            "date_text": target.isoformat(),
            "slot": "afternoon",
        },
    )

    # Step 1: Customer requests a delivery.
    first_reply = agent.response(
        "confirmation-test",
        f"Please deliver on {target.isoformat()} afternoon",
    )

    assert conversation["state"] == "awaiting_slot_confirmation"
    assert "confirm" in first_reply[0].lower()

    # No TMS action should be generated before confirmation.
    assert not any(
        isinstance(reply, dict) and reply.get("__action")
        for reply in first_reply
    )

    # Step 2: Customer rejects the proposed schedule.
    no_reply = agent.response("confirmation-test", "NO")

    assert conversation["state"] == "open"
    assert conversation["outcome_json"] is None
    assert no_reply

    # Step 3: Customer requests the delivery again.
    agent.response(
        "confirmation-test",
        f"Please deliver on {target.isoformat()} afternoon",
    )

    # Step 4: Customer explicitly confirms.
    yes_reply = agent.response("confirmation-test", "YES")

    assert len(yes_reply) == 1
    assert yes_reply[0]["__action"] == "reattempt"
    assert yes_reply[0]["payload"]["date"] == target.isoformat()
    assert yes_reply[0]["payload"]["slot"] == "afternoon"