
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

from app.config import TMS_BASE_URL, TMS_API_KEY
from app.db import store


logger = logging.getLogger(__name__)
REQUEST_STATS = {"requests": 0, "rate_limits": 0, "retries": 0, "failures": 0}


class TMSClient:
    # One request every 2.05 seconds keeps us below 30 requests/minute per process.
    _last_request = 0.0
    _rate_lock = asyncio.Lock()

    # Shared locks prevent simultaneous writes using the same idempotency key.
    _idempotency_locks = {}
    _idempotency_locks_guard = threading.Lock()

    def __init__(self, api_key: str | None = None, base_url: str = TMS_BASE_URL):
        self.api_key = api_key or TMS_API_KEY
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

        if not self.api_key:
            raise RuntimeError("TMS_API_KEY is not configured on the backend")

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
                    REQUEST_STATS["requests"] += 1
                    response = await client.request(
                        method,
                        self.base_url + path,
                        params=params,
                        json=json_body,
                        headers=headers,
                    )

                    # Handle TMS rate limiting.
                    if response.status_code == 429:
                        REQUEST_STATS["rate_limits"] += 1
                        REQUEST_STATS["retries"] += 1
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
                        REQUEST_STATS["retries"] += 1
                        if attempt == 4:
                            REQUEST_STATS["failures"] += 1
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
                    REQUEST_STATS["retries"] += 1
                    if attempt == 4:
                        REQUEST_STATS["failures"] += 1
                        raise

                    delay = min(8.0, 0.5 * (2 ** attempt))
                    await asyncio.sleep(
                        delay + random.random() * 0.2
                    )

        raise RuntimeError("TMS request exhausted retries")

    async def fetch_ndr_page(self, page: int = 1, per_page: int = 50):
        """Fetch a single page of open NDRs and return (items, next_page)."""
        data = await self.request(
            "GET",
            "/v1/ndr",
            params={
                "status": "open",
                "page": page,
                "per_page": per_page,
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
            nested_next = items.get("next_page")
            items = items.get("items", [])
        else:
            nested_next = None

        next_page = None
        if isinstance(data, dict):
            pagination = data.get("pagination") or data.get("meta") or {}
            next_page = data.get("next_page") or nested_next or (pagination.get("next_page") if isinstance(pagination, dict) else None)
            if not next_page and (data.get("has_more") is True or (isinstance(pagination, dict) and pagination.get("has_more") is True)):
                next_page = page + 1
        next_page = next_page if next_page and next_page != page else None
        return (items or []), next_page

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
            items, page = await self.fetch_ndr_page(page=page, per_page=50)
            all_events.extend(items)

        return all_events

    async def shipment(self, awb):
        """Retrieve shipment details and timeline."""

        return await self.request(
            "GET",
            f"/v1/shipments/{awb}",
        )

    async def register_webhook(self, url, events=None):
        """Register a webhook endpoint with the TMS API if supported by the environment."""
        payload = {"url": url, "events": events or ["ndr.created", "shipment.updated"]}
        return await self.request("POST", "/v1/webhooks", json_body=payload)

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

            except Exception as exc:
                # Keep the record pending.
                # A later retry must use exactly the same key and payload.
                logger.error("TMS write failed for action %s (error type %s)", action, type(exc).__name__)
                raise
