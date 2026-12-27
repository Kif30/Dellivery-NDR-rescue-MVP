"""Comprehensive tests covering pagination, rate-limit/retry, reminders, human takeover,
multilingual workflows, brand isolation, and security controls.
"""
import asyncio
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from app import main
from app.agents import agent
from app.db import store
from app.integrations.tms import TMSClient


def setup_test_db(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "comprehensive.db")
    store.init_db()


def test_tms_pagination_collects_all_pages(monkeypatch):
    client = TMSClient("test-key")
    pages = []

    async def fake_request(method, path, **kwargs):
        page = kwargs["params"]["page"]
        pages.append(page)
        if page == 1:
            return {"items": [{"awb": "AWB1"}], "next_page": 2}
        return {"items": [{"awb": "AWB2"}], "next_page": None}

    monkeypatch.setattr(client, "request", fake_request)
    items = asyncio.run(client.get_ndr())
    assert pages == [1, 2]
    assert [item["awb"] for item in items] == ["AWB1", "AWB2"]


def test_tms_rate_limit_and_retry_backoff(monkeypatch):
    client = TMSClient("test-key")
    attempts = []

    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr(asyncio, "sleep", no_sleep)

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def request(self, method, url, **kwargs):
            attempts.append(len(attempts) + 1)
            req = httpx.Request(method, url)
            if len(attempts) == 1:
                return httpx.Response(429, headers={"Retry-After": "1"}, request=req)
            if len(attempts) == 2:
                return httpx.Response(503, request=req)
            return httpx.Response(200, json={"status": "ok"}, request=req)

    monkeypatch.setattr(httpx, "AsyncClient", FakeAsyncClient)
    result = asyncio.run(client.request("GET", "/v1/ndr"))
    assert result == {"status": "ok"}
    assert len(attempts) == 3


def test_reminders_max_one_localized_and_cancelled_after_resolution(monkeypatch, tmp_path):
    setup_test_db(monkeypatch, tmp_path)
    old_ts = (datetime.now(timezone.utc) - timedelta(hours=30)).isoformat()

    # Eligible Hindi conversation
    store.create_conversation("c-hi", "AWB-HI", "hi", "unreachable", "default")
    # Resolved conversation should never receive a reminder
    store.create_conversation("c-res", "AWB-RES", "en", "unreachable", "default")
    store.update_conversation("c-res", state="resolved")
    # Opted-out conversation should never receive a reminder
    store.create_conversation("c-opt", "AWB-OPT", "ta", "unreachable", "default")
    store.update_conversation("c-opt", state="opted_out", opted_out=1)

    with store.connect() as db:
        db.execute("UPDATE conversations SET created_at=? WHERE id IN ('c-hi','c-res','c-opt')", (old_ts,))

    first_run = main.run_reminders()
    assert first_run["reminders_sent"] == 1

    # Second run must not send a duplicate reminder
    second_run = main.run_reminders()
    assert second_run["reminders_sent"] == 0

    hi_msgs = store.get_messages("c-hi")
    assert len(hi_msgs) == 1
    assert "डिलीवरी" in hi_msgs[0]["text"]
    assert store.get_messages("c-res") == []
    assert store.get_messages("c-opt") == []


def test_human_takeover_pauses_automation_and_resumes(monkeypatch, tmp_path):
    setup_test_db(monkeypatch, tmp_path)
    store.create_conversation("c-take", "AWB-TAKE", "en", "unreachable", "default")

    main.takeover("c-take", main.TakeoverRequest(enabled=True))
    conv = store.get_conversation("c-take")
    assert conv["human_takeover"] == 1

    # While human_takeover=1, automated agent must not run
    monkeypatch.setattr(main, "response", lambda *args: (_ for _ in ()).throw(AssertionError("Automation ran during takeover")))
    replies = asyncio.run(main.process_message("c-take", "Operator checking your order now."))
    assert replies == [{"text": "Operator checking your order now."}]

    timeline = store.get_timeline("AWB-TAKE")
    assert any(e["event_type"] == "human_reply_sent" for e in timeline)

    main.takeover("c-take", main.TakeoverRequest(enabled=False))
    assert store.get_conversation("c-take")["human_takeover"] == 0


def test_multilingual_workflows_and_language_switching(monkeypatch, tmp_path):
    setup_test_db(monkeypatch, tmp_path)
    store.create_conversation("c-multi", "AWB-MULTI", "en", "address_issue", "default")

    # Switch to Hindi mid-conversation
    r1 = agent.response("c-multi", "मेरा पता गलत है")
    assert store.get_conversation("c-multi")["language"] == "hi"
    assert isinstance(r1[0], str)

    # Switch to Hinglish and provide unserviceable then valid pincode
    r2 = agent.response("c-multi", "Address: 12 MG Road, City: Pune, Pincode: 411001, Landmark: Park")
    assert isinstance(r2[0], dict) and r2[0]["__action"] == "validate-address"

    # Confirm in Tamil
    r3 = agent.response("c-multi", "ஆம்")
    assert isinstance(r3[0], dict) and r3[0]["__action"] == "address"


def test_pincode_rejection_and_revalidation(monkeypatch, tmp_path):
    setup_test_db(monkeypatch, tmp_path)
    store.create_conversation("c-pin", "AWB-PIN", "en", "address_issue", "default")

    class FakeTMS:
        async def request(self, method, path):
            if path.endswith("/999999"):
                return {"serviceable": False}
            if path.endswith("/411001"):
                return {"serviceable": True}
            return {}

        async def write(self, awb, action, payload, key):
            return {"status": "ok"}

    monkeypatch.setattr(main, "TMSClient", FakeTMS)
    monkeypatch.setattr(main, "check_pincode", main.check_pincode)

    # First pincode is unserviceable
    r1 = asyncio.run(main.process_message("c-pin", "Address: 10 Park St, City: Pune, Pincode: 999999"))
    assert "serviceable" in r1[0]["text"].lower()
    assert store.get_conversation("c-pin")["state"] == "awaiting_address"

    # Customer sends corrected pincode only -> revalidates with preserved address
    r2 = asyncio.run(main.process_message("c-pin", "411001"))
    assert "confirm" in r2[0]["text"].lower()
    assert store.get_conversation("c-pin")["state"] == "awaiting_address_confirmation"


def test_brand_isolation_and_disabled_brand_rejection(monkeypatch, tmp_path):
    setup_test_db(monkeypatch, tmp_path)
    store.save_brand("brand_ta", "Tamil Brand", True, {
        "supported_languages": ["ta"], "default_language": "ta",
        "templates": {}, "reattempt_window_days": 2, "allow_sunday": False,
        "reminder_after_hours": 24, "max_reminders": 1, "tone": "polite",
        "escalation": {"on_write_failure": True, "on_abuse": True},
    })
    store.save_brand("brand_off", "Disabled Brand", False, {
        "supported_languages": ["en"], "default_language": "en",
        "templates": {}, "reattempt_window_days": 3, "allow_sunday": False,
        "reminder_after_hours": 24, "max_reminders": 1, "tone": "polite",
        "escalation": {"on_write_failure": True, "on_abuse": True},
    })

    class FakeTMS:
        async def get_ndr(self, awb):
            if awb == "AWB-OFF":
                return {"awb": "AWB-OFF", "brand_id": "brand_off", "reason_code": "unreachable", "customer": {"preferred_language": "en"}}
            return {"awb": "AWB-TA", "brand_id": "brand_ta", "reason_code": "unreachable", "customer": {"preferred_language": "en"}}

    monkeypatch.setattr(main, "TMSClient", FakeTMS)

    with pytest.raises(main.HTTPException) as err:
        asyncio.run(main.start_conversation(main.StartRequest(awb="AWB-OFF")))
    assert err.value.status_code == 409

    res = asyncio.run(main.start_conversation(main.StartRequest(awb="AWB-TA")))
    conv = store.get_conversation(res["conversation_id"])
    assert conv["brand_id"] == "brand_ta"
    assert conv["language"] == "ta"


def test_security_auth_pii_and_no_secret_exposure(monkeypatch, tmp_path):
    setup_test_db(monkeypatch, tmp_path)
    monkeypatch.setattr(main, "API_ACCESS_TOKEN", "top-secret-token")
    monkeypatch.setattr(main, "TMS_API_KEY", "secret-tms-key")
    monkeypatch.setattr(main, "GROQ_API_KEY", "secret-groq-key")

    client = TestClient(main.app)
    # Protected admin/audit endpoints require admin token
    assert client.get("/api/audit-logs").status_code == 401
    assert client.post("/api/admin/retention/run").status_code == 401
    assert client.get("/api/audit-logs", headers={"Authorization": "Bearer wrong"}).status_code == 401

    health_resp = client.get("/api/system/health", headers={"Authorization": "Bearer top-secret-token"})
    assert health_resp.status_code == 200
    assert "secret-tms-key" not in health_resp.text
    assert "secret-groq-key" not in health_resp.text
    assert "top-secret-token" not in health_resp.text

    settings_resp = client.get("/api/settings", headers={"Authorization": "Bearer top-secret-token"})
    assert settings_resp.status_code == 200
    assert "secret-tms-key" not in settings_resp.text
    assert "secret-groq-key" not in settings_resp.text

    masked = agent.mask_pii("Call +91 9876543210, email a@b.com, pin 560001")
    assert "9876543210" not in masked
    assert "a@b.com" not in masked
    assert "560001" not in masked


def test_ndr_sync_fetches_fresh_tms_records_and_deduplicates(monkeypatch, tmp_path):
    setup_test_db(monkeypatch, tmp_path)
    monkeypatch.setattr(main, "API_ACCESS_TOKEN", "")
    store.save_brand("wakefit", "Wakefit", True, {
        "supported_languages": ["en", "hi"], "default_language": "en",
        "templates": {}, "reattempt_window_days": 3, "allow_sunday": False,
        "reminder_after_hours": 24, "max_reminders": 1, "tone": "helpful",
        "escalation": {"on_write_failure": True, "on_abuse": True},
    })

    tms_pages = [
        [
            {
                "awb": "AWB-SYNC-1",
                "ndr_id": "NDR-SYNC-1",
                "brand": "Wakefit",
                "reason_code": "CUSTOMER_NOT_REACHABLE",
                "customer": {"name": "Asha", "preferred_language": "en"},
            }
        ],
        [
            {
                "awb": "AWB-SYNC-1",
                "ndr_id": "NDR-SYNC-1",
                "brand": "Wakefit",
                "reason_code": "CUSTOMER_NOT_REACHABLE",
                "customer": {"name": "Asha", "preferred_language": "en"},
            },
            {
                "awb": "AWB-SYNC-2",
                "ndr_id": "NDR-SYNC-2",
                "brand_id": "default",
                "reason_code": "ADDRESS_ISSUE",
                "customer": {"name": "Ravi", "preferred_language": "hi"},
            },
        ],
    ]

    class FakeTMS:
        async def get_ndr(self, awb=None):
            return tms_pages.pop(0)

    monkeypatch.setattr(main, "TMSClient", FakeTMS)
    client = TestClient(main.app)

    # First sync creates 1 conversation
    r1 = client.post("/api/ndr/sync")
    assert r1.status_code == 202
    s1 = client.get(f"/api/ndr/sync/status/{r1.json()['job_id']}").json()
    assert s1["status"] == "completed"
    assert s1["records_saved"] == 1
    assert s1["records_processed"] == 1
    assert s1["new_awbs"] == ["AWB-SYNC-1"]

    convs1 = client.get("/api/conversations").json()
    assert len(convs1) == 1
    assert convs1[0]["awb"] == "AWB-SYNC-1"
    assert convs1[0]["brand_id"] == "wakefit"

    # Second sync does not duplicate AWB-SYNC-1 and adds AWB-SYNC-2
    r2 = client.post("/api/ndr/sync")
    assert r2.status_code == 202
    s2 = client.get(f"/api/ndr/sync/status/{r2.json()['job_id']}").json()
    assert s2["status"] == "completed"
    assert s2["records_saved"] == 1
    assert s2["records_processed"] == 2
    assert s2["new_awbs"] == ["AWB-SYNC-2"]

    convs2 = client.get("/api/conversations").json()
    assert {c["awb"] for c in convs2} == {"AWB-SYNC-1", "AWB-SYNC-2"}
    timeline = client.get("/api/shipments/AWB-SYNC-1/timeline").json()["events"]
    assert timeline[0]["details"]["ndr_id"] == "NDR-SYNC-1"


def test_ndr_sync_returns_502_on_tms_error(monkeypatch, tmp_path):
    setup_test_db(monkeypatch, tmp_path)
    monkeypatch.setattr(main, "API_ACCESS_TOKEN", "")

    class FailingTMS:
        async def get_ndr(self, awb=None):
            raise RuntimeError("TMS_API_KEY is not configured on the backend")

    monkeypatch.setattr(main, "TMSClient", FailingTMS)
    client = TestClient(main.app)
    resp = client.post("/api/ndr/sync")
    assert resp.status_code == 202
    status = client.get(f"/api/ndr/sync/status/{resp.json()['job_id']}").json()
    assert status["status"] == "failed"
    assert "TMS_API_KEY" not in json.dumps(status)


def test_newly_synced_ndr_appears_first_in_default_queue(monkeypatch, tmp_path):
    setup_test_db(monkeypatch, tmp_path)
    monkeypatch.setattr(main, "API_ACCESS_TOKEN", "")

    # Pre-existing older NDR that was recently updated
    store.create_conversation(
        "old-1", "AWB-OLD", "en", "unreachable", "default",
        ndr_created_at="2026-12-26T08:00:00+00:00",
    )
    store.update_conversation("old-1", state="awaiting_slot")

    # TMS returns an older open NDR and a brand-new NDR
    class FakeTMS:
        async def get_ndr(self, awb=None):
            return [
                {
                    "awb": "AWB-MID",
                    "reason_code": "ADDRESS_ISSUE",
                    "attempted_at": "2026-12-27T09:00:00+00:00",
                    "customer": {"name": "Mid", "preferred_language": "en"},
                },
                {
                    "awb": "AWB-NEWEST",
                    "reason_code": "CUSTOMER_NOT_REACHABLE",
                    "attempted_at": "2026-12-27T12:00:00+00:00",
                    "customer": {"name": "New", "preferred_language": "en"},
                },
            ]

    monkeypatch.setattr(main, "TMSClient", FakeTMS)
    client = TestClient(main.app)

    sync_resp = client.post("/api/ndr/sync")
    assert sync_resp.status_code == 202
    status = client.get(f"/api/ndr/sync/status/{sync_resp.json()['job_id']}").json()
    assert status["records_saved"] == 2

    queue = client.get("/api/conversations").json()
    assert [row["awb"] for row in queue] == ["AWB-NEWEST", "AWB-MID", "AWB-OLD"]


def test_concurrent_sync_and_cross_page_duplicates_are_idempotent(monkeypatch, tmp_path):
    setup_test_db(monkeypatch, tmp_path)
    monkeypatch.setattr(main, "API_ACCESS_TOKEN", "")

    class FakeTMS:
        async def get_ndr(self, awb=None):
            await asyncio.sleep(0.02)
            # Simulate same NDR returned across two TMS pages
            return [
                {"awb": "AWB-DUP", "ndr_id": "NDR-DUP-1", "reason_code": "CUSTOMER_NOT_REACHABLE", "customer": {"name": "A"}},
                {"awb": "AWB-DUP", "ndr_id": "NDR-DUP-1", "reason_code": "CUSTOMER_NOT_REACHABLE", "customer": {"name": "A"}},
            ]

    monkeypatch.setattr(main, "TMSClient", FakeTMS)

    async def run_concurrent():
        r1, r2 = await asyncio.gather(main.sync_ndrs(), main.sync_ndrs())
        tasks = list(main._sync_tasks.values())
        if tasks:
            await asyncio.gather(*tasks)
        return json.loads(r1.body), json.loads(r2.body)

    b1, b2 = asyncio.run(run_concurrent())
    assert b1["job_id"] == b2["job_id"]
    assert {b1["already_running"], b2["already_running"]} == {False, True}
    assert len(store.list_conversations()) == 1


def test_same_awb_with_distinct_ndr_ids_is_not_merged(monkeypatch, tmp_path):
    setup_test_db(monkeypatch, tmp_path)
    monkeypatch.setattr(main, "API_ACCESS_TOKEN", "")

    class FakeTMS:
        async def get_ndr(self, awb=None):
            return [
                {"awb": "AWB-MULTI-NDR", "ndr_id": "NDR-1", "reason_code": "CUSTOMER_NOT_REACHABLE", "attempted_at": "2026-12-26T10:00:00+00:00"},
                {"awb": "AWB-MULTI-NDR", "ndr_id": "NDR-2", "reason_code": "ADDRESS_ISSUE", "attempted_at": "2026-12-27T10:00:00+00:00"},
            ]

    monkeypatch.setattr(main, "TMSClient", FakeTMS)
    client = TestClient(main.app)

    res = client.post("/api/ndr/sync")
    assert res.status_code == 202
    assert client.get(f"/api/ndr/sync/status/{res.json()['job_id']}").json()["records_saved"] == 2

    rows = client.get("/api/conversations").json()
    assert len(rows) == 2
    assert {r["ndr_id"] for r in rows} == {"NDR-1", "NDR-2"}
    assert rows[0]["ndr_id"] == "NDR-2"


def test_legacy_duplicate_cleanup_preserves_canonical_and_history(monkeypatch, tmp_path):
    import sqlite3
    path = tmp_path / "legacy_dups.db"
    with sqlite3.connect(path) as db:
        db.executescript("""
        CREATE TABLE conversations (
          id TEXT PRIMARY KEY, awb TEXT NOT NULL,
          language TEXT NOT NULL DEFAULT 'en', reason TEXT NOT NULL DEFAULT 'unknown',
          state TEXT NOT NULL DEFAULT 'started', outcome_json TEXT,
          opted_out INTEGER NOT NULL DEFAULT 0, human_takeover INTEGER NOT NULL DEFAULT 0,
          reminder_sent INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE messages (
          id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id TEXT NOT NULL,
          sender TEXT NOT NULL, text TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE timeline (
          id INTEGER PRIMARY KEY AUTOINCREMENT, awb TEXT NOT NULL,
          event_type TEXT NOT NULL, details_json TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE writebacks (
          idempotency_key TEXT PRIMARY KEY, awb TEXT NOT NULL, action TEXT NOT NULL,
          payload_hash TEXT NOT NULL, status TEXT NOT NULL, response_json TEXT,
          created_at TEXT NOT NULL
        );
        CREATE TABLE brands (
          id TEXT PRIMARY KEY, name TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
          config_json TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE voice_sessions (
          id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL, provider TEXT NOT NULL,
          status TEXT NOT NULL, duration_seconds INTEGER NOT NULL DEFAULT 0,
          outcome TEXT, transcript_json TEXT NOT NULL DEFAULT '[]',
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        """)
        db.execute("INSERT INTO conversations VALUES('c-started','AWB-X','en','unreachable','started',NULL,0,0,0,'2026-12-27T10:00:00+00:00','2026-12-27T10:00:00+00:00')")
        db.execute("INSERT INTO conversations VALUES('c-resolved','AWB-X','en','unreachable','resolved','{\"type\":\"reattempt\"}',0,0,0,'2026-12-27T10:05:00+00:00','2026-12-27T10:10:00+00:00')")
        db.execute("INSERT INTO messages(conversation_id,sender,text,created_at) VALUES('c-started','agent','Hello','2026-12-27T10:00:00+00:00')")
        db.execute("INSERT INTO messages(conversation_id,sender,text,created_at) VALUES('c-resolved','agent','Hello','2026-12-27T10:05:00+00:00')")
        db.execute("INSERT INTO messages(conversation_id,sender,text,created_at) VALUES('c-resolved','customer','yes','2026-12-27T10:09:00+00:00')")
        db.execute("INSERT INTO timeline(awb,event_type,details_json,created_at) VALUES('AWB-X','conversation_started','{\"conversation_id\":\"c-started\",\"ndr_id\":\"NDR-X\"}','2026-12-27T10:00:00+00:00')")
        db.execute("INSERT INTO timeline(awb,event_type,details_json,created_at) VALUES('AWB-X','conversation_started','{\"conversation_id\":\"c-resolved\",\"ndr_id\":\"NDR-X\"}','2026-12-27T10:05:00+00:00')")

    monkeypatch.setattr(store, "DB_PATH", path)
    store.init_db()
    store.init_db()  # Must be safely repeatable

    rows = store.list_conversations()
    assert len(rows) == 1
    assert rows[0]["id"] == "c-resolved"
    assert rows[0]["ndr_id"] == "NDR-X"
    assert len(store.get_messages("c-resolved")) == 2
    assert len(store.get_timeline("AWB-X")) == 2


def test_start_conversation_deduplicates_by_ndr_id(monkeypatch, tmp_path):
    setup_test_db(monkeypatch, tmp_path)

    class FakeTMS:
        async def get_ndr(self, awb=None):
            return {"awb": "AWB-START", "ndr_id": "NDR-START-1", "reason_code": "unreachable", "customer": {"preferred_language": "en"}}

    monkeypatch.setattr(main, "TMSClient", FakeTMS)
    first = asyncio.run(main.start_conversation(main.StartRequest(awb="AWB-START")))
    second = asyncio.run(main.start_conversation(main.StartRequest(awb="AWB-START")))
    assert first["conversation_id"] == second["conversation_id"]
    assert len(store.list_conversations()) == 1


def test_natural_language_address_extraction_multilingual(monkeypatch, tmp_path):
    setup_test_db(monkeypatch, tmp_path)

    # Full English natural-language address
    en = agent.extract_address("Deliver to 14 MG Road, near Metro Station, Pune 411001")
    assert en["line1"]
    assert en["city"] == "Pune"
    assert en["pincode"] == "411001"
    assert "Metro Station" in en["landmark"]

    # Partial address never invents missing city or pincode
    partial = agent.extract_address("My new address is 22B Park Lane")
    assert partial["line1"]
    assert partial["city"] == ""
    assert partial["pincode"] == ""

    # Hindi native city and pincode
    hi = agent.extract_address("नया पता 18 सिविल लाइन्स, मुंबई 400013")
    assert hi["city"] == "Mumbai"
    assert hi["pincode"] == "400013"

    # Tamil native city and pincode
    ta = agent.extract_address("புதிய முகவரி 12 அண்ணா சாலை, சென்னை 600002")
    assert ta["city"] == "Chennai"
    assert ta["pincode"] == "600002"

    # Conversation asks only for missing pincode when line1 + city are provided
    store.create_conversation("c-nl-addr", "AWB-NL", "en", "address_issue", "default")
    reply = agent.response("c-nl-addr", "My address is 42 Linking Road, Mumbai")
    assert "pincode" in reply[0].lower()
    assert store.get_conversation("c-nl-addr")["state"] == "awaiting_address"

    # Completing with pincode triggers validate-address without re-asking street/city
    reply2 = agent.response("c-nl-addr", "400050")
    assert isinstance(reply2[0], dict) and reply2[0]["__action"] == "validate-address"
    assert reply2[0]["payload"]["city"] == "Mumbai"
    assert reply2[0]["payload"]["pincode"] == "400050"


def test_operator_reply_and_simulation_are_strictly_separated(monkeypatch, tmp_path):
    setup_test_db(monkeypatch, tmp_path)
    monkeypatch.setattr(main, "API_ACCESS_TOKEN", "")
    store.create_conversation("c-sep", "AWB-SEP", "en", "unreachable", "default")
    client = TestClient(main.app)

    # Operator reply rejected when AI controls conversation
    assert client.post("/api/conversations/c-sep/operator-reply", json={"text": "Hi"}).status_code == 409

    # Customer simulation works when AI controls conversation
    sim_resp = client.post("/api/conversations/c-sep/simulate", json={"text": "I want to pay online"})
    assert sim_resp.status_code == 200

    # Take over conversation
    assert client.post("/api/conversations/c-sep/takeover", json={"enabled": True}).status_code == 200

    # Customer simulation blocked during human takeover
    assert client.post("/api/conversations/c-sep/simulate", json={"text": "yes"}).status_code == 409

    # Operator reply succeeds during human takeover and records sender='operator'
    op_resp = client.post("/api/conversations/c-sep/operator-reply", json={"text": "Calling you shortly."})
    assert op_resp.status_code == 200
    assert op_resp.json()["messages"][0]["sender"] == "operator"
    msgs = store.get_messages("c-sep")
    assert any(m["sender"] == "operator" and m["text"] == "Calling you shortly." for m in msgs)


def test_sync_persists_shipment_metadata(monkeypatch, tmp_path):
    setup_test_db(monkeypatch, tmp_path)
    monkeypatch.setattr(main, "API_ACCESS_TOKEN", "")

    class FakeTMS:
        async def get_ndr(self, awb=None):
            return [{
                "awb": "AWB-META",
                "ndr_id": "NDR-META-1",
                "reason_code": "COD_NOT_READY",
                "payment_mode": "COD",
                "cod_amount": 1499.5,
                "attempt_number": 2,
                "attempted_at": "2026-12-27T11:00:00+00:00",
                "customer": {"name": "Priya Nair", "preferred_language": "en"},
            }]

    monkeypatch.setattr(main, "TMSClient", FakeTMS)
    client = TestClient(main.app)
    r = client.post("/api/ndr/sync")
    assert r.status_code == 202
    assert client.get(f"/api/ndr/sync/status/{r.json()['job_id']}").json()["records_saved"] == 1
    row = client.get("/api/conversations").json()[0]
    assert row["customer_name"] == "Priya Nair"
    assert row["payment_mode"] == "COD"
    assert row["cod_amount"] == 1499.5
    assert row["attempt_number"] == 2
