"""Deterministic-clock tests for natural-language date and delivery slot understanding."""
from datetime import datetime
from zoneinfo import ZoneInfo

from app.agents import agent
from app.db import store

IST = ZoneInfo("Asia/Kolkata")


def freeze_ist(monkeypatch, year, month, day, hour=10, minute=0):
    fixed = datetime(year, month, day, hour, minute, tzinfo=IST)
    monkeypatch.setattr(agent, "_now_ist", lambda: fixed)
    return fixed


def setup_db(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "date_nlp.db")
    store.init_db()


def test_relative_and_window_dates_deterministic(monkeypatch):
    # Wednesday 2026-12-23 IST
    freeze_ist(monkeypatch, 2026, 12, 23)
    assert agent.extract_date_expression("tomorrow")["date"] == "2026-12-24"
    assert agent.extract_date_expression("day after tomorrow")["date"] == "2026-12-25"
    assert agent.extract_date_expression("after two days")["date"] == "2026-12-25"
    assert agent.extract_date_expression("in three days")["date"] == "2026-12-26"
    # Outside 3-day window
    out = agent.extract_date_expression("in 5 days")
    assert out["status"] == "out_of_range"
    assert out["date"] is None
    assert out["raw_date"] == "2026-12-28"


def test_this_weekday_vs_next_weekday(monkeypatch):
    # Friday 2026-12-25 IST
    freeze_ist(monkeypatch, 2026, 12, 25)
    # "Monday" is 2026-12-28 (3 days ahead -> valid!)
    this_mon = agent.extract_date_expression("Can you deliver it on Monday?")
    assert this_mon["status"] == "valid"
    assert this_mon["date"] == "2026-12-28"
    # "Next Monday" is 2027-01-04 (10 days ahead -> out of range, distinct from "Monday")
    next_mon = agent.extract_date_expression("Next Monday")
    assert next_mon["status"] == "out_of_range"
    assert next_mon["raw_date"] == "2027-01-04"
    assert next_mon["date"] is None


def test_sunday_rejection_never_auto_changes(monkeypatch, tmp_path):
    setup_db(monkeypatch, tmp_path)
    # Saturday 2026-12-26 IST -> tomorrow is Sunday 2026-12-27
    freeze_ist(monkeypatch, 2026, 12, 26)
    res = agent.extract_date_expression("tomorrow")
    assert res["status"] == "sunday"
    assert res["date"] is None
    assert res["raw_date"] == "2026-12-27"

    store.create_conversation("c-sun", "AWB-SUN", "en", "unreachable", "default")
    reply = agent.response("c-sun", "Please deliver on Sunday morning")
    assert "not available on sundays" in reply[0].lower()
    assert "2026-12-27" in reply[0]
    assert store.get_conversation("c-sun")["state"] == "awaiting_slot"


def test_multilingual_hindi_hinglish_tamil_date_and_slot(monkeypatch, tmp_path):
    setup_db(monkeypatch, tmp_path)
    # Wednesday 2026-12-23 IST
    freeze_ist(monkeypatch, 2026, 12, 23)

    # Hinglish: "Kal shaam ko bhej dena."
    store.create_conversation("c-hinglish", "AWB-HL", "hinglish", "unreachable", "default")
    r_hl = agent.response("c-hinglish", "Kal shaam ko bhej dena.")
    assert "2026-12-24" in r_hl[0]
    assert "evening" in r_hl[0].lower()
    assert store.get_conversation("c-hinglish")["state"] == "awaiting_slot_confirmation"

    # Hindi: "कल सुबह" and "दो दिन बाद"
    assert agent.extract_date_expression("कल सुबह")["date"] == "2026-12-24"
    assert agent.detect_slot("कल सुबह") == "morning"
    assert agent.extract_date_expression("दो दिन बाद")["date"] == "2026-12-25"
    assert agent.extract_date_expression("अगले सोमवार")["status"] == "out_of_range"

    # Tamil: "நாளை காலை", "நாளை மறுநாள்", "இரண்டு நாட்களுக்குப் பிறகு"
    assert agent.extract_date_expression("நாளை காலை")["date"] == "2026-12-24"
    assert agent.detect_slot("நாளை காலை") == "morning"
    assert agent.extract_date_expression("நாளை மறுநாள்")["date"] == "2026-12-25"
    assert agent.extract_date_expression("இரண்டு நாட்களுக்குப் பிறகு")["date"] == "2026-12-25"
    assert agent.extract_date_expression("அடுத்த திங்கள்")["status"] == "out_of_range"


def test_date_only_asks_slot_and_slot_only_asks_date_then_confirms(monkeypatch, tmp_path):
    setup_db(monkeypatch, tmp_path)
    # Friday 2026-12-25 IST -> Monday is 2026-12-28 (valid)
    freeze_ist(monkeypatch, 2026, 12, 25)
    store.create_conversation("c-turn", "AWB-TURN", "en", "unreachable", "default")

    # Turn 1: date only
    r1 = agent.response("c-turn", "Can you deliver it on Monday?")
    assert "2026-12-28" in r1[0]
    assert "morning" in r1[0].lower() and "evening" in r1[0].lower()
    assert store.get_conversation("c-turn")["state"] == "awaiting_slot"

    # Turn 2: slot only -> asks for confirmation with resolved date & slot
    r2 = agent.response("c-turn", "afternoon")
    assert "2026-12-28" in r2[0] and "afternoon" in r2[0].lower()
    assert store.get_conversation("c-turn")["state"] == "awaiting_slot_confirmation"

    # Turn 3: explicit YES triggers reattempt action
    r3 = agent.response("c-turn", "yes")
    assert isinstance(r3[0], dict) and r3[0]["__action"] == "reattempt"
    assert r3[0]["payload"]["date"] == "2026-12-28"
    assert r3[0]["payload"]["slot"] == "afternoon"


def test_ist_midnight_boundary(monkeypatch):
    # 2026-12-27 23:55 IST (18:25 UTC)
    freeze_ist(monkeypatch, 2026, 12, 27, 23, 55)
    assert agent.extract_date_expression("tomorrow")["date"] == "2026-12-28"

    # 2026-12-28 00:05 IST (still 2026-12-27 18:35 UTC!)
    freeze_ist(monkeypatch, 2026, 12, 28, 0, 5)
    assert agent.extract_date_expression("tomorrow")["date"] == "2026-12-29"
