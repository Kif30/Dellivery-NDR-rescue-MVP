"""Resilient TMS client: shared rate limiting, pagination and safe idempotent writes."""
import asyncio
import hashlib
import json
import logging
import random
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx

from app.config import TMS_BASE_URL
from app.db import store

logger = logging.getLogger(__name__)


class TMSClient:
    # One request every 2.05s keeps us safely below 30 requests/minute per process.
    _last_request = 0.0
    _rate_lock = asyncio.Lock()

    def __init__(self, api_key: str, base_url: str = TMS_BASE_URL):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")

    async def _pace(self):
        async with self._rate_lock:
            wait = 2.05 - (time.monotonic() - self._last_request)
            if wait > 0:
                await asyncio.sleep(wait)
            type(self)._last_request = time.monotonic()

    async def request(self, method, path, *, params=None, json_body=None, idempotency_key=None):
        headers = {"Authorization": f"Bearer {self.api_key}", "Accept": "application/json"}
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        timeout = httpx.Timeout(20.0, connect=8.0)
        async with httpx.AsyncClient(timeout=timeout) as client:
            for attempt in range(5):
                await self._pace()
                try:
                    response = await client.request(method, self.base_url + path, params=params,
                                                    json=json_body, headers=headers)
                    if response.status_code == 429:
                        retry_after = response.headers.get("Retry-After", "3")
                        try: delay = max(1.0, float(retry_after))
                        except ValueError:
                            try: delay = max(1.0, (parsedate_to_datetime(retry_after) - datetime.now(timezone.utc)).total_seconds())
                            except Exception: delay = 3.0
                        await asyncio.sleep(min(delay, 30))
                        continue
                    if response.status_code >= 500:
                        if attempt == 4: response.raise_for_status()
                        await asyncio.sleep(min(8, 0.5 * (2 ** attempt)) + random.random() * 0.2)
                        continue
                    response.raise_for_status()
                    if not response.content: return {}
                    return response.json()
                except (httpx.TimeoutException, httpx.NetworkError):
                    if attempt == 4: raise
                    await asyncio.sleep(min(8, 0.5 * (2 ** attempt)) + random.random() * 0.2)
        raise RuntimeError("TMS request exhausted retries")

    async def get_ndr(self, awb=None):
        if awb:
            return await self.request("GET", "/v1/ndr", params={"awb": awb})
        all_events, page = [], 1
        while page:
            data = await self.request("GET", "/v1/ndr", params={"status": "open", "page": page, "per_page": 100})
            items = data.get("items", data.get("ndr_events", data.get("data", []))) if isinstance(data, dict) else data
            if isinstance(items, dict): items = items.get("items", [])
            all_events.extend(items or [])
            page = data.get("next_page") if isinstance(data, dict) else None
        return all_events

    async def shipment(self, awb):
        return await self.request("GET", f"/v1/shipments/{awb}")

    async def write(self, awb, action, payload, idempotency_key):
        # A deterministic key is reused for every retry, including a lost-success response.
        payload_hash = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
        with store.connect() as db:
            prior = db.execute("SELECT * FROM writebacks WHERE idempotency_key=?", (idempotency_key,)).fetchone()
            if prior and prior["status"] == "succeeded":
                return json.loads(prior["response_json"] or "{}")
            if prior and prior["payload_hash"] != payload_hash:
                raise ValueError("Idempotency key reused with a different payload")
            db.execute("INSERT OR IGNORE INTO writebacks VALUES (?,?,?,?,?,?,?)",
                       (idempotency_key, awb, action, payload_hash, "pending", None, store.now_iso()))
        paths = {"reattempt": "/reattempt", "address": "/address", "payment-mode": "/payment-mode", "rto": "/rto", "opt-out": "/opt-out"}
        if action not in paths: raise ValueError("Unsupported TMS action")
        try:
            result = await self.request("POST", f"/v1/shipments/{awb}{paths[action]}",
                                        json_body=payload, idempotency_key=idempotency_key)
            with store.connect() as db:
                db.execute("UPDATE writebacks SET status='succeeded',response_json=? WHERE idempotency_key=?",
                           (json.dumps(result), idempotency_key))
            return result
        except Exception:
            # Leave pending. A later retry must use exactly the same key and payload.
            raise
