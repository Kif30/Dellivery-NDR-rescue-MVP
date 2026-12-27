"""Dellivery NDR Rescue API."""
import asyncio
import json
import logging
import re
import sqlite3
import uuid
import hashlib
import hmac
import statistics
import time
from collections import Counter, deque
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, model_validator

from app.config import (EVAL_ENABLED, FRONTEND_ORIGINS, FRONTEND_ORIGIN_REGEX, API_ACCESS_TOKEN,
                        EVALUATOR_ACCESS_TOKEN, EVALUATOR_SESSION_SECRET, EVALUATOR_SESSION_TTL_SECONDS,
                        EVALUATOR_RATE_LIMIT_PER_MINUTE,
                        APP_ENV, TMS_API_KEY, GROQ_API_KEY,
                        TMS_WEBHOOK_SECRET, DATA_RETENTION_DAYS, MESSAGING_PROVIDER, VOICE_PROVIDER,
                        VOICE_MAX_ATTEMPTS_PER_CONVERSATION, VOICE_REQUIRE_CONSENT, VOICE_DND_CHECK_ENABLED,
                        VOICE_CALL_WINDOW_START_HOUR, VOICE_CALL_WINDOW_END_HOUR,
                        VOICE_NO_RESPONSE_TIMEOUT_MINUTES, VOICE_STATUS_CALLBACK_URL,
                        WHATSAPP_WEBHOOK_VERIFY_TOKEN,
                        COST_PER_RTO, COD_FIRST_ATTEMPT_FAILURE_RATE, MESSAGE_COST, LLM_COST_PER_CONVERSATION,
                        OPERATIONAL_COST_PER_CONVERSATION, OPERATIONAL_COST_IS_ACTUAL)
from app.db import store
from app.integrations.tms import TMSClient
from app.agents.agent import start_message, response, detect_language, mask_pii, TRANSLATIONS, flow_text, brand_message
from app.integrations.voice import get_voice_provider, voice_provider_status, is_within_calling_window, TERMINAL_CALL_STATES
from app.integrations.messaging import get_messaging_provider, messaging_provider_status

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("dellivery")
API_STATS = {"errors": 0}
_sync_lock = asyncio.Lock()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    log.info("Initializing application app_env=%s db_path=%s", APP_ENV, store.DB_PATH)
    if APP_ENV not in ("development", "dev", "local", "test") and not API_ACCESS_TOKEN:
        log.warning("API_ACCESS_TOKEN is empty while APP_ENV=%s; refusing open operations access", APP_ENV)
    try:
        store.init_db()
        recovered = store.recover_stale_sync_jobs()
        if recovered:
            log.warning("Recovered %d stale running sync job(s) from previous process", recovered)
    except Exception:
        log.exception("Database initialization failed for db_path=%s", store.DB_PATH)
        raise
    log.info("Application startup complete")
    yield


app = FastAPI(title="Dellivery NDR Rescue", version="0.1.0", lifespan=lifespan)


_eval_rate_buckets: dict[str, deque] = {}


def _evaluator_signing_key() -> bytes:
    # Separate signing secret preferred; falls back to a domain-separated hash of EVALUATOR_ACCESS_TOKEN.
    if EVALUATOR_SESSION_SECRET:
        return EVALUATOR_SESSION_SECRET.encode("utf-8")
    if EVALUATOR_ACCESS_TOKEN:
        return hashlib.sha256(f"eval-session:{EVALUATOR_ACCESS_TOKEN}".encode("utf-8")).digest()
    return b""


def _issue_evaluator_session() -> dict:
    key = _evaluator_signing_key()
    if not key:
        raise RuntimeError("EVALUATOR_ACCESS_TOKEN is not configured")
    now = int(time.time())
    ttl = max(60, min(86400, int(EVALUATOR_SESSION_TTL_SECONDS)))
    exp = now + ttl
    payload_b = json.dumps({"role": "evaluator", "exp": exp, "jti": str(uuid.uuid4())}, separators=(",", ":")).encode("utf-8")
    import base64
    payload_s = base64.urlsafe_b64encode(payload_b).decode("ascii").rstrip("=")
    sig = hmac.new(key, payload_s.encode("ascii"), hashlib.sha256).hexdigest()
    return {"token": f"eval.{payload_s}.{sig}", "expires_at": exp, "role": "evaluator", "read_only": True}


def _verify_evaluator_session(tok: str) -> dict | None:
    if not tok or not tok.startswith("eval."):
        return None
    key = _evaluator_signing_key()
    if not key:
        return None
    parts = tok.split(".")
    if len(parts) != 3:
        return None
    _, payload_s, supplied_sig = parts
    expected_sig = hmac.new(key, payload_s.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(supplied_sig, expected_sig):
        return None
    try:
        import base64
        padded = payload_s + "=" * (-len(payload_s) % 4)
        claims = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
        if claims.get("role") != "evaluator":
            return None
        if int(claims.get("exp", 0)) <= int(time.time()):
            return None
        return claims
    except Exception:
        return None


def _check_evaluator_rate_limit(bucket_key: str) -> bool:
    now = time.monotonic()
    window = 60.0
    limit = max(1, int(EVALUATOR_RATE_LIMIT_PER_MINUTE))
    q = _eval_rate_buckets.setdefault(bucket_key, deque())
    while q and now - q[0] > window:
        q.popleft()
    if len(q) >= limit:
        return False
    q.append(now)
    return True


def _is_evaluator_allowed(method: str, path: str) -> bool:
    """Restrict evaluator sessions strictly to read-only operational endpoints."""
    if path == "/api/audit-logs":
        return False
    return method == "GET"


@app.middleware("http")
async def protect_operations(request: Request, call_next):
    path = request.url.path
    is_webhook = path.startswith("/api/webhooks/")
    is_eval_auth = path == "/api/auth/evaluator-session"
    if request.method != "OPTIONS" and path.startswith("/api/") and not is_webhook and not is_eval_auth:
        if APP_ENV not in ("development", "dev", "local", "test") and not API_ACCESS_TOKEN and not EVALUATOR_ACCESS_TOKEN:
            return JSONResponse({"detail": "API_ACCESS_TOKEN must be configured outside development"}, status_code=503)
        supplied = request.headers.get("Authorization", "")
        has_bearer = supplied.startswith("Bearer ")
        raw_token = supplied[7:].strip() if has_bearer else ""

        # 1. Administrator access (full read/write) — preserved unchanged.
        if API_ACCESS_TOKEN and has_bearer and hmac.compare_digest(raw_token, API_ACCESS_TOKEN):
            request.state.role = "admin"
            response_obj = await call_next(request)
            if response_obj.status_code >= 400:
                API_STATS["errors"] += 1
            return response_obj

        # 2. Restricted evaluator session (read-only + expiring + rate-limited).
        if has_bearer and raw_token.startswith("eval."):
            claims = _verify_evaluator_session(raw_token)
            if not claims:
                return JSONResponse({"detail": "Evaluator session expired or invalid"}, status_code=401)
            if not _check_evaluator_rate_limit(str(claims.get("jti") or "eval")):
                return JSONResponse({"detail": "Evaluator rate limit exceeded"}, status_code=429)
            if not _is_evaluator_allowed(request.method, path):
                return JSONResponse({"detail": "Evaluator access is read-only"}, status_code=403)
            request.state.role = "evaluator"
            response_obj = await call_next(request)
            if response_obj.status_code >= 400:
                API_STATS["errors"] += 1
            return response_obj

        # 3. Direct auth required when API_ACCESS_TOKEN is configured.
        if API_ACCESS_TOKEN:
            log.warning(
                "auth_rejected path=%s method=%s has_auth_header=%s has_bearer_prefix=%s has_non_empty_token=%s",
                path, request.method, bool(supplied), has_bearer, bool(raw_token),
            )
            return JSONResponse({"detail": "Unauthorized"}, status_code=401)
    response_obj = await call_next(request)
    if response_obj.status_code >= 400:
        API_STATS["errors"] += 1
    return response_obj


@app.post("/api/auth/evaluator-session")
def create_evaluator_session(request: Request):
    """Server-to-server exchange: validates EVALUATOR_ACCESS_TOKEN and issues a short-lived read-only session."""
    if not EVALUATOR_ACCESS_TOKEN:
        raise HTTPException(404, "Evaluator access is not configured")
    client_ip = request.client.host if request.client else "unknown"
    if not _check_evaluator_rate_limit(f"auth:{client_ip}"):
        raise HTTPException(429, "Too many session requests")
    supplied = (request.headers.get("X-Evaluator-Key") or "").strip()
    if not supplied or not hmac.compare_digest(supplied, EVALUATOR_ACCESS_TOKEN):
        raise HTTPException(401, "Invalid evaluator credential")
    session = _issue_evaluator_session()
    return session


# Add CORSMiddleware LAST so it wraps OUTERMOST around protect_operations and handles OPTIONS first.
app.add_middleware(
    CORSMiddleware,
    allow_origins=FRONTEND_ORIGINS,
    allow_origin_regex=FRONTEND_ORIGIN_REGEX,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "X-Operator-Id"],
)

class StartRequest(BaseModel):
    awb: str = Field(min_length=3, max_length=100)

class MessageRequest(BaseModel):
    text: str = Field(min_length=1, max_length=4000)

class TakeoverRequest(BaseModel):
    enabled: bool = True


class BrandRequest(BaseModel):
    id: str = Field(min_length=2, max_length=40, pattern=r"^[a-zA-Z0-9_-]+$")
    name: str = Field(min_length=1, max_length=100)
    enabled: bool = True
    supported_languages: list[str] = Field(default_factory=lambda: ["en"], min_length=1)
    default_language: str = "en"
    templates: dict[str, str] = Field(default_factory=dict)
    reattempt_window_days: int = Field(default=3, ge=0, le=3)
    reminder_after_hours: int = Field(default=24, ge=1, le=168)
    max_reminders: int = Field(default=1, ge=0, le=1)
    tone: str = Field(default="helpful and concise", max_length=120)
    escalation: dict[str, bool] = Field(default_factory=lambda: {"on_write_failure": True, "on_abuse": True})

    @model_validator(mode="after")
    def validate_languages(self):
        allowed = {"en", "hi", "hinglish", "ta"}
        if len(set(self.supported_languages)) != len(self.supported_languages) or not set(self.supported_languages) <= allowed:
            raise ValueError("Unsupported or duplicate brand language")
        if self.default_language not in self.supported_languages:
            raise ValueError("Default language must be supported by the brand")
        return self


class VoiceStartRequest(BaseModel):
    conversation_id: str = Field(min_length=1, max_length=100)
    to_number: str | None = Field(default=None, max_length=25)
    callback_url: str | None = Field(default=None, max_length=500)


class VoiceConsentRequest(BaseModel):
    conversation_id: str = Field(min_length=1, max_length=100)
    consented: bool
    source: str = Field(default="operator_recorded", min_length=1, max_length=80)
    dnd_status: str = Field(default="unknown", pattern=r"^(clear|blocked|unknown)$")


class VoiceFallbackRequest(BaseModel):
    conversation_id: str | None = Field(default=None, max_length=100)
    limit: int = Field(default=1, ge=1, le=50)
    bulk: bool = False
    phone_numbers: dict[str, str] = Field(default_factory=dict)
    callback_url: str | None = Field(default=None, max_length=500)
    timeout_minutes: int | None = Field(default=None, ge=1, le=10080)


def _operator_actor(request: Request) -> str:
    """Return unverified client-supplied operator label. Not cryptographic user identity/RBAC."""
    raw = (request.headers.get("X-Operator-Id") or "").strip()
    return f"unverified:{raw[:60]}" if raw else "unverified_operator"


class VoiceTranscriptRequest(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    confidence: float = Field(default=1.0, ge=0, le=1)


class VoiceCompleteRequest(BaseModel):
    outcome: str = Field(min_length=1, max_length=80)
    duration_seconds: int = Field(default=0, ge=0, le=86400)


def extract_event(data, awb):
    if isinstance(data, list): items = data
    elif isinstance(data, dict):
        items = data.get("items", data.get("ndr_events", data.get("data", [])))
        if isinstance(items, dict): items = [items]
        if not items and (data.get("awb") or data.get("tracking_number")): items = [data]
    else: items = []
    for item in items or []:
        if str(item.get("awb", item.get("tracking_number", ""))) == awb:
            return item
    return None

async def check_pincode(client, pincode):
    if not re.fullmatch(r"\d{6}", str(pincode)):
        raise ValueError("Pincode must contain six digits")
    result = await client.request("GET", f"/v1/pincodes/{pincode}")
    if not isinstance(result, dict):
        return False
    serviceable = result.get("serviceable", result.get("is_serviceable"))
    status = str(result.get("status", "")).strip().lower()
    return serviceable is True or status in ("serviceable", "available")


async def execute_action(conv, action):
    awb = conv["awb"]
    client = TMSClient()
    payload = action["payload"]
    name = action["__action"]
    required = {
        "reattempt": {"date", "slot", "note"},
        "address": {"line1", "city", "pincode", "landmark"},
        "payment-mode": {"mode"},
        "rto": {"reason"},
        "opt-out": {"reason"},
    }
    if name not in required or not isinstance(payload, dict) or not required[name].issubset(payload):
        raise ValueError("Invalid action payload")
    if name == "reattempt":
        from app.agents.agent import resolve_delivery_date
        brand = store.get_brand(conv.get("brand_id", "default"))
        window = brand["config"].get("reattempt_window_days", 3) if brand else 3
        try:
            from datetime import date, timedelta
            from zoneinfo import ZoneInfo
            allowed = resolve_delivery_date(payload["date"]) == payload["date"] and date.fromisoformat(payload["date"]) <= datetime.now(ZoneInfo("Asia/Kolkata")).date() + timedelta(days=window)
        except ValueError:
            allowed = False
        if payload["slot"] not in ("morning", "afternoon", "evening") or not allowed:
            raise ValueError("Invalid reattempt date or slot")
    if name == "address" and (not re.fullmatch(r"\d{6}", str(payload["pincode"])) or not payload["line1"].strip() or not payload["city"].strip()):
        raise ValueError("Invalid address payload")
    if name == "payment-mode" and payload["mode"] != "prepaid":
        raise ValueError("Unsupported payment mode")
    idem = f"ndr-rescue:{awb}:{name}:{uuid.uuid5(uuid.NAMESPACE_URL, json.dumps(payload,sort_keys=True))}"
    if name == "address":
        if not await check_pincode(client, payload["pincode"]):
            raise ValueError("Pincode is not serviceable")
    result = await client.write(awb, name, payload, idem)
    state = "opted_out" if name == "opt-out" else ("refused" if name == "rto" else "resolved")
    store.update_conversation(conv["id"], state=state, opted_out=int(name == "opt-out"), outcome_json=json.dumps({"type":name, **payload}))
    event_name = {"rto": "rto_confirmed", "address": "address_updated", "payment-mode": "payment_mode_updated", "reattempt": "reattempt_scheduled", "opt-out": "customer_opted_out"}[name]
    store.add_timeline(awb, event_name, {"result": result, "outcome": payload})
    lang = conv.get("language", "en")
    brand = store.get_brand(conv.get("brand_id", "default"))
    texts = TRANSLATIONS.get(lang, TRANSLATIONS["en"])
    key = "stop" if name == "opt-out" else "confirm"
    return brand_message(brand.get("config") if brand else None, key, texts[key])

async def process_message(cid, text):
    conv = store.get_conversation(cid)
    if not conv: raise HTTPException(404, "Conversation not found")
    if conv["human_takeover"]:
        store.add_message(cid, "agent", text)
        store.add_timeline(conv["awb"], "human_reply_sent", {"conversation_id": cid})
        return [{"text": text}]
    store.add_message(cid, "customer", text)
    # Logs contain only masked text; raw content is persisted only as operational conversation history.
    log.info("customer_message conversation=%s text=%s", cid, mask_pii(text))
    replies = response(cid, text)
    safe_replies = []
    for reply in replies:
        if isinstance(reply, dict) and reply.get("__action"):
            action = reply
            success_message = reply.get("success_message")
            conv = store.get_conversation(cid)
            if action["__action"] == "validate-address":
                payload = action["payload"]
                try:
                    serviceable = await check_pincode(TMSClient(), payload.get("pincode", ""))
                except Exception as exc:
                    serviceable = False
                    log.warning("pincode check failed conversation=%s error_type=%s", cid, type(exc).__name__)
                    store.add_timeline(conv["awb"], "serviceability_check_failed", {"conversation_id": cid, "error_type": type(exc).__name__})
                if serviceable:
                    lang = conv.get("language", "en")
                    brand = store.get_brand(conv.get("brand_id", "default"))
                    reply = flow_text(lang, "address_confirm", brand.get("config") if brand else None, line1=payload["line1"], city=payload["city"], pincode=payload["pincode"], landmark=payload.get("landmark") or "not provided")
                else:
                    store.update_conversation(cid, state="awaiting_address", outcome_json=json.dumps({"type":"address_pending", **payload}))
                    brand = store.get_brand(conv.get("brand_id", "default"))
                    reply = flow_text(conv.get("language", "en"), "pincode_unsupported", brand.get("config") if brand else None)
            else:
              try: reply = await execute_action(conv, reply); reply = success_message or reply
              except Exception as exc:
                log.error("TMS action failed conversation=%s action=%s error_type=%s", cid, action.get("__action", "unknown"), type(exc).__name__)
                reply = "I couldn't confirm that update yet. Your request has not been confirmed. A support teammate can help you."
                store.update_conversation(cid, state="needs_human")
                store.add_timeline(conv["awb"], "writeback_failed", {"action": action.get("__action", "unknown"), "error_type": type(exc).__name__})
        store.add_message(cid, "agent", str(reply))
        safe_replies.append({"text": str(reply)})
    store.add_timeline(conv["awb"], "message_exchanged", {"conversation_id": cid, "customer_text_masked": mask_pii(text), "reply_count": len(safe_replies)})
    return safe_replies

@app.get("/health")
def health(): return {"status": "ok"}

def _resolve_brand(event, configured):
    raw_brand = str(event.get("brand_id") or event.get("brand") or "default").strip()
    if raw_brand in configured:
        return configured[raw_brand]
    lowered = raw_brand.lower()
    for brand in configured.values():
        if brand["id"].lower() == lowered or brand["name"].lower() == lowered:
            return brand
    return configured["default"]


def _find_existing_conversation(awb, ndr_id):
    if ndr_id:
        return store.get_conversation_by_ndr_id(ndr_id)
    return store.get_conversation_by_awb(awb)


def _create_conversation_from_event(event, awb):
    cid = str(uuid.uuid4())
    customer = event.get("customer") or {}
    raw_lang = str(customer.get("preferred_language") or event.get("language") or "en").lower()
    lang_aliases = {"hindi": "hi", "hi": "hi", "tamil": "ta", "ta": "ta", "hinglish": "hinglish", "english": "en", "en": "en"}
    lang = lang_aliases.get(raw_lang, detect_language(raw_lang))
    reason = str(event.get("reason_code", event.get("reason", "unknown")))
    configured = {brand["id"]: brand for brand in store.list_brands()}
    brand = _resolve_brand(event, configured)
    if not brand["enabled"]:
        raise HTTPException(409, "This brand is currently disabled")
    supported = brand["config"].get("supported_languages", ["en"])
    if lang not in supported:
        lang = brand["config"].get("default_language", "en")
    brand_id = brand["id"]
    ndr_ts = event.get("attempted_at") or event.get("created_at") or event.get("ndr_date") or event.get("timestamp")
    ndr_id = str(event.get("ndr_id") or event.get("id") or "").strip() or None
    customer_name = str(customer.get("name") or event.get("customer_name") or "").strip() or None
    payment_mode = str(event.get("payment_mode") or event.get("cod_or_prepaid") or "").strip() or None
    raw_cod = event.get("cod_amount")
    try:
        cod_amount = float(raw_cod) if raw_cod is not None and raw_cod != "" else None
    except (TypeError, ValueError):
        cod_amount = None
    raw_attempt = event.get("attempt_number") or event.get("attempt_no") or event.get("attempts")
    try:
        attempt_number = int(raw_attempt) if raw_attempt is not None and raw_attempt != "" else None
    except (TypeError, ValueError):
        attempt_number = None
    store.create_conversation(
        cid, awb, lang, reason, brand_id,
        ndr_created_at=str(ndr_ts) if ndr_ts else None,
        ndr_id=ndr_id,
        customer_name=customer_name,
        payment_mode=payment_mode,
        cod_amount=cod_amount,
        attempt_number=attempt_number,
    )
    greeting = start_message(event, lang, brand["config"])
    store.add_message(cid, "agent", greeting)
    details = {"conversation_id": cid, "reason": reason, "language": lang}
    if ndr_id:
        details["ndr_id"] = ndr_id
    store.add_timeline(awb, "conversation_started", details)
    return {"conversation_id": cid, "messages": [{"text": greeting}]}


async def start_conversation(body: StartRequest):
    client = TMSClient()
    try: data = await client.get_ndr(body.awb)
    except Exception as exc: raise HTTPException(502, f"TMS read failed: {type(exc).__name__}")
    event = extract_event(data, body.awb)
    if not event: raise HTTPException(404, "No NDR event found for this AWB")
    ndr_id = str(event.get("ndr_id") or event.get("id") or "").strip() or None
    existing = _find_existing_conversation(body.awb, ndr_id)
    if existing:
        return {"conversation_id": existing["id"], "messages": store.get_messages(existing["id"])}
    return _create_conversation_from_event(event, body.awb)


def _persist_ndr_batch(events, seen_keys):
    new_awbs = []
    processed = 0
    for event in events:
        if not isinstance(event, dict):
            continue
        awb = str(event.get("awb") or event.get("tracking_number") or "").strip()
        if not awb:
            continue
        processed += 1
        ndr_id = str(event.get("ndr_id") or event.get("id") or "").strip() or None
        dedupe_key = ("ndr", ndr_id) if ndr_id else ("awb", awb)
        if dedupe_key in seen_keys:
            continue
        seen_keys.add(dedupe_key)
        if _find_existing_conversation(awb, ndr_id):
            continue
        try:
            _create_conversation_from_event(event, awb)
            new_awbs.append(awb)
        except sqlite3.IntegrityError:
            continue
        except HTTPException as exc:
            if exc.status_code == 409:
                continue
            raise
    return processed, new_awbs


_sync_tasks: dict[str, asyncio.Task] = {}


async def _run_sync_job(job_id: str):
    """Fetch open TMS NDR pages sequentially and persist each page incrementally."""
    async with _sync_lock:
        client = TMSClient()
        seen_keys = set()
        pages_fetched = 0
        total_processed = 0
        saved_awbs = []
        errors = []
        page = 1

        try:
            if hasattr(client, "fetch_ndr_page"):
                while page:
                    store.update_sync_job(job_id, current_page=page)
                    try:
                        items, next_page = await client.fetch_ndr_page(page=page, per_page=50)
                    except Exception as exc:
                        err_msg = f"{type(exc).__name__}"
                        log.warning("ndr_sync_page_failed job=%s page=%s error=%s", job_id, page, err_msg)
                        errors.append({"page": page, "error": err_msg})
                        store.update_sync_job(job_id, errors_json=json.dumps(errors))
                        # Stop pagination on page-1 failure or after unrecoverable fetch failure
                        break
                    pages_fetched += 1
                    processed, new_awbs = _persist_ndr_batch(items, seen_keys)
                    total_processed += processed
                    saved_awbs.extend(new_awbs)
                    store.update_sync_job(
                        job_id,
                        pages_fetched=pages_fetched,
                        records_processed=total_processed,
                        records_saved=len(saved_awbs),
                        current_page=next_page or page,
                        new_awbs_json=json.dumps(saved_awbs[-100:]),
                    )
                    page = next_page
            else:
                events = await client.get_ndr()
                if not isinstance(events, list):
                    events = [events] if events else []
                pages_fetched = 1
                total_processed, new_awbs = _persist_ndr_batch(events, seen_keys)
                saved_awbs.extend(new_awbs)
                store.update_sync_job(
                    job_id,
                    pages_fetched=pages_fetched,
                    records_processed=total_processed,
                    records_saved=len(saved_awbs),
                    new_awbs_json=json.dumps(saved_awbs[-100:]),
                )
        except Exception as exc:
            err_msg = f"{type(exc).__name__}"
            log.warning("ndr_sync_job_failed job=%s error=%s", job_id, err_msg)
            errors.append({"page": page, "error": err_msg})

        if errors and pages_fetched == 0:
            final_status = "failed"
        elif errors:
            final_status = "completed_with_errors"
        else:
            final_status = "completed"

        store.update_sync_job(
            job_id,
            status=final_status,
            pages_fetched=pages_fetched,
            records_processed=total_processed,
            records_saved=len(saved_awbs),
            errors_json=json.dumps(errors),
            new_awbs_json=json.dumps(saved_awbs[-100:]),
            finished_at=store.now_iso(),
        )
        _sync_tasks.pop(job_id, None)
        log.info(
            "ndr_sync_finished job=%s status=%s pages=%d processed=%d saved=%d errors=%d",
            job_id, final_status, pages_fetched, total_processed, len(saved_awbs), len(errors),
        )


@app.post("/api/ndr/sync", status_code=202)
async def sync_ndrs():
    """Start a background NDR sync job and return immediately with HTTP 202 and job_id."""
    active = store.get_active_sync_job()
    if active:
        return JSONResponse(
            {"job_id": active["job_id"], "status": active["status"], "already_running": True},
            status_code=202,
        )
    job_id = str(uuid.uuid4())
    store.create_sync_job(job_id)
    task = asyncio.create_task(_run_sync_job(job_id))
    _sync_tasks[job_id] = task
    return JSONResponse(
        {"job_id": job_id, "status": "running", "already_running": False},
        status_code=202,
    )


@app.get("/api/ndr/sync/status")
def sync_status_latest():
    job = store.get_latest_sync_job()
    return job or {"status": "idle", "pages_fetched": 0, "records_processed": 0, "records_saved": 0, "errors": []}


@app.get("/api/ndr/sync/status/{job_id}")
def sync_status(job_id: str):
    job = store.get_sync_job(job_id)
    if not job:
        raise HTTPException(404, "Sync job not found")
    return job


REMINDER_TEXT = {
    "en": "Checking in: would you still like help arranging your delivery? Reply STOP to opt out.",
    "hi": "क्या आप डिलीवरी तय करने में मदद चाहते हैं? संदेश बंद करने के लिए STOP लिखें।",
    "hinglish": "Kya aap delivery arrange karne mein help chahte hain? Messages rokne ke liye STOP bhejein.",
    "ta": "விநியோகத்தை ஏற்பாடு செய்ய உதவி வேண்டுமா? செய்திகளை நிறுத்த STOP என அனுப்பவும்.",
}

@app.post("/api/conversations/start")
async def conversation_start(body: StartRequest):
    return await start_conversation(body)

@app.post("/api/eval/conversations")
async def eval_start(body: StartRequest):
    if not EVAL_ENABLED: raise HTTPException(404, "Evaluation hooks are disabled")
    return await start_conversation(body)

@app.post("/api/eval/conversations/{conversation_id}/messages")
async def eval_message(conversation_id: str, body: MessageRequest):
    if not EVAL_ENABLED: raise HTTPException(404, "Evaluation hooks are disabled")
    return {"messages": await process_message(conversation_id, body.text)}

@app.post("/api/conversations/{conversation_id}/messages")
async def chat_message(conversation_id: str, body: MessageRequest):
    return {"messages": await process_message(conversation_id, body.text)}


@app.post("/api/conversations/{conversation_id}/operator-reply")
def operator_reply(conversation_id: str, body: MessageRequest, request: Request):
    """Send a reply as a human operator. Only permitted while human takeover is active."""
    conv = store.get_conversation(conversation_id)
    if not conv:
        raise HTTPException(404, "Conversation not found")
    if not conv["human_takeover"]:
        raise HTTPException(409, "Take over this conversation before sending an operator reply")
    store.add_message(conversation_id, "operator", body.text)
    store.add_timeline(conv["awb"], "human_reply_sent", {"conversation_id": conversation_id})
    store.add_audit_log(_operator_actor(request), "operator_reply_sent", conversation_id, {"awb": conv["awb"], "length": len(body.text)})
    return {"messages": [{"sender": "operator", "text": body.text}]}


@app.post("/api/conversations/{conversation_id}/simulate")
async def simulate_customer_message(conversation_id: str, body: MessageRequest):
    """Simulate a customer reply for internal console testing. Disabled during human takeover."""
    conv = store.get_conversation(conversation_id)
    if not conv:
        raise HTTPException(404, "Conversation not found")
    if conv["human_takeover"]:
        raise HTTPException(409, "Human operator controls this conversation; resume AI before simulating customer replies")
    return {"messages": await process_message(conversation_id, body.text)}

def _actor_from_header(x_operator_id: str | None) -> str:
    """Return unverified client-supplied operator label. Not cryptographic user identity/RBAC."""
    raw = (x_operator_id or "").strip() if isinstance(x_operator_id, str) else ""
    return f"unverified:{raw[:60]}" if raw else "unverified_operator"


@app.post("/api/conversations/{conversation_id}/takeover")
def takeover(conversation_id: str, body: TakeoverRequest, x_operator_id: str | None = Header(default=None, alias="X-Operator-Id")):
    conv = store.get_conversation(conversation_id)
    if not conv: raise HTTPException(404, "Conversation not found")
    store.update_conversation(conversation_id, human_takeover=int(body.enabled))
    store.add_timeline(conv["awb"], "human_takeover_changed", {"enabled": body.enabled})
    store.add_audit_log(_actor_from_header(x_operator_id), "takeover_changed", conversation_id, {"awb": conv["awb"], "enabled": body.enabled})
    return {"ok": True, "human_takeover": body.enabled}

@app.get("/api/conversations")
def conversations():
    rows = store.list_conversations()
    for row in rows:
        row["outcome"] = json.loads(row.pop("outcome_json") or "null")
    return rows

@app.get("/api/conversations/{conversation_id}")
def conversation_detail(conversation_id: str):
    conv = store.get_conversation(conversation_id)
    if not conv: raise HTTPException(404, "Conversation not found")
    conv["messages"] = store.get_messages(conversation_id)
    conv["timeline"] = store.get_timeline(conv["awb"])
    conv["outcome"] = json.loads(conv.pop("outcome_json") or "null")
    return conv

@app.post("/api/reminders/run")
def run_reminders():
    # A scheduler can invoke this periodically; claiming and recording is atomic.
    from datetime import datetime, timezone, timedelta
    from zoneinfo import ZoneInfo
    rows = store.list_conversations()
    sent = 0
    for row in rows:
        if row["reminder_sent"] or row["opted_out"] or row["human_takeover"] or row["state"] not in ("started", "awaiting_slot", "awaiting_address"):
            continue
        try: created = datetime.fromisoformat(row["created_at"])
        except Exception: continue
        if created.tzinfo is None: created = created.replace(tzinfo=timezone.utc)
        brand = next((b for b in store.list_brands() if b["id"] == row.get("brand_id")), None)
        delay = brand["config"].get("reminder_after_hours", 24) if brand else 24
        if brand and brand["config"].get("max_reminders", 1) == 0: continue
        if created.tzinfo is None: created = created.replace(tzinfo=timezone.utc)
        now_ist = datetime.now(ZoneInfo("Asia/Kolkata"))
        if now_ist - created.astimezone(ZoneInfo("Asia/Kolkata")) < timedelta(hours=delay): continue
        lang = row["language"] if row["language"] in REMINDER_TEXT else "en"
        sent += int(store.send_reminder_once(row["id"], row["awb"], REMINDER_TEXT[lang]))
    return {"reminders_sent": sent}

@app.get("/api/metrics")
def metrics():
    result = build_analytics()
    return {"contacted": result["contacted"], "resolved": result["resolved"],
            "rescued_percent": result["rescue_rate"],
            "average_time_to_resolve_seconds": result["average_resolution_seconds"],
            "total": result["total_ndr_shipments"]}


VERIFIED_EVENT_FOR_OUTCOME = {
    "reattempt": "reattempt_scheduled",
    "address": "address_updated",
    "payment-mode": "payment_mode_updated",
}

ACTIVITY_LABELS = {
    "conversation_started": "New NDR received & customer contacted",
    "reattempt_scheduled": "Delivery reattempt scheduled",
    "address_updated": "Address updated",
    "payment_mode_updated": "Shipment converted to prepaid",
    "customer_opted_out": "Customer opted out",
    "rto_confirmed": "RTO confirmed",
    "human_takeover_changed": "Human takeover updated",
    "human_reply_sent": "Operator reply sent",
    "writeback_failed": "TMS writeback failed",
    "serviceability_check_failed": "Pincode serviceability check failed",
    "reminder_sent": "Reminder sent",
    "voice_session_started": "Voice session started",
    "voice_low_confidence_handoff": "Voice low-confidence handoff",
    "voice_session_completed": "Voice session completed",
}


def _ist_date_range(preset="all", start_date=None, end_date=None):
    from datetime import date, timedelta
    from zoneinfo import ZoneInfo
    ist = ZoneInfo("Asia/Kolkata")
    today = datetime.now(ist).date()
    p = (preset or "all").lower()
    if p == "today":
        s_day = e_day = today
    elif p == "7d":
        s_day, e_day = today - timedelta(days=6), today
    elif p == "30d":
        s_day, e_day = today - timedelta(days=29), today
    elif p == "custom" or start_date or end_date:
        p = "custom"
        try:
            s_day = date.fromisoformat(start_date) if start_date else None
            e_day = date.fromisoformat(end_date) if end_date else None
        except ValueError:
            raise HTTPException(422, "Dates must use YYYY-MM-DD")
        if s_day and e_day and s_day > e_day:
            raise HTTPException(422, "Start date must not be after end date")
    else:
        p, s_day, e_day = "all", None, None

    start_utc = datetime(s_day.year, s_day.month, s_day.day, tzinfo=ist).astimezone(timezone.utc).isoformat() if s_day else None
    end_utc = datetime(e_day.year, e_day.month, e_day.day, tzinfo=ist).astimezone(timezone.utc) + timedelta(days=1) if e_day else None
    return {
        "preset": p,
        "start_date": s_day.isoformat() if s_day else None,
        "end_date": e_day.isoformat() if e_day else None,
        "start_utc": start_utc,
        "end_utc": end_utc.isoformat() if end_utc else None,
    }


def _parse_iso_utc(ts):
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def build_overview(preset="all", start_date=None, end_date=None):
    rng = _ist_date_range(preset, start_date, end_date)
    start_dt = _parse_iso_utc(rng["start_utc"])
    end_dt = _parse_iso_utc(rng["end_utc"])

    all_rows = store.list_conversations()
    selected = []
    for row in all_rows:
        ts = _parse_iso_utc(row.get("ndr_created_at") or row.get("created_at"))
        if start_dt and (ts is None or ts < start_dt):
            continue
        if end_dt and (ts is None or ts >= end_dt):
            continue
        selected.append(row)

    contacted_ids = store.contacted_conversation_ids()
    verified_events = store.verified_rescue_awbs()
    failed_awbs = store.failed_writeback_awbs(rng["start_utc"], rng["end_utc"])

    total = len(selected)
    open_rows, contacted_rows, verified_rescued_rows = [], [], []
    pending_response_rows, human_rows, rto_rows, opted_out_rows = [], [], [], []
    durations = []
    status_counts = Counter()

    for row in selected:
        state = row["state"]
        status_counts[state] += 1
        outcome = json.loads(row.get("outcome_json") or "{}") if row.get("outcome_json") else {}
        otype = outcome.get("type")

        is_closed = state in ("resolved", "refused", "opted_out", "closed_abuse")
        if not is_closed:
            open_rows.append(row)
        if row["id"] in contacted_ids:
            contacted_rows.append(row)

        req_event = VERIFIED_EVENT_FOR_OUTCOME.get(otype)
        is_verified_rescue = state == "resolved" and req_event is not None and req_event in verified_events.get(row["awb"], set())
        if is_verified_rescue:
            verified_rescued_rows.append(row)
            c_dt = _parse_iso_utc(row.get("created_at"))
            u_dt = _parse_iso_utc(row.get("updated_at"))
            if c_dt and u_dt and u_dt >= c_dt:
                durations.append((u_dt - c_dt).total_seconds())

        if row["human_takeover"] == 1 or state == "needs_human":
            human_rows.append(row)
        elif not is_closed:
            pending_response_rows.append(row)

        if state == "refused" and otype == "rto":
            rto_rows.append(row)
        if state == "opted_out":
            opted_out_rows.append(row)

    event_totals = store.event_counts(rng["start_utc"], rng["end_utc"])
    failed_writebacks = event_totals.get("writeback_failed", 0)
    contacted_count = len(contacted_rows)
    verified_count = len(verified_rescued_rows)
    resolved_total = verified_count + len(rto_rows) + len(opted_out_rows)

    messages_in_range = store.message_count(rng["start_utc"], rng["end_utc"])
    est_ops_cost = messages_in_range * MESSAGE_COST + contacted_count * (LLM_COST_PER_CONVERSATION + OPERATIONAL_COST_PER_CONVERSATION)
    est_avoided = verified_count * COST_PER_RTO

    def priority_info(r):
        if r["human_takeover"] == 1 or r["state"] == "needs_human":
            return (0, "Human takeover")
        if r["awb"] in failed_awbs:
            return (1, "Failed writeback")
        if r["state"] in ("started", "open"):
            return (2, "New NDR / awaiting contact")
        if r["state"].startswith("awaiting_"):
            return (3, "Awaiting customer response")
        return (4, r["state"].replace("_", " "))

    priority_candidates = [
        r for r in selected
        if r["human_takeover"] == 1 or r["state"] == "needs_human" or r["awb"] in failed_awbs
        or r["state"] not in ("resolved", "refused", "opted_out", "closed_abuse")
    ]
    priority_candidates.sort(key=lambda r: (priority_info(r)[0], r.get("ndr_created_at") or r.get("created_at") or ""), reverse=False)
    priority_queue = []
    for r in priority_candidates[:10]:
        _rank, reason_label = priority_info(r)
        priority_queue.append({
            "id": r["id"], "awb": r["awb"], "ndr_id": r.get("ndr_id"),
            "customer_name": r.get("customer_name"), "brand_id": r.get("brand_id") or "default",
            "reason": r["reason"], "state": r["state"], "priority_label": reason_label,
            "human_takeover": r["human_takeover"], "has_failed_writeback": r["awb"] in failed_awbs,
            "timestamp": r.get("ndr_created_at") or r.get("created_at"),
        })

    raw_activity = store.get_recent_timeline(limit=15, start_utc=rng["start_utc"], end_utc=rng["end_utc"])
    recent_activity = [
        {
            "awb": ev["awb"],
            "event_type": ev["event_type"],
            "label": ACTIVITY_LABELS.get(ev["event_type"], ev["event_type"].replace("_", " ")),
            "conversation_id": ev["details"].get("conversation_id"),
            "created_at": ev["created_at"],
        }
        for ev in raw_activity
        if ev["event_type"] != "message_exchanged"
    ][:10]

    return {
        "range": {"preset": rng["preset"], "start_date": rng["start_date"], "end_date": rng["end_date"], "timezone": "Asia/Kolkata"},
        "kpis": {
            "open_ndr_shipments": len(open_rows),
            "contacted_customers": contacted_count,
            "verified_rescued_shipments": verified_count,
            "pending_customer_responses": len(pending_response_rows),
            "human_intervention_required": len(human_rows),
            "rto_cases": len(rto_rows),
        },
        "performance": {
            "total_shipments": total,
            "contact_rate_percent": round(100 * contacted_count / total, 1) if total else None,
            "resolution_rate_percent": round(100 * resolved_total / total, 1) if total else None,
            "verified_rescue_rate_percent": round(100 * verified_count / contacted_count, 1) if contacted_count else None,
            "average_resolution_seconds": round(sum(durations) / len(durations), 1) if durations else None,
            "failed_writebacks": failed_writebacks,
        },
        "financial": {
            "is_estimate": True,
            "estimated_rto_cost_avoided": round(est_avoided, 2),
            "estimated_operation_cost": round(est_ops_cost, 2),
            "estimated_savings": round(est_avoided - est_ops_cost, 2),
            "cost_per_verified_rescued": round(est_ops_cost / verified_count, 2) if verified_count and est_ops_cost else None,
            "actual_operating_cost_available": OPERATIONAL_COST_IS_ACTUAL,
            "assumptions": {
                "cost_per_rto": COST_PER_RTO,
                "message_cost": MESSAGE_COST,
                "llm_cost_per_conversation": LLM_COST_PER_CONVERSATION,
                "operational_cost_per_conversation": OPERATIONAL_COST_PER_CONVERSATION,
            },
        },
        "status_breakdown": [{"state": s, "count": c} for s, c in status_counts.most_common()],
        "priority_queue": priority_queue,
        "recent_activity": recent_activity,
    }


@app.get("/api/overview")
def overview(preset: str = "all", start_date: str | None = None, end_date: str | None = None):
    return build_overview(preset, start_date, end_date)


def build_analytics(start_date=None, end_date=None, brand_id=None):
    from datetime import date, timedelta
    try:
        if start_date: date.fromisoformat(start_date)
        if end_date: date.fromisoformat(end_date)
    except ValueError:
        raise HTTPException(422, "Dates must use YYYY-MM-DD")
    if start_date and end_date and start_date > end_date:
        raise HTTPException(422, "Start date must not be after end date")
    rows = store.list_conversations()
    selected = []
    for row in rows:
        if brand_id and row.get("brand_id", "default") != brand_id:
            continue
        day = row["created_at"][:10]
        if start_date and day < start_date: continue
        if end_date and day > end_date: continue
        selected.append(row)
    total = len(selected)
    resolved_rows = [r for r in selected if r["state"] == "resolved" and json.loads(r.get("outcome_json") or "{}").get("type") in ("reattempt", "address", "payment-mode")]
    rto_rows = [r for r in selected if r["state"] == "refused" and json.loads(r.get("outcome_json") or "{}").get("type") == "rto"]
    pending_rows = [r for r in selected if r["state"] not in ("resolved", "refused", "opted_out", "closed_abuse")]
    contacted = total
    event_end = (date.fromisoformat(end_date) + timedelta(days=1)).isoformat() if end_date else None
    failed_events = store.event_counts(start_date, event_end, brand_id).get("writeback_failed", 0)
    durations, trend = [], Counter()
    for row in resolved_rows:
        try:
            duration = (datetime.fromisoformat(row["updated_at"]) - datetime.fromisoformat(row["created_at"])).total_seconds()
            durations.append(duration)
            trend[row["updated_at"][:10]] += 1
        except (TypeError, ValueError):
            continue
    rescued, rto = len(resolved_rows), len(rto_rows)
    messages = store.message_count(start_date, event_end, brand_id)
    estimated_ops_cost = messages * MESSAGE_COST + contacted * (LLM_COST_PER_CONVERSATION + OPERATIONAL_COST_PER_CONVERSATION)
    avoided = rescued * COST_PER_RTO
    return {
        "total_ndr_shipments": total, "contacted": contacted, "resolved": rescued,
        "rescued_shipments": rescued, "rto_shipments": rto, "pending_shipments": len(pending_rows),
        "failed_writebacks": failed_events,
        "rescue_rate": round(100 * rescued / contacted, 1) if contacted else 0,
        "resolution_rate": round(100 * rescued / total, 1) if total else 0,
        "average_resolution_seconds": round(sum(durations) / len(durations), 1) if durations else None,
        "median_resolution_seconds": round(statistics.median(durations), 1) if durations else None,
        "trends": [{"date": day, "resolved": count} for day, count in sorted(trend.items())],
        "financial": {
            "estimated_rto_cost": round(rto * COST_PER_RTO, 2),
            "estimated_rto_cost_avoided": round(avoided, 2),
            "estimated_operation_cost": round(estimated_ops_cost, 2),
            "estimated_operational_savings": round(avoided - estimated_ops_cost, 2),
            "estimated_cost_per_rescued": round(estimated_ops_cost / rescued, 2) if rescued and estimated_ops_cost else None,
            "estimated_roi_percent": round(100 * (avoided - estimated_ops_cost) / estimated_ops_cost, 1) if OPERATIONAL_COST_IS_ACTUAL and estimated_ops_cost else None,
            "actual_operating_cost_available": OPERATIONAL_COST_IS_ACTUAL,
            "assumptions": {"first_attempt_cod_failure_rate": COD_FIRST_ATTEMPT_FAILURE_RATE,
                            "cost_per_rto": COST_PER_RTO, "message_cost": MESSAGE_COST,
                            "llm_cost_per_conversation": LLM_COST_PER_CONVERSATION,
                            "operational_cost_per_conversation": OPERATIONAL_COST_PER_CONVERSATION},
        },
        "metric_source": "recorded conversation outcomes; financial values are estimates from configurable assumptions",
    }


@app.get("/api/analytics")
def analytics(start_date: str | None = None, end_date: str | None = None, brand_id: str | None = None):
    return build_analytics(start_date, end_date, brand_id)


@app.get("/api/system/health")
def system_health():
    database = "ok"
    try:
        with store.connect() as db:
            db.execute("SELECT 1").fetchone()
    except Exception:
        database = "unavailable"
    events = store.event_counts()
    from app.integrations.tms import REQUEST_STATS
    voice_info = voice_provider_status()
    msg_info = messaging_provider_status()
    return {
        "backend": "ok", "database": database,
        "app_env": APP_ENV,
        "tms": "configured" if TMS_API_KEY else "not_configured",
        "llm": "configured" if GROQ_API_KEY else "not_configured",
        "voice_provider": voice_info["status"],
        "voice_live": voice_info["live"],
        "messaging_provider": msg_info["status"],
        "messaging_live": msg_info["live"],
        "webhook_events": store.webhook_stats(),
        "tms_webhook_signature": "enabled" if TMS_WEBHOOK_SECRET else "not_configured",
        "failed_tms_writes": events.get("writeback_failed", 0),
        "api_errors": API_STATS["errors"],
        "tms_request_stats": dict(REQUEST_STATS),
        "dashboard_auth": "enabled" if API_ACCESS_TOKEN else "development_open_access",
        "data_retention_days": DATA_RETENTION_DAYS if DATA_RETENTION_DAYS > 0 else "disabled",
    }


@app.get("/api/settings")
def get_settings():
    from app.config import TMS_BASE_URL, LLM_PROVIDER, LLM_MODEL
    return {
        "timezone": "Asia/Kolkata",
        "app_env": APP_ENV,
        "tms_base_url": TMS_BASE_URL,
        "tms_configured": bool(TMS_API_KEY),
        "tms_webhook_secret_configured": bool(TMS_WEBHOOK_SECRET),
        "llm_provider": LLM_PROVIDER,
        "llm_model": LLM_MODEL,
        "llm_configured": bool(GROQ_API_KEY),
        "messaging_provider": MESSAGING_PROVIDER,
        "voice_provider": VOICE_PROVIDER,
        "voice_calling_window_ist": f"{VOICE_CALL_WINDOW_START_HOUR:02d}:00-{VOICE_CALL_WINDOW_END_HOUR:02d}:00",
        "voice_require_consent": VOICE_REQUIRE_CONSENT,
        "voice_max_attempts": VOICE_MAX_ATTEMPTS_PER_CONVERSATION,
        "data_retention_days": DATA_RETENTION_DAYS,
        "eval_enabled": EVAL_ENABLED,
        "dashboard_auth_enabled": bool(API_ACCESS_TOKEN),
        "allowed_origins": FRONTEND_ORIGINS,
        "financial_assumptions": {
            "cost_per_rto": COST_PER_RTO,
            "first_attempt_cod_failure_rate": COD_FIRST_ATTEMPT_FAILURE_RATE,
            "message_cost": MESSAGE_COST,
            "llm_cost_per_conversation": LLM_COST_PER_CONVERSATION,
            "operational_cost_per_conversation": OPERATIONAL_COST_PER_CONVERSATION,
            "operational_cost_is_actual": OPERATIONAL_COST_IS_ACTUAL,
        },
    }


@app.get("/api/audit-logs")
def audit_logs(limit: int = 50):
    return store.list_audit_logs(max(1, min(200, limit)))


@app.post("/api/admin/retention/run")
def run_retention(request: Request):
    deleted = store.purge_expired_conversations(DATA_RETENTION_DAYS)
    store.add_audit_log(_operator_actor(request), "retention_run", details={"retention_days": DATA_RETENTION_DAYS, "deleted": deleted})
    return {"retention_days": DATA_RETENTION_DAYS, "deleted_conversations": deleted}


def _verify_tms_signature(raw_body: bytes, signature: str) -> bool:
    if not TMS_WEBHOOK_SECRET:
        # Fail closed outside local development/test environments.
        return APP_ENV in ("development", "dev", "local", "test")
    if not signature:
        return False
    supplied = signature.strip()
    if supplied.startswith("sha256="):
        supplied = supplied[7:]
    expected = hmac.new(TMS_WEBHOOK_SECRET.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(supplied, expected)


@app.post("/api/webhooks/tms")
async def tms_webhook(request: Request):
    """Receive inbound TMS webhook events with signature check and idempotent deduplication."""
    raw_body = await request.body()
    sig = request.headers.get("X-TMS-Signature") or request.headers.get("X-Webhook-Signature") or ""
    if not _verify_tms_signature(raw_body, sig):
        raise HTTPException(401, "Invalid TMS webhook signature")
    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise HTTPException(400, "Invalid JSON payload")
    if not isinstance(payload, dict):
        raise HTTPException(400, "Webhook payload must be a JSON object")

    event_type = str(payload.get("event_type") or payload.get("event") or "ndr.created").strip()
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    awb = str(data.get("awb") or data.get("tracking_number") or "").strip()
    if not awb:
        raise HTTPException(422, "Webhook payload missing AWB")

    payload_hash = hashlib.sha256(raw_body).hexdigest()
    event_id = str(payload.get("event_id") or payload.get("id") or f"tms:{awb}:{event_type}:{payload_hash[:16]}")
    if not store.record_webhook_event(event_id, "tms", event_type, "received", payload_hash):
        return {"ok": True, "duplicate": True, "event_id": event_id}

    ndr_id = str(data.get("ndr_id") or data.get("id") or "").strip() or None
    existing = _find_existing_conversation(awb, ndr_id)
    if existing:
        store.add_timeline(awb, "tms_webhook_received", {"event_id": event_id, "event_type": event_type})
        return {"ok": True, "duplicate": False, "conversation_id": existing["id"], "created": False}

    try:
        created = _create_conversation_from_event(data, awb)
        return {"ok": True, "duplicate": False, "conversation_id": created["conversation_id"], "created": True}
    except HTTPException as exc:
        if exc.status_code == 409:
            return {"ok": True, "duplicate": False, "skipped": "brand_disabled"}
        raise


@app.get("/api/webhooks/messaging")
def messaging_webhook_verify(request: Request):
    """Verify Meta WhatsApp Cloud webhook subscription challenge."""
    mode = request.query_params.get("hub.mode")
    token = request.query_params.get("hub.verify_token", "")
    challenge = request.query_params.get("hub.challenge", "")
    if mode == "subscribe" and WHATSAPP_WEBHOOK_VERIFY_TOKEN and hmac.compare_digest(token, WHATSAPP_WEBHOOK_VERIFY_TOKEN):
        return JSONResponse(content=int(challenge) if challenge.isdigit() else challenge)
    raise HTTPException(403, "Webhook verification failed")


def _parse_whatsapp_inbound(payload: dict) -> list[dict]:
    """Parse Meta WhatsApp Cloud nested entry[].changes[].value.messages[] or flat mock payloads."""
    items = []
    entries = payload.get("entry")
    if isinstance(entries, list):
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            for change in entry.get("changes") or []:
                value = change.get("value") if isinstance(change, dict) else None
                if not isinstance(value, dict):
                    continue
                for msg in value.get("messages") or []:
                    if not isinstance(msg, dict):
                        continue
                    text_obj = msg.get("text") if isinstance(msg.get("text"), dict) else {}
                    text = str(text_obj.get("body") or "").strip()
                    sender = str(msg.get("from") or "").strip()
                    msg_id = str(msg.get("id") or "").strip()
                    if text:
                        items.append({
                            "message_id": msg_id,
                            "from": sender,
                            "text": text,
                            "conversation_id": str(payload.get("conversation_id") or "").strip(),
                        })
        return items

    # Flat internal / mock format fallback
    conv_id = str(payload.get("conversation_id") or "").strip()
    text = str(payload.get("text") or "").strip()
    if conv_id or text:
        items.append({
            "message_id": str(payload.get("message_id") or payload.get("id") or "").strip(),
            "from": str(payload.get("from") or payload.get("recipient") or "").strip(),
            "text": text,
            "conversation_id": conv_id,
        })
    return items


@app.post("/api/webhooks/messaging")
async def messaging_webhook(request: Request):
    """Process inbound customer messages (Meta nested or flat mock format) and deliver AI replies."""
    raw_body = await request.body()
    provider = get_messaging_provider()
    sig = request.headers.get("X-Hub-Signature-256") or request.headers.get("X-Messaging-Signature") or ""
    if not provider.verify_webhook_signature(raw_body, sig):
        raise HTTPException(401, "Invalid messaging webhook signature")
    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise HTTPException(400, "Invalid JSON payload")
    if not isinstance(payload, dict):
        raise HTTPException(400, "Webhook payload must be a JSON object")

    inbound_items = _parse_whatsapp_inbound(payload)
    if not inbound_items:
        raise HTTPException(422, "No valid inbound text messages found")

    payload_hash = hashlib.sha256(raw_body).hexdigest()
    processed_results = []
    for idx, item in enumerate(inbound_items):
        conv_id = item["conversation_id"]
        text = item["text"]
        recipient = item["from"]
        if not text:
            continue
        msg_id = item["message_id"] or f"msg:{conv_id or recipient}:{idx}:{payload_hash[:16]}"
        if not store.record_webhook_event(msg_id, "messaging", "inbound_message", "received", payload_hash):
            processed_results.append({"ok": True, "duplicate": True, "message_id": msg_id})
            continue
        if not conv_id:
            # No conversation mapping available for nested Meta webhook without conversation_id.
            processed_results.append({"ok": True, "duplicate": False, "message_id": msg_id, "skipped": "unmapped_conversation"})
            continue
        conv = store.get_conversation(conv_id)
        if not conv:
            raise HTTPException(404, "Conversation not found")
        if conv["opted_out"]:
            processed_results.append({"ok": True, "skipped": "opted_out", "delivered": 0, "message_id": msg_id})
            continue
        replies = await process_message(conv_id, text)
        delivered = 0
        if recipient and not conv["human_takeover"]:
            for reply in replies:
                try:
                    provider.send_message(recipient, reply["text"], conv.get("language", "en"), idempotency_key=f"{msg_id}:{delivered}")
                    delivered += 1
                except Exception as exc:
                    log.warning("Outbound messaging failed provider=%s error_type=%s", provider.name, type(exc).__name__)
        processed_results.append({"ok": True, "duplicate": False, "reply_count": len(replies), "delivered": delivered, "provider": provider.name, "message_id": msg_id})

    if len(processed_results) == 1:
        return processed_results[0]
    return {"ok": True, "results": processed_results}


@app.post("/api/webhooks/voice/status")
async def voice_status_webhook(request: Request):
    """Receive signed call status callbacks with persistent idempotent deduplication."""
    raw_body = await request.body()
    provider = get_voice_provider()
    content_type = (request.headers.get("content-type") or "").lower()
    if "application/json" in content_type or raw_body.lstrip().startswith(b"{"):
        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise HTTPException(400, "Invalid JSON payload")
    else:
        form = await request.form()
        payload = {k: str(v) for k, v in form.items()}

    if provider.name == "twilio":
        from app.integrations.voice import TwilioVoiceProvider
        sig = request.headers.get("X-Twilio-Signature") or ""
        if not TwilioVoiceProvider.verify_twilio_signature(str(request.url), payload, sig):
            raise HTTPException(401, "Invalid Twilio webhook signature")
    else:
        sig = request.headers.get("X-Voice-Signature") or ""
        if not provider.verify_webhook_signature(raw_body, sig):
            raise HTTPException(401, "Invalid voice webhook signature")

    session_id = str(payload.get("session_id") or payload.get("CustomField") or "").strip()
    status = str(payload.get("status") or payload.get("CallStatus") or "").strip().lower()
    if not session_id or status not in TERMINAL_CALL_STATES + ("initiated", "ringing", "in_progress"):
        raise HTTPException(422, "Valid session_id and status are required")

    sessions = {row["id"]: row for row in store.list_voice_sessions()}
    session = sessions.get(session_id)
    if not session:
        raise HTTPException(404, "Voice session not found")

    duration = int(payload.get("duration_seconds") or payload.get("CallDuration") or 0)
    payload_hash = hashlib.sha256(raw_body).hexdigest()
    event_id = str(payload.get("event_id") or payload.get("id") or f"voice:{session_id}:{status}:{duration}")
    if not store.record_webhook_event(event_id, "voice", f"call_{status}", "received", payload_hash):
        return {"ok": True, "duplicate": True, "event_id": event_id}

    outcome = str(payload.get("outcome") or status)[:80]
    store.update_voice_session(session_id, status=status, outcome=outcome, duration_seconds=max(0, duration))
    conv = store.get_conversation(session["conversation_id"])
    if conv:
        store.add_timeline(conv["awb"], f"voice_call_{status}", {"conversation_id": conv["id"], "voice_session_id": session_id, "event_id": event_id})
    return {"ok": True, "duplicate": False, "session_id": session_id, "status": status, "event_id": event_id}


@app.post("/api/system/health/tms")
async def check_tms_health():
    try:
        await TMSClient().request("GET", "/v1/ndr", params={"status":"open", "page":1, "per_page":1})
        return {"tms": "connected"}
    except Exception as exc:
        return JSONResponse({"tms":"unavailable", "error_type":type(exc).__name__}, status_code=502)

@app.get("/api/shipments/{awb}/timeline")
def shipment_timeline(awb: str): return {"awb": awb, "events": store.get_timeline(awb)}


@app.get("/api/brands")
def brands():
    return store.list_brands()


@app.get("/api/evaluation")
def evaluation_results():
    from app.evaluation import evaluate_cases
    from app.agents.agent import detect_intent
    cases_path = Path(__file__).resolve().parents[1] / "evaluation" / "synthetic_cases.json"
    cases = json.loads(cases_path.read_text(encoding="utf-8"))
    result = evaluate_cases(cases, detect_intent, detect_language)
    result["source"] = "Synthetic representative cases; no official 300-conversation dataset exists in this repository."
    conv_results_path = Path(__file__).resolve().parents[1] / "evaluation" / "conversational_results.json"
    if conv_results_path.exists():
        result["conversational_suite_102"] = json.loads(conv_results_path.read_text(encoding="utf-8"))
    return result


@app.put("/api/brands/{brand_id}")
def update_brand(brand_id: str, body: BrandRequest, request: Request):
    if body.id != brand_id:
        raise HTTPException(422, "Brand id in path and body must match")
    config = body.model_dump(exclude={"id", "name", "enabled"})
    store.save_brand(body.id, body.name, body.enabled, config)
    store.add_audit_log(_operator_actor(request), "brand_updated", body.id, {"name": body.name, "enabled": body.enabled})
    return next(brand for brand in store.list_brands() if brand["id"] == body.id)


@app.post("/api/voice/consent")
def record_voice_consent(body: VoiceConsentRequest, request: Request):
    conv = store.get_conversation(body.conversation_id)
    if not conv:
        raise HTTPException(404, "Conversation not found")
    store.set_voice_consent(body.conversation_id, body.consented, body.source, body.dnd_status)
    store.add_audit_log(
        _operator_actor(request), "voice_consent_updated", body.conversation_id,
        {"consented": body.consented, "source": body.source, "dnd_status": body.dnd_status},
    )
    return store.get_voice_consent(body.conversation_id)


@app.get("/api/voice/consent/{conversation_id}")
def get_voice_consent_route(conversation_id: str):
    record = store.get_voice_consent(conversation_id)
    if not record:
        return {"conversation_id": conversation_id, "consented": 0, "dnd_status": "unknown", "source": None}
    return record


@app.get("/api/voice/sessions")
def voice_sessions():
    return store.list_voice_sessions()


@app.post("/api/voice/fallback/run")
def run_voice_fallback(body: VoiceFallbackRequest | None = None, x_operator_id: str | None = Header(default=None, alias="X-Operator-Id")):
    """Initiate outbound voice calls for unresolved, non-responsive NDR conversations.

    Defaults strictly to limit=1 (bulk=False) so manual/operator runs cannot accidentally
    trigger bulk sessions. Pass conversation_id to target a single conversation.
    """
    req = body or VoiceFallbackRequest()
    effective_limit = req.limit if req.bulk else 1
    timeout_mins = req.timeout_minutes if req.timeout_minutes is not None else VOICE_NO_RESPONSE_TIMEOUT_MINUTES
    now_utc = datetime.now(timezone.utc)
    provider = get_voice_provider(VOICE_PROVIDER)
    existing_sessions = store.list_voice_sessions()
    attempts_by_conv = Counter(row["conversation_id"] for row in existing_sessions)

    candidates = store.list_conversations()
    if req.conversation_id:
        candidates = [c for c in candidates if c["id"] == req.conversation_id]

    eligible = 0
    failed = 0
    triggered = []
    skipped = Counter()
    callback = req.callback_url or VOICE_STATUS_CALLBACK_URL or None

    for conv in candidates:
        cid = conv["id"]
        if conv["state"] not in ("started", "awaiting_slot", "awaiting_address", "open"):
            skipped["closed_or_resolved"] += 1
            continue
        if conv["opted_out"]:
            skipped["opted_out"] += 1
            continue
        if conv["human_takeover"]:
            skipped["human_takeover"] += 1
            continue
        msgs = store.get_messages(cid)
        if any(m["sender"] == "customer" for m in msgs):
            skipped["customer_replied"] += 1
            continue
        anchor_ts = _parse_iso_utc(msgs[-1]["created_at"] if msgs else conv["created_at"])
        if not anchor_ts or (now_utc - anchor_ts).total_seconds() < timeout_mins * 60:
            skipped["within_timeout"] += 1
            continue
        if attempts_by_conv[cid] >= VOICE_MAX_ATTEMPTS_PER_CONVERSATION:
            skipped["max_attempts"] += 1
            continue

        phone = (req.phone_numbers.get(cid) or "").strip()
        if provider.is_live:
            if not is_within_calling_window():
                skipped["outside_calling_window"] += 1
                continue
            digits = re.sub(r"\D", "", phone)
            if len(digits) < 10:
                skipped["missing_or_invalid_phone"] += 1
                continue
            consent = store.get_voice_consent(cid)
            if VOICE_REQUIRE_CONSENT and (not consent or not consent["consented"]):
                skipped["missing_consent"] += 1
                continue
            if VOICE_DND_CHECK_ENABLED and (not consent or consent["dnd_status"] != "clear"):
                skipped["dnd_not_clear"] += 1
                continue

        eligible += 1
        if len(triggered) >= effective_limit:
            skipped["limit_reached"] += 1
            continue

        idem_key = f"voice-fallback:{cid}"
        if not store.record_webhook_event(idem_key, "voice_fallback", "initiate", "claimed", hashlib.sha256(idem_key.encode()).hexdigest()):
            skipped["already_triggered"] += 1
            continue

        session_id = str(uuid.uuid4())
        try:
            call = provider.initiate_outbound(session_id, conv["language"], to_number=phone or None, callback_url=callback)
            status = call["status"]
        except Exception as exc:
            status = "failed"
            failed += 1
            log.warning("voice fallback failed conversation=%s error_type=%s", cid, type(exc).__name__)

        store.create_voice_session(session_id, cid, VOICE_PROVIDER, status)
        store.add_timeline(
            conv["awb"],
            "voice_session_started" if status != "failed" else "voice_session_failed",
            {"conversation_id": cid, "voice_session_id": session_id, "provider": VOICE_PROVIDER, "trigger": "no_response_fallback"},
        )
        attempts_by_conv[cid] += 1
        triggered.append({"conversation_id": cid, "session_id": session_id, "status": status, "live": provider.is_live})

    store.add_audit_log(
        _actor_from_header(x_operator_id), "voice_fallback_run", req.conversation_id,
        {
            "provider": VOICE_PROVIDER, "live": provider.is_live, "bulk": req.bulk, "limit": effective_limit,
            "eligible": eligible, "triggered_count": len(triggered), "failed_count": failed, "skipped": dict(skipped),
        },
    )
    return {
        "provider": VOICE_PROVIDER,
        "live": provider.is_live,
        "bulk": req.bulk,
        "limit": effective_limit,
        "conversation_id": req.conversation_id,
        "timeout_minutes": timeout_mins,
        "eligible": eligible,
        "skipped_count": sum(skipped.values()),
        "triggered_count": len(triggered),
        "failed_count": failed,
        "triggered": triggered,
        "skipped": dict(skipped),
    }


@app.post("/api/voice/sessions")
def voice_start(body: VoiceStartRequest, x_operator_id: str | None = Header(default=None, alias="X-Operator-Id")):
    conv = store.get_conversation(body.conversation_id)
    if not conv:
        raise HTTPException(404, "Conversation not found")
    if conv["opted_out"] or conv["state"] in ("resolved", "refused", "closed_abuse"):
        raise HTTPException(409, "This conversation is not eligible for a voice session")
    if conv["human_takeover"]:
        raise HTTPException(409, "A human operator currently owns this conversation")
    prior_attempts = sum(1 for row in store.list_voice_sessions() if row["conversation_id"] == conv["id"])
    if prior_attempts >= VOICE_MAX_ATTEMPTS_PER_CONVERSATION:
        raise HTTPException(409, "A voice session was already attempted for this conversation")
    if VOICE_PROVIDER != "mock":
        if not is_within_calling_window():
            raise HTTPException(409, "Outside permitted Asia/Kolkata calling window")
        consent = store.get_voice_consent(conv["id"])
        if VOICE_REQUIRE_CONSENT and (not consent or not consent["consented"]):
            raise HTTPException(409, "Valid customer voice consent record is required before placing a live call")
        if VOICE_DND_CHECK_ENABLED and (not consent or consent["dnd_status"] != "clear"):
            raise HTTPException(409, "DND eligibility is not verified clear; refusing live outbound call")
    session_id = str(uuid.uuid4())
    try:
        provider = get_voice_provider(VOICE_PROVIDER)
        call = provider.initiate_outbound(
            session_id,
            conv["language"],
            to_number=body.to_number,
            callback_url=body.callback_url,
        )
        status = call["status"]
    except Exception as exc:
        provider = None
        status = "failed"
        log.warning("voice start failed conversation=%s error_type=%s", conv["id"], type(exc).__name__)
    store.create_voice_session(session_id, conv["id"], VOICE_PROVIDER, status)
    store.add_timeline(conv["awb"], "voice_session_started" if status != "failed" else "voice_session_failed",
                       {"conversation_id": conv["id"], "voice_session_id": session_id, "provider": VOICE_PROVIDER})
    store.add_audit_log(_actor_from_header(x_operator_id), "voice_session_initiated", session_id, {"conversation_id": conv["id"], "provider": VOICE_PROVIDER, "status": status})
    greeting = store.get_messages(conv["id"])[-1]["text"] if store.get_messages(conv["id"]) else ""
    speech = provider.synthesize(greeting, conv["language"]) if provider else None
    return {"session_id": session_id, "status": status, "provider": VOICE_PROVIDER, "live": bool(provider and provider.is_live), "speech_preview": speech,
            "message": "Mock voice session only; no call was placed." if VOICE_PROVIDER == "mock" else ("Voice provider call initiated." if status != "failed" else "Voice call initiation failed.")}


@app.post("/api/voice/sessions/{session_id}/transcript")
async def voice_transcript(session_id: str, body: VoiceTranscriptRequest):
    sessions = {row["id"]: row for row in store.list_voice_sessions()}
    session = sessions.get(session_id)
    if not session:
        raise HTTPException(404, "Voice session not found")
    if session["status"] not in ("simulated_connected", "in_progress"):
        raise HTTPException(409, "Voice session is not active")
    provider = get_voice_provider(session["provider"])
    transcript = provider.transcribe(body.text, body.confidence)
    turns = json.loads(session["transcript_json"] or "[]")
    turns.append({"speaker": "customer", "text": transcript["text"], "confidence": transcript["confidence"], "created_at": store.now_iso()})
    conv = store.get_conversation(session["conversation_id"])
    if transcript["confidence"] < 0.7:
        store.update_conversation(conv["id"], state="needs_human", human_takeover=1)
        store.add_timeline(conv["awb"], "voice_low_confidence_handoff", {"conversation_id": conv["id"], "voice_session_id": session_id})
        reply = flow_text(conv.get("language", "en"), "voice_unclear")
        store.update_voice_session(session_id, status="needs_human", outcome="low_confidence", transcript_json=json.dumps(turns, ensure_ascii=False))
        store.add_message(conv["id"], "agent", reply)
        turns.append({"speaker":"agent", "text":reply, "created_at":store.now_iso()})
        return {"status":"needs_human", "messages":[{"text":reply}]}
    replies = await process_message(conv["id"], transcript["text"])
    turns.extend({"speaker":"agent", "text":row["text"], "created_at":store.now_iso()} for row in replies)
    store.update_voice_session(session_id, status="in_progress", transcript_json=json.dumps(turns, ensure_ascii=False))
    return {"status":"in_progress", "messages":replies}


@app.post("/api/voice/sessions/{session_id}/complete")
def voice_complete(session_id: str, body: VoiceCompleteRequest):
    sessions = {row["id"]: row for row in store.list_voice_sessions()}
    session = sessions.get(session_id)
    if not session:
        raise HTTPException(404, "Voice session not found")
    store.update_voice_session(session_id, status="completed", outcome=body.outcome, duration_seconds=body.duration_seconds)
    conv = store.get_conversation(session["conversation_id"])
    store.add_timeline(conv["awb"], "voice_session_completed", {"conversation_id": conv["id"], "voice_session_id": session_id, "outcome": body.outcome})
    return {"ok": True, "status": "completed"}
