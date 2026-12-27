import asyncio

import pytest

from app.db import store
from app.integrations.tms import TMSClient


def setup_test_db(monkeypatch, tmp_path):
    """Use a temporary database so tests don't touch production data."""
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "test.db")
    store.init_db()


def test_successful_writeback_is_not_repeated(monkeypatch, tmp_path):
    setup_test_db(monkeypatch, tmp_path)

    client = TMSClient("test-key")
    calls = []

    async def fake_request(method, path, **kwargs):
        calls.append(kwargs["idempotency_key"])
        return {"status": "scheduled"}

    monkeypatch.setattr(client, "request", fake_request)

    payload = {"date": "2026-12-28", "slot": "morning"}
    key = "test-idempotency-001"

    first = asyncio.run(
        client.write("AWB123", "reattempt", payload, key)
    )

    second = asyncio.run(
        client.write("AWB123", "reattempt", payload, key)
    )

    assert first == second
    assert len(calls) == 1


def test_idempotency_key_cannot_be_reused_with_different_payload(
    monkeypatch, tmp_path
):
    setup_test_db(monkeypatch, tmp_path)

    client = TMSClient("test-key")

    async def fake_request(method, path, **kwargs):
        return {"status": "scheduled"}

    monkeypatch.setattr(client, "request", fake_request)

    key = "test-idempotency-002"

    asyncio.run(
        client.write(
            "AWB123",
            "reattempt",
            {"date": "2026-12-28", "slot": "morning"},
            key,
        )
    )

    with pytest.raises(ValueError, match="different payload"):
        asyncio.run(
            client.write(
                "AWB123",
                "reattempt",
                {"date": "2026-12-29", "slot": "evening"},
                key,
            )
        )


def test_retry_after_lost_response_reuses_same_key(
    monkeypatch, tmp_path
):
    setup_test_db(monkeypatch, tmp_path)

    client = TMSClient("test-key")
    calls = []

    async def fake_request(method, path, **kwargs):
        calls.append(kwargs["idempotency_key"])

        # Simulate a successful remote write whose response was lost.
        if len(calls) == 1:
            raise RuntimeError("Simulated lost response")

        return {"status": "scheduled"}

    monkeypatch.setattr(client, "request", fake_request)

    payload = {"date": "2026-12-28", "slot": "morning"}
    key = "test-idempotency-003"

    with pytest.raises(RuntimeError):
        asyncio.run(
            client.write("AWB123", "reattempt", payload, key)
        )

    result = asyncio.run(
        client.write("AWB123", "reattempt", payload, key)
    )

    assert result == {"status": "scheduled"}
    assert len(calls) == 2
    assert calls[0] == calls[1]
def test_concurrent_writeback_is_not_repeated(monkeypatch, tmp_path):
    """Two simultaneous writes with the same key should trigger one TMS request."""
    import asyncio

    setup_test_db(monkeypatch, tmp_path)

    client = TMSClient("test-key")
    calls = []

    async def fake_request(*args, **kwargs):
        calls.append(kwargs["idempotency_key"])
        await asyncio.sleep(0.05)  # Simulate network latency
        return {"status": "scheduled"}

    client.request = fake_request

    async def run_concurrent_writes():
        return await asyncio.gather(
            client.write(
                "AWB123", "reattempt",
                {"date": "2026-12-29", "slot": "morning"},
                "concurrent-test-key"
            ),
            client.write(
                "AWB123", "reattempt",
                {"date": "2026-12-29", "slot": "morning"},
                "concurrent-test-key"
            )
        )

    results = asyncio.run(run_concurrent_writes())

    assert results == [
        {"status": "scheduled"},
        {"status": "scheduled"}
    ]
    assert len(calls) == 1