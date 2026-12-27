# Dellivery NDR Rescue MVP — System Architecture

> **Source of truth:** This document reflects the actual implemented codebase in this repository — not an idealized or hypothetical target design. Mocked adapters, single-process constraints, and incomplete live integrations are documented explicitly.

---

## 1. System Overview

Dellivery NDR Rescue is a full-stack Non-Delivery Report (NDR) recovery application composed of a **Next.js** operations console, a **FastAPI** backend, a **SQLite** database, a **Groq** structured-output LLM integration, and a resilient client for the **Dellivery TMS** API.

```mermaid
flowchart LR
    Operator["Operations Team<br/>(Browser)"] --> Frontend["Next.js Console<br/>(Vercel)"]
    Frontend -->|"REST + Bearer Token<br/>CORS-protected"| Backend["FastAPI Backend<br/>(Render / Uvicorn)"]
    TMS["Dellivery TMS API<br/>(CloudFront)"] <-->|"Paced HTTP + Retries<br/>Idempotency-Key"| Backend
    Backend <-->|"Structured JSON NLU<br/>(PII-masked)"| Groq["Groq LLM API"]
    Backend <-->|"SQLite WAL/Lock<br/>(Local / Volume)"| DB[("SQLite<br/>dellivery.db")]
    Backend -.->|"Mock by default<br/>Adapter exists"| Msg["Messaging Provider<br/>(Mock / WhatsApp Cloud)"]
    Backend -.->|"Mock by default<br/>Adapters exist"| Voice["Voice Provider<br/>(Mock / Twilio / Exotel)"]
```

### Technology Stack

| Layer | Technology | Notes |
| --- | --- | --- |
| Frontend | Next.js 16 (Turbopack), React 19, TypeScript | Single-page operations console in `frontend/app/page.tsx` |
| Backend | Python 3.12.10, FastAPI 0.115.6, Uvicorn 0.34.0 | Pinned via `backend/.python-version` |
| HTTP Client | `httpx` 0.28.1 | Async TMS client, sync Groq/WhatsApp/Twilio/Exotel calls |
| Validation | Pydantic 2.10.4 (`pydantic-core` 2.27.2) | Strict request/response schemas |
| AI / NLU | Groq OpenAI-compatible Chat Completions API | `json_schema` strict structured output |
| Database | SQLite (Python stdlib `sqlite3`) | Single-process store with additive startup migrations |
| Tests | `pytest` (backend), Node `node --test` (frontend) | 112 backend tests + 4 frontend auth tests |

---

## 2. Project Directory Structure

```text
dellivery-ndr-rescue-mvp/
├── ARCHITECTURE.md                  # This document
├── README.md                        # Overview, setup, and test instructions
├── docs/
│   ├── discovery.md                 # M1 discovery note and pilot scope
│   └── voice-provider.md            # Voice adapter boundaries and compliance notes
├── backend/
│   ├── .python-version              # Pins Python 3.12.10 for Render builds
│   ├── .env.example                 # Environment variable template (no secrets)
│   ├── railway.json                 # Authoritative start & /health config
│   ├── requirements.txt             # Pinned Python dependencies
│   ├── run.py                       # Production/local Uvicorn entrypoint
│   ├── run_evaluation.py            # 23-case synthetic evaluation runner (JSON/CSV/MD)
│   ├── run_conversational_eval.py   # 102-case synthetic conversational NLU runner
│   ├── app/
│   │   ├── config.py                # Central env configuration
│   │   ├── evaluation.py            # Classification metrics & confusion matrix helpers
│   │   ├── main.py                  # FastAPI app, lifespan, middleware, all HTTP routes
│   │   ├── agents/
│   │   │   └── agent.py             # State machine, NLU orchestration, IST dates, address extraction
│   │   ├── db/
│   │   │   └── store.py             # SQLite connection, migrations, dedupe, sync_jobs, audit_logs
│   │   └── integrations/
│   │       ├── tms.py               # Paced TMS client, pagination, retries, idempotent writes
│   │       ├── llm.py               # Groq structured JSON NLU (`understand_message`)
│   │       ├── messaging.py         # MessagingProvider, Mock, WhatsAppCloudProvider
│   │       └── voice.py             # VoiceProvider, Mock, Twilio, Exotel + calling window
│   ├── evaluation/                  # Synthetic corpora & generated reports
│   └── tests/                       # 112 pytest tests
└── frontend/
    ├── auth.test.mjs                # 4 Node unit tests for `buildAuthHeaders`
    ├── package.json                 # Next.js scripts and dependencies
    └── app/
        ├── auth.ts                  # `buildAuthHeaders`, `sessionStorage` helpers
        ├── layout.tsx               # Root layout
        ├── page.tsx                 # Complete 11-section operations console
        └── style.css                # Enterprise SaaS design system CSS
```

---

## 3. Frontend Architecture (Next.js)

- **Location:** `frontend/app/page.tsx`, `frontend/app/auth.ts`, `frontend/app/style.css`.
- **API URL selection:** `const API = (process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000').replace(/\/+$/, '');` — inlined by Next.js at build time.
- **Single authenticated fetch helper (`api()`):**
  - Every HTTP request in the frontend flows through one `fetch()` call inside `api()`.
  - Reads the active token from `tokenRef.current || token || readStoredToken()` (`sessionStorage` key `dellivery_dashboard_token`) to prevent stale closures.
  - Uses `buildAuthHeaders()` to construct a plain `Record<string, string>` and attach `Authorization: Bearer <trimmed_token>`.
  - Emits boolean-only `console.debug('[auth] request', { path, method, hasToken, hasNonEmptyToken, hasAuthHeader })` diagnostics (never prints tokens).
  - On HTTP `401`, sets `authRequired = true` and pauses automatic background polling.
- **Dashboard sections (11):** Overview, NDR Shipments, Conversations, Human Takeover, Analytics, Financial Analytics, Evaluation, Brand Configuration, Voice Operations, System Health, Settings.
- **Performance controls:** `AbortController` request cancellation, monotonic `refreshSeqRef` response guard, debounced search (`180ms`), memoized filters/sorting/pagination (`20/page`), and scoped detail polling.

---

## 4. Backend Architecture (FastAPI)

- **Entrypoint:** `backend/run.py` validates `PORT` (`1–65535`, default `8080`), binds `0.0.0.0`, enables `reload` only when `APP_ENV` is `development`/`dev`/`local`, and enables `proxy_headers=True` with `forwarded_allow_ips="*"`.
- **Lifespan (`main.py`):**
  1. Logs `app_env` and `store.DB_PATH` (no secrets).
  2. Warns if `API_ACCESS_TOKEN` is missing outside dev/test.
  3. Runs `store.init_db()` (idempotent schema creation, additive migrations, `ndr_id` backfill, duplicate cleanup, indexes).
  4. Runs `store.recover_stale_sync_jobs()` to mark orphaned `running` sync jobs from a previous crashed/restarted process as `failed`.
- **Middleware order (outermost → innermost):**
  1. `CORSMiddleware` (registered **last** so Starlette wraps it **outermost**): handles `OPTIONS` preflight first and attaches CORS headers even on `401`/`503` responses. Uses `FRONTEND_ORIGINS` (trailing-slash stripped) and optional `FRONTEND_ORIGIN_REGEX`.
  2. `protect_operations`: skips `OPTIONS` and `/api/webhooks/*` (webhooks perform their own signature verification). Returns `503` if `APP_ENV` is outside `development`/`dev`/`local`/`test` and `API_ACCESS_TOKEN` is unset; returns `401` on bearer-token mismatch using `hmac.compare_digest`.

### Core API Endpoints

| Method | Path | Auth | Purpose |
| --- | --- | --- | --- |
| `GET` | `/health` | Public | Lightweight liveness check (`{"status": "ok"}`); no DB/TMS/LLM calls |
| `GET` | `/api/overview` | Bearer | Real SQLite KPIs, priority queue, activity feed, status breakdown, financial estimates (`preset=all\|today\|7d\|30d\|custom`) |
| `POST` | `/api/ndr/sync` | Bearer | Starts async background sync job, returns **HTTP `202`** + `job_id` |
| `GET` | `/api/ndr/sync/status` | Bearer | Latest sync job status (or `idle`) |
| `GET` | `/api/ndr/sync/status/{job_id}` | Bearer | Status, pages fetched, processed, saved, current page, errors, `new_awbs` |
| `POST` | `/api/conversations/start` | Bearer | Fetches single AWB from TMS and creates/returns deduplicated conversation |
| `GET` | `/api/conversations`, `/api/conversations/{id}` | Bearer | List conversations (newest NDR first) / detail with messages & timeline |
| `POST` | `/api/conversations/{id}/messages` | Bearer | Processes customer message (or records operator reply during takeover) |
| `POST` | `/api/conversations/{id}/simulate` | Bearer | Internal customer simulation (`409` if `human_takeover=1`) |
| `POST` | `/api/conversations/{id}/operator-reply` | Bearer | Operator reply (`409` unless `human_takeover=1`; logs `sender="operator"`) |
| `POST` | `/api/conversations/{id}/takeover` | Bearer | Pause (`true`) or resume (`false`) automated AI responses; audited |
| `GET` | `/api/shipments/{awb}/timeline` | Bearer | Full chronological event timeline for an AWB |
| `GET` | `/api/metrics`, `/api/analytics` | Bearer | Operational & estimated financial metrics with date/brand filters |
| `GET`, `PUT` | `/api/brands`, `/api/brands/{brand_id}` | Bearer | Per-brand languages, templates, tone, reattempt window, reminders |
| `GET` | `/api/evaluation` | Bearer | 23-case synthetic evaluation + 102-case suite summary (if generated) |
| `POST` | `/api/reminders/run` | Bearer | Atomically sends at most one localized reminder per eligible conversation |
| `GET`, `POST` | `/api/voice/sessions`, `/api/voice/fallback/run` | Bearer | Voice session listing/initiation and guarded no-response fallback (`limit=1` default) |
| `POST` | `/api/voice/consent` / `GET /api/voice/consent/{cid}` | Bearer | Persistent voice consent & DND status records |
| `POST` | `/api/voice/sessions/{id}/transcript`, `/complete` | Bearer | Process transcript (handoff if `< 0.7` confidence) / close session |
| `GET` | `/api/audit-logs`, `POST /api/admin/retention/run` | Bearer | Operator audit history & configurable closed-conversation purge |
| `GET` | `/api/system/health`, `POST /api/system/health/tms` | Bearer | Service diagnostics (no secrets) & explicit read-only TMS ping |
| `GET` | `/api/settings` | Bearer | Non-secret runtime configuration & financial assumptions |
| `POST` | `/api/webhooks/tms` | HMAC | Signed, idempotent inbound TMS webhook receiver |
| `GET`, `POST` | `/api/webhooks/messaging` | Verify / HMAC | Meta challenge verification & inbound message receiver |
| `POST` | `/api/webhooks/voice/status` | HMAC / Twilio SHA-1 | Idempotent call status callback receiver |

---

## 5. TMS Integration & Background NDR Synchronization

### Resilient Client (`backend/app/integrations/tms.py`)
- **Authentication:** Bearer `TMS_API_KEY` read solely from backend environment variables.
- **Rate Limiting:** Shared `asyncio.Lock` enforcing `>= 2.05s` spacing between outbound requests (~29 req/min per process, below the 30 req/min limit).
- **Retries & Backoff:** Up to 5 attempts on `429`, `5xx`, `httpx.TimeoutException`, and `httpx.NetworkError`. Honors numeric and HTTP-date `Retry-After` headers (capped at `30s`) and uses exponential backoff with jitter (`min(8.0, 0.5 * 2^attempt) + rand`).
- **Incremental Pagination:** `fetch_ndr_page(page, per_page=50)` returns `(items, next_page)`, supporting top-level `next_page`, nested `items`/`pagination`/`meta`, and `has_more` with a loop guard.

### Background NDR Sync Workflow (HTTP `202`)

Because sequential paced paging across 40+ pages exceeds browser (~12s) and proxy timeouts, `POST /api/ndr/sync` runs asynchronously inside the backend process:

```mermaid
sequenceDiagram
    participant UI as Next.js Dashboard
    participant API as FastAPI Backend
    participant DB as SQLite (sync_jobs / conversations)
    participant TMS as Dellivery TMS API

    UI->>API: POST /api/ndr/sync (Bearer token)
    API->>DB: get_active_sync_job()
    alt Job already running
        API-->>UI: 202 {job_id, status: "running", already_running: true}
    else No active job
        API->>DB: create_sync_job(job_id)
        API-->>UI: 202 {job_id, status: "running", already_running: false}
        loop Sequential pages (page = 1, 2, ...)
            API->>TMS: GET /v1/ndr?status=open&page=N&per_page=50
            TMS-->>API: Items + next_page (with 429/5xx retries)
            API->>DB: Persist new conversations immediately (dedupe by ndr_id)
            API->>DB: update_sync_job(pages_fetched, processed, saved, current_page)
        end
        API->>DB: update_sync_job(status: completed | completed_with_errors | failed)
    end
    loop Every 2 seconds
        UI->>API: GET /api/ndr/sync/status/{job_id}
        API-->>UI: Job progress JSON
    end
    UI->>API: Refresh conversations, metrics, brands, analytics, overview
```

- **Restart recovery:** On startup, `store.recover_stale_sync_jobs()` marks any orphaned `running` job from a Render restart as `failed` so subsequent syncs are never permanently blocked. Partial pages saved before the restart remain intact.

---

## 6. Database Schema & Storage Strategy

Implemented in `backend/app/db/store.py`. `DB_PATH` resolves from `DB_PATH` env var, then `DATABASE_URL` (`sqlite:///...`), defaulting to `dellivery.db`, and creates missing parent directories automatically.

| Table | Primary Key | Purpose |
| --- | --- | --- |
| `conversations` | `id` | NDR conversation state, `awb`, `ndr_id`, `language`, `reason`, `state`, `outcome_json`, `opted_out`, `human_takeover`, `reminder_sent`, `brand_id`, `ndr_created_at`, `customer_name`, `payment_mode`, `cod_amount`, `attempt_number` |
| `messages` | `id` (autoinc) | Conversation turns (`sender`: `customer`, `agent`, `operator`) |
| `timeline` | `id` (autoinc) | Chronological per-`awb` operational and TMS event audit trail |
| `writebacks` | `idempotency_key` | Stable payload SHA-256 hash, `status` (`pending` / `succeeded`), TMS response JSON |
| `brands` | `id` | Isolated per-brand config (languages, templates, tone, policy window, reminder delay) |
| `voice_sessions` | `id` | Outbound call/mock session status, duration, outcome, `transcript_json` |
| `voice_consent` | `conversation_id` | Recorded consent flag, source, `dnd_status` (`clear`/`blocked`/`unknown`) |
| `webhook_events` | `event_id` | Persistent deduplication for TMS, messaging, voice callbacks, and voice fallback claims |
| `audit_logs` | `id` (autoinc) | Operator action log (actor marked `unverified:<id>` without SSO/RBAC) |
| `sync_jobs` | `id` | Persistent background NDR sync progress, errors, and restart recovery |

### Key Indexes & Migrations
- **Partial unique index:** `idx_conversations_ndr_id_unique` on `conversations(ndr_id) WHERE ndr_id IS NOT NULL AND ndr_id != ''` (prevents duplicate NDR conversations while allowing genuinely distinct `ndr_id` events on the same `awb`).
- **Lookup indexes:** `awb`, `state`, `brand_id`, `(ndr_created_at, created_at)`, `messages(conversation_id, id)`, `timeline(awb, id)`, `timeline(event_type, created_at)`.
- **Safe in-place migrations:** `init_db()` adds missing columns (`brand_id`, `ndr_created_at`, `ndr_id`, shipment metadata), drops legacy `tms_api_key` + runs `VACUUM`, backfills `ndr_id` from `timeline`, and safely merges legacy duplicate conversations preserving messages and voice sessions.

---

## 7. AI Agent, Groq Integration & Multilingual Support

- **Files:** `backend/app/agents/agent.py`, `backend/app/integrations/llm.py`.
- **Languages:** English (`en`), Hindi (`hi`, Devanagari), Hinglish (`hinglish`), Tamil (`ta`).
- **Context-aware NLU (`understand_message`):** Sends the last 6 PII-masked turns + `current_state` + `pending` structured data to Groq with strict JSON schema validation (`validate_llm_result`).
  - Extracted fields: `intent` (including `human_handoff`, `confirm`, `reject`, `question`), `confidence`, `detected_language`, `date_text`, `slot`, `confirmation_status`, `address_line1`/`city`/`pincode`/`landmark`, `needs_clarification`, `missing_information`, `recommended_action`.
  - Low-confidence (`< 0.75`) or malformed responses never execute actions.
- **Deterministic authority:** The LLM **never** invokes TMS writes directly. Python validates:
  - `Asia/Kolkata` date window (default 0–3 days), Sunday prohibition, and `this` vs `next` weekday distinction (`extract_date_expression`).
  - Natural-language multilingual address extraction (`extract_address`) asking only for missing fields and never inventing values.
  - 6-digit pincode format and fail-closed `GET /v1/pincodes/{pincode}` serviceability check.
  - Negation and uncertainty guards (e.g., `"Don't change my address"`, `"maybe later"`).
  - Immediate deterministic `STOP` opt-out and `CUSTOMER_REQUESTED_HUMAN` escalation.

---

## 8. Customer Resolution & TMS Writeback Sequence

```mermaid
sequenceDiagram
    participant C as Customer / Simulator
    participant A as Agent (agent.py)
    participant L as Groq LLM (masked)
    participant M as Backend (main.py)
    participant DB as SQLite (writebacks / timeline)
    participant T as Dellivery TMS

    C->>M: Message (e.g. "Kal shaam ko bhej dena")
    M->>A: process_message(cid, text)
    A->>L: understand_message(masked_text, history, pending)
    L-->>A: Structured JSON {intent, date_text, slot, ...}
    A-->>M: Ask explicit confirmation (no TMS write yet)
    C->>M: "yes"
    M->>M: Validate payload + generate UUIDv5 Idempotency-Key
    M->>DB: Record writeback (status = "pending")
    M->>T: POST /v1/shipments/{awb}/{action} + Idempotency-Key
    alt TMS succeeds
        T-->>M: 200 JSON response
        M->>DB: Mark writeback "succeeded" + update state + timeline event
        M-->>C: Localized confirmation message
    else TMS fails / times out
        M->>DB: Keep writeback "pending", state = "needs_human", timeline = "writeback_failed"
        M-->>C: Safe non-confirmation message (never claims success)
    end
```

---

## 9. Operations Dashboard, Analytics & Human Takeover

- **Overview (`GET /api/overview`):** Single server-side aggregation supporting `all`, `today`, `7d`, `30d`, and `custom` date ranges in `Asia/Kolkata`. Counts a shipment as **verified rescued** only when `state == 'resolved'`, `outcome.type` ∈ `{reattempt, address, payment-mode}`, **and** a matching verified `timeline` event exists.
- **Financial metrics:** Strictly tagged as `ESTIMATE`, calculated from configurable env assumptions (`COST_PER_RTO`, `MESSAGE_COST`, `LLM_COST_PER_CONVERSATION`, `OPERATIONAL_COST_PER_CONVERSATION`).
- **Human takeover:** `human_takeover=1` blocks both automated AI responses and customer simulation (`409`), routes operator replies through `/operator-reply` (`sender="operator"`), and skips reminders. Returning control to AI requires explicit operator confirmation.
- **Customer-requested escalation:** Sets `state="needs_human"`, `human_takeover=1`, `outcome.escalation_reason="CUSTOMER_REQUESTED_HUMAN"`, logs `human_handoff_requested` in `timeline`, and performs **no** TMS writeback.

---

## 10. Security, PII Protection & Safety Controls

- **Backend-only secrets:** `TMS_API_KEY`, `GROQ_API_KEY`, and provider keys live only in backend env vars and are never returned to the frontend or logged.
- **Dashboard authentication:** `API_ACCESS_TOKEN` checked via `hmac.compare_digest`. Outside `development`/`dev`/`local`/`test`, missing `API_ACCESS_TOKEN` fails closed with HTTP `503`.
- **Webhook security:** `POST /api/webhooks/tms` fails closed in production when `TMS_WEBHOOK_SECRET` is unset. `TwilioVoiceProvider.verify_twilio_signature()` implements official HMAC-SHA1 + base64 over `URL + sorted params`. WhatsApp/Exotel use HMAC-SHA256.
- **PII masking:** `mask_pii()` redacts `+91`/10-digit Indian phone numbers, 6-digit pincodes, and emails before logs, timeline summaries, and LLM prompts.
- **Opt-out enforcement:** `STOP` persists `opted_out=1` (after TMS write success), halts future AI responses, skips reminders, skips inbound messaging replies, and blocks voice sessions.
- **Audit logging & retention:** Operator actions (`takeover_changed`, `operator_reply_sent`, `brand_updated`, `voice_consent_updated`, `voice_session_initiated`, `voice_fallback_run`, `retention_run`) write to `audit_logs` with actor explicitly prefixed `unverified:` (since authentication uses a shared token, not per-user SSO). `POST /api/admin/retention/run` deletes closed conversations older than `DATA_RETENTION_DAYS` when `> 0`.

---

## 11. Voice & Messaging Provider Adapters (Mock vs. Live)

| Integration | Default | Implemented Adapters | Real vs. Mock Status |
| --- | --- | --- | --- |
| Messaging (`messaging.py`) | `mock` | `MockMessagingProvider`, `WhatsAppCloudProvider` | **Mock by default.** Meta Cloud API outbound + nested `entry[].changes[].value.messages[]` inbound parsing exist and are unit-tested with mocked HTTP; live delivery requires Meta credentials and phone-to-conversation mapping. |
| Voice (`voice.py`) | `mock` | `MockVoiceProvider`, `TwilioVoiceProvider`, `ExotelVoiceProvider` | **Mock by default.** No live WebSocket audio streaming, real STT, or real TTS exists (`synthesize()` returns `audio_available: False`). Live outbound adapters are HTTP-mock tested only. |
| Voice Fallback (`/api/voice/fallback/run`) | Manual / Scheduler | Reuses configured `VoiceProvider` | Defaults strictly to `limit=1` (`bulk=false`) and accepts `conversation_id`. Enforces timeout, zero customer replies, opt-out, takeover, max attempts, persistent idempotency, IST calling window, `voice_consent`, and `dnd_status == "clear"`. |

---

## 12. Deployment Architecture (Vercel + Render)

- **Frontend (Vercel):** Set `NEXT_PUBLIC_API_URL=https://<render-service>.onrender.com` (no trailing slash). Redeploy after changing.
- **Backend (Render):**
  - Root Directory: `backend`
  - Python version: pinned to `3.12.10` via `backend/.python-version` (uses prebuilt `pydantic-core==2.27.2` wheels).
  - Start command: `python run.py` (reads `$PORT`, binds `0.0.0.0`, `reload=False` in production).
  - Healthcheck path: `/health`
  - Required env vars: `APP_ENV=production`, `API_ACCESS_TOKEN`, `FRONTEND_ORIGINS` (exact Vercel origin, or `FRONTEND_ORIGIN_REGEX` for preview URLs), `TMS_BASE_URL`, `TMS_API_KEY`, `GROQ_API_KEY`, `VOICE_PROVIDER=mock`, `MESSAGING_PROVIDER=mock`. Optional persistent SQLite volume: `DATABASE_URL=sqlite:////data/dellivery.db`.

---

## 13. Testing Architecture & Commands

```powershell
# Backend test suite (112 passing tests, from backend/)
..\.venv\Scripts\python.exe -m pytest -q

# Synthetic evaluation reports (from backend/)
..\.venv\Scripts\python.exe run_evaluation.py
..\.venv\Scripts\python.exe run_conversational_eval.py

# Frontend auth unit tests & production build (from frontend/)
node --test auth.test.mjs
npm run build
```

---

## 14. Current Limitations & Future Improvements

- **Single-process SQLite & in-memory background tasks:** `asyncio.create_task`, `_sync_lock`, and TMS rate-limit pacing live in-process. Multi-worker/multi-instance scaling requires PostgreSQL, Redis, and a dedicated job queue (e.g., Celery/RQ/Arq).
- **SQLite persistence on ephemeral containers:** Without a mounted persistent volume (`DATABASE_URL=sqlite:////data/dellivery.db`), container restarts reset local SQLite data.
- **Live voice audio & compliance:** No WebSocket bidirectional audio streaming, real multilingual STT/TTS, or live DND/NDNC registry API is integrated. Real commercial calling in India requires TRAI/DLT compliance.
- **Live WhatsApp mapping:** Nested Meta webhooks require a phone-number-to-conversation lookup table to auto-route inbound messages without `conversation_id`.
- **Shared bearer auth:** Uses a single `API_ACCESS_TOKEN` and unverified `X-Operator-Id` header rather than per-user SSO and RBAC.
- **Synthetic evaluation corpora:** No official 300-conversation dataset is present in the repository; evaluation uses clearly labelled synthetic 23-case and 102-case corpora.
