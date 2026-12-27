import asyncio
import json
from datetime import datetime, timedelta, timezone

import pytest
import httpx

from app import main
from app.agents import agent
from app.db import store


def conversation(**overrides):
    result = {"id": "c1", "awb": "AWB123", "human_takeover": 0,
              "opted_out": 0, "language": "en", "state": "started", "outcome_json": None}
    result.update(overrides)
    return result


def test_start_rejects_single_mismatched_ndr_awb():
    assert main.extract_event([{"awb": "OTHER123"}], "AWB123") is None


@pytest.mark.parametrize("result,expected", [
    ({"serviceable": True}, True), ({"is_serviceable": False}, False),
    ({"status": "available"}, True), ({"message": "unknown pincode"}, False), ([], False),
])
def test_pincode_serviceability_shapes(result, expected):
    class Client:
        async def request(self, method, path): return result
    assert asyncio.run(main.check_pincode(Client(), "411001")) is expected


def test_pincode_serviceability_rejects_invalid_before_request():
    class Client:
        async def request(self, *args): raise AssertionError("invalid pincode reached TMS")
    with pytest.raises(ValueError, match="six digits"):
        asyncio.run(main.check_pincode(Client(), "41A001"))


@pytest.mark.parametrize("error", [httpx.ConnectTimeout("timeout"), httpx.HTTPStatusError("500", request=httpx.Request("GET", "https://tms.invalid"), response=httpx.Response(500))])
def test_pincode_serviceability_propagates_tms_errors(error):
    class Client:
        async def request(self, *args): raise error
    with pytest.raises(type(error)):
        asyncio.run(main.check_pincode(Client(), "411001"))


@pytest.mark.parametrize("action,payload", [
    ("address", {"line1": "4 Main St", "city": "Pune", "pincode": "411001", "landmark": "Park"}),
    ("payment-mode", {"mode": "prepaid"}),
    ("rto", {"reason": "Customer declined"}),
    ("opt-out", {"reason": "Customer requested STOP"}),
])
def test_actions_write_through_and_only_confirm_after_tms(monkeypatch, action, payload):
    writes, updates, events = [], [], []

    class Client:
        def __init__(self, key=None): pass
        async def request(self, method, path): return {"serviceable": True}
        async def write(self, awb, name, body, key):
            writes.append((awb, name, body, key))
            return {"status": "accepted"}

    monkeypatch.setattr(main, "TMSClient", Client)
    monkeypatch.setattr(main.store, "update_conversation", lambda cid, **kw: updates.append(kw))
    monkeypatch.setattr(main.store, "add_timeline", lambda *args: events.append(args))
    result = asyncio.run(main.execute_action(conversation(), {"__action": action, "payload": payload}))
    assert "confirmed" in result.lower() or action == "opt-out"
    assert len(writes) == 1 and writes[0][1] == action and writes[0][3]
    assert updates[0]["state"] == ("opted_out" if action == "opt-out" else "refused" if action == "rto" else "resolved")
    assert events[0][1] != "writeback_failed"


def test_failed_write_does_not_claim_success_or_mark_opted_out(monkeypatch):
    updates = []

    class Client:
        def __init__(self, key=None): pass
        async def write(self, *args): raise RuntimeError("unavailable")

    monkeypatch.setattr(main, "TMSClient", Client)
    monkeypatch.setattr(main.store, "update_conversation", lambda cid, **kw: updates.append(kw))
    with pytest.raises(RuntimeError):
        asyncio.run(main.execute_action(conversation(), {"__action": "opt-out", "payload": {"reason": "STOP"}}))
    assert not updates


def test_failed_action_returns_safe_message_and_records_correct_action(monkeypatch):
    events, updates = [], []
    monkeypatch.setattr(main.store, "get_conversation", lambda cid: conversation())
    monkeypatch.setattr(main.store, "add_message", lambda *args: None)
    monkeypatch.setattr(main.store, "add_timeline", lambda *args: events.append(args))
    monkeypatch.setattr(main.store, "update_conversation", lambda cid, **kw: updates.append(kw))
    monkeypatch.setattr(main, "response", lambda cid, text: [{"__action": "opt-out", "payload": {"reason": "STOP"}}])
    async def fail(*args): raise RuntimeError("unavailable")
    monkeypatch.setattr(main, "execute_action", fail)
    replies = asyncio.run(main.process_message("c1", "STOP"))
    assert "not been confirmed" in replies[0]["text"]
    assert events[0][1] == "writeback_failed"
    assert events[0][2]["action"] == "opt-out"
    assert updates[0]["state"] == "needs_human"


def test_invalid_address_never_calls_tms(monkeypatch):
    class Client:
        def __init__(self, key=None): pass
        async def write(self, *args): raise AssertionError("invalid payload reached TMS")

    monkeypatch.setattr(main, "TMSClient", Client)
    with pytest.raises(ValueError, match="Invalid address"):
        asyncio.run(main.execute_action(conversation(), {"__action": "address", "payload": {
            "line1": "4 Main St", "city": "Pune", "pincode": "bad", "landmark": ""}}))


def test_stop_returns_write_action_without_local_opt_out(monkeypatch):
    conv = conversation()
    monkeypatch.setattr(agent.store, "get_conversation", lambda cid: conv.copy())
    monkeypatch.setattr(agent.store, "update_conversation", lambda cid, **kw: conv.update(kw))
    reply = agent.response("c1", "STOP")
    assert reply[0]["__action"] == "opt-out"
    assert conv["opted_out"] == 0


def test_human_takeover_message_is_saved_as_agent_reply(monkeypatch):
    saved, events = [], []
    monkeypatch.setattr(main.store, "get_conversation", lambda cid: conversation(human_takeover=1))
    monkeypatch.setattr(main.store, "add_message", lambda *args: saved.append(args))
    monkeypatch.setattr(main.store, "add_timeline", lambda *args: events.append(args))
    result = asyncio.run(main.process_message("c1", "I will check this shipment"))
    assert result == [{"text": "I will check this shipment"}]
    assert saved == [("c1", "agent", "I will check this shipment")]
    assert events[0][1] == "human_reply_sent"


def test_reminder_is_sent_at_most_once(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "reminders.db")
    store.init_db()
    created = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat()
    store.create_conversation("reminder-1", "AWB123", "en", "unreachable")
    with store.connect() as db:
        db.execute("UPDATE conversations SET created_at=? WHERE id=?", (created, "reminder-1"))
    assert main.run_reminders() == {"reminders_sent": 1}
    assert main.run_reminders() == {"reminders_sent": 0}
    assert len(store.get_messages("reminder-1")) == 1

