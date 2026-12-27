# Dellivery NDR Rescue

FastAPI and Next.js operations platform for delivery exceptions (NDR). It ingests NDRs from the Dellivery TMS (via polling sync and signed webhooks), guides customers through a multilingual context-aware AI conversation (English, Hindi, Hinglish, Tamil), validates critical payloads deterministically, writes confirmed actions back to the TMS idempotently, and provides a full operations console.

## Architecture

- `backend/app/main.py` — FastAPI API routes, webhooks, `GET /api/overview`, analytics, brands, voice orchestration, audit logs, retention, and health checks.
- `backend/app/agents/agent.py` — Multilingual conversation state machine, natural-language IST date/slot extraction, natural-language address extraction, confirmation/negation safeguards, and PII masking.
- `backend/app/integrations/tms.py` — Resilient TMS HTTP client (30 req/min shared pacing, `429 Retry-After`, exponential backoff, pagination, `register_webhook`, SHA-256 idempotent writes).
- `backend/app/integrations/llm.py` — Context-aware Groq structured JSON NLU (`understand_message`) with strict schema validation.
- `backend/app/integrations/messaging.py` — Provider-neutral messaging architecture (`MockMessagingProvider`, `WhatsAppCloudProvider`) with HMAC webhook verification.
- `backend/app/integrations/voice.py` — Provider-neutral voice adapters (`MockVoiceProvider`, `TwilioVoiceProvider`, `ExotelVoiceProvider`) with `Asia/Kolkata` calling-window checks, consent gating, and HMAC webhook verification.
- `backend/app/db/store.py` — SQLite persistence, safe additive migrations, `ndr_id` partial unique index, duplicate cleanup migration, `webhook_events`, `audit_logs`, and performance indexes.
- `backend/evaluation/` — Synthetic 23-case and 102-case evaluation corpora (JSON, CSV, Markdown reports). Clearly labelled **synthetic** (official 300-conversation dataset is not included).
- `frontend/app/` — Next.js 15 enterprise operations console with 11 sections, collapsible sidebar, Overview command centre, shipment table, conversation/simulation/takeover workspace, transcript viewer modal, evaluation, brands, voice, health, and settings.

See [docs/discovery.md](docs/discovery.md) and [docs/voice-provider.md](docs/voice-provider.md).

## Quick Start

### Backend (PowerShell, from `backend/`)
```powershell
..\.venv\Scripts\python.exe run.py
```
API listens on `http://localhost:8000` (OpenAPI docs at `/docs`, liveness at `/health`).

### Frontend (PowerShell, from `frontend/`)
```powershell
npm run dev
```
Open `http://localhost:3000`.

## Key Environment Variables (Names Only)

Configure in `backend/.env` (never commit secrets):
- **Core / Security:** `APP_ENV`, `API_ACCESS_TOKEN` (required outside `development`/`dev`/`local`/`test`), `FRONTEND_ORIGINS`, `DATABASE_URL`, `DATA_RETENTION_DAYS`, `EVAL_ENABLED`
- **TMS:** `TMS_BASE_URL`, `TMS_API_KEY`, `TMS_WEBHOOK_SECRET`
- **LLM:** `LLM_PROVIDER`, `LLM_MODEL`, `GROQ_API_KEY`, `GROQ_BASE_URL`
- **Financial Assumptions:** `COST_PER_RTO`, `COD_FIRST_ATTEMPT_FAILURE_RATE`, `MESSAGE_COST`, `LLM_COST_PER_CONVERSATION`, `OPERATIONAL_COST_PER_CONVERSATION`, `OPERATIONAL_COST_IS_ACTUAL`
- **Messaging:** `MESSAGING_PROVIDER` (`mock` | `whatsapp_cloud`), `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_WEBHOOK_VERIFY_TOKEN`, `WHATSAPP_APP_SECRET`
- **Voice & Compliance:** `VOICE_PROVIDER` (`mock` | `twilio` | `exotel`), `VOICE_WEBHOOK_SECRET`, `VOICE_CALL_WINDOW_START_HOUR`, `VOICE_CALL_WINDOW_END_HOUR`, `VOICE_REQUIRE_CONSENT`, `VOICE_DND_CHECK_ENABLED`, `VOICE_MAX_ATTEMPTS_PER_CONVERSATION`, `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_FROM_NUMBER`, `EXOTEL_API_KEY`, `EXOTEL_API_TOKEN`, `EXOTEL_SID`, `EXOTEL_CALLER_ID`

## Tests & Evaluation

```powershell
# Backend tests (from backend/)
..\.venv\Scripts\python.exe -m pytest -q

# Synthetic 23-case report (JSON, CSV, Markdown)
..\.venv\Scripts\python.exe run_evaluation.py

# Synthetic 102-case conversational NLU report
..\.venv\Scripts\python.exe run_conversational_eval.py

# Frontend production build (from frontend/)
npm run build
```

## Real vs. Mocked Status

- **Real:** FastAPI API, SQLite persistence & migrations, `ndr_id` deduplication, TMS polling sync + idempotent writes, Groq context-aware NLU, IST date/slot & natural-language address engines, reminder claiming, human takeover mutual exclusion, Next.js dashboard, HMAC webhook endpoints (`/api/webhooks/tms`, `/api/webhooks/messaging`, `/api/webhooks/voice/status`), audit logging, and retention purge.
- **Mocked / Requires External Credentials:** Live WhatsApp Cloud delivery (requires Meta credentials), live telephony/STT/TTS via Twilio or Exotel (requires provider credentials, TRAI/DLT/DND compliance, and customer consent records), and official 300-conversation evaluation dataset (synthetic corpora used instead).
- **Single-process pilot limitation:** SQLite and in-memory rate-limit/sync locks are designed for a single worker process; multi-instance production deployments should use PostgreSQL and a shared queue/rate limiter.
