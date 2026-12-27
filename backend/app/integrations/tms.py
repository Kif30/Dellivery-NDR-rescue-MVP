
"""Resilient TMS client: shared rate limiting, pagination and safe idempotent writes."""

import asyncio
import hashlib
import json
import logging
import random
import threading
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx

from app.config import TMS_BASE_URL
from app.db import store


logger = logging.getLogger(__name__)


class TMSClient:
    # One request every 2.05 seconds keeps us below 30 requests/minute per process.
    _last_request = 0.0
    _rate_lock = asyncio.Lock()

    # Shared locks prevent simultaneous writes using the same idempotency key.
    _idempotency_locks = {}
    _idempotency_locks_guard = threading.Lock()

    def __init__(self, api_key: str, base_url: str = TMS_BASE_URL):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")

    @classmethod
    def _get_idempotency_lock(cls, key):
        """Get or create a shared lock for an idempotency key."""
        with cls._idempotency_locks_guard:
            if key not in cls._idempotency_locks:
                cls._idempotency_locks[key] = asyncio.Lock()

            return cls._idempotency_locks[key]

    async def _pace(self):
        """Apply shared request pacing across TMSClient instances."""
        async with type(self)._rate_lock:
            wait = 2.05 - (time.monotonic() - type(self)._last_request)

            if wait > 0:
                await asyncio.sleep(wait)

            type(self)._last_request = time.monotonic()

    async def request(
        self,
        method,
        path,
        *,
        params=None,
        json_body=None,
        idempotency_key=None,
    ):
        """Send a request with rate limiting and retry handling."""

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "application/json",
        }

        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key

        timeout = httpx.Timeout(20.0, connect=8.0)

        async with httpx.AsyncClient(timeout=timeout) as client:
            for attempt in range(5):
                await self._pace()

                try:
                    response = await client.request(
                        method,
                        self.base_url + path,
                        params=params,
                        json=json_body,
                        headers=headers,
                    )

                    # Handle TMS rate limiting.
                    if response.status_code == 429:
                        retry_after = response.headers.get("Retry-After", "3")

                        try:
                            delay = max(1.0, float(retry_after))
                        except ValueError:
                            try:
                                retry_time = parsedate_to_datetime(retry_after)

                                if retry_time.tzinfo is None:
                                    retry_time = retry_time.replace(
                                        tzinfo=timezone.utc
                                    )

                                delay = max(
                                    1.0,
                                    (
                                        retry_time
                                        - datetime.now(timezone.utc)
                                    ).total_seconds(),
                                )
                            except (TypeError, ValueError, OverflowError):
                                delay = 3.0

                        await asyncio.sleep(min(delay, 30.0))
                        continue

                    # Retry server errors with exponential backoff.
                    if response.status_code >= 500:
                        if attempt == 4:
                            response.raise_for_status()

                        delay = min(8.0, 0.5 * (2 ** attempt))
                        await asyncio.sleep(
                            delay + random.random() * 0.2
                        )
                        continue

                    response.raise_for_status()

                    if not response.content:
                        return {}

                    return response.json()

                except (httpx.TimeoutException, httpx.NetworkError):
                    if attempt == 4:
                        raise

                    delay = min(8.0, 0.5 * (2 ** attempt))
                    await asyncio.sleep(
                        delay + random.random() * 0.2
                    )

        raise RuntimeError("TMS request exhausted retries")

    async def get_ndr(self, awb=None):
        """Fetch one NDR or retrieve all open NDRs through pagination."""

        if awb:
            return await self.request(
                "GET",
                "/v1/ndr",
                params={"awb": awb},
            )

        all_events = []
        page = 1

        while page:
            data = await self.request(
                "GET",
                "/v1/ndr",
                params={
                    "status": "open",
                    "page": page,
                    "per_page": 50,
                },
            )

            if isinstance(data, dict):
                items = data.get(
                    "items",
                    data.get("ndr_events", data.get("data", [])),
                )
            else:
                items = data

            if isinstance(items, dict):
                items = items.get("items", [])

            all_events.extend(items or [])

            page = (
                data.get("next_page")
                if isinstance(data, dict)
                else None
            )

        return all_events

    async def shipment(self, awb):
        """Retrieve shipment details and timeline."""

        return await self.request(
            "GET",
            f"/v1/shipments/{awb}",
        )

    async def write(self, awb, action, payload, idempotency_key):
        """
        Perform an idempotent TMS write.

        Concurrent requests with the same key are serialized.
        A retry after an uncertain network outcome uses the same key.
        """

        # Reject invalid actions before creating database records.
        paths = {
            "reattempt": "/reattempt",
            "address": "/address",
            "payment-mode": "/payment-mode",
            "rto": "/rto",
            "opt-out": "/opt-out",
        }

        if action not in paths:
            raise ValueError("Unsupported TMS action")

        if not idempotency_key:
            raise ValueError("Idempotency key is required")

        # Create a stable hash of the payload.
        payload_hash = hashlib.sha256(
            json.dumps(
                payload,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()

        # Serialize operations sharing this idempotency key.
        lock = type(self)._get_idempotency_lock(idempotency_key)

        async with lock:

            # Check whether this operation has already been recorded.
            with store.connect() as db:
                prior = db.execute(
                    """
                    SELECT *
                    FROM writebacks
                    WHERE idempotency_key = ?
                    """,
                    (idempotency_key,),
                ).fetchone()

                if prior:
                    # A key must always represent the same payload.
                    if prior["payload_hash"] != payload_hash:
                        raise ValueError(
                            "Idempotency key reused with a different payload"
                        )

                    # A key must not be reused for another shipment/action.
                    if prior["awb"] != awb or prior["action"] != action:
                        raise ValueError(
                            "Idempotency key reused for a different operation"
                        )

                    # Return the previous successful result without another POST.
                    if prior["status"] == "succeeded":
                        return json.loads(
                            prior["response_json"] or "{}"
                        )

                else:
                    # Record the operation before contacting the TMS.
                    db.execute(
                        """
                        INSERT INTO writebacks
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            idempotency_key,
                            awb,
                            action,
                            payload_hash,
                            "pending",
                            None,
                            store.now_iso(),
                        ),
                    )

            try:
                # The same idempotency key is used for every HTTP retry.
                result = await self.request(
                    "POST",
                    f"/v1/shipments/{awb}{paths[action]}",
                    json_body=payload,
                    idempotency_key=idempotency_key,
                )

                # Mark the write as successful only after receiving the response.
                with store.connect() as db:
                    db.execute(
                        """
                        UPDATE writebacks
                        SET status = 'succeeded',
                            response_json = ?
                        WHERE idempotency_key = ?
                        """,
                        (
                            json.dumps(result),
                            idempotency_key,
                        ),
                    )

                return result

            except Exception:
                # Keep the record pending.
                # A later retry must use exactly the same key and payload.
                logger.exception(
                    "TMS write failed for AWB %s, action %s",
                    awb,
                    action,
                )
                raise
