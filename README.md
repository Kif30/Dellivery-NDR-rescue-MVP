# Dellivery NDR Rescue

FastAPI-based NDR rescue MVP for the Dellivery TMS sandbox.

## Run backend (Python 3.11+)

```bash
cd backend
python -m venv .venv
# Windows PowerShell: .venv\\Scripts\\Activate.ps1
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env  # Windows; use cp on macOS/Linux
# Set EVAL_ENABLED=true in .env for the assessment hooks
python run.py
```

API docs: http://localhost:8000/docs
Health: http://localhost:8000/health

## Evaluation hooks

`POST /api/eval/conversations` with `{"awb":"...","tms_api_key":"..."}`

`POST /api/eval/conversations/{conversation_id}/messages` with `{"text":"..."}`

Both are disabled unless `EVAL_ENABLED=true`.

## Important limitations of this emergency MVP

- The agent uses a deterministic state machine, not an LLM. This keeps shipment actions auditable and predictable while allowing later addition of a masked LLM interpretation layer.
- TMS response shapes should be verified against the pilot sandbox and dataset before submission.
- Address correction and prepaid flows still need completion, including pincode serviceability checks and confirmed TMS write-back.
- Reminder scheduling and a polished frontend are not yet implemented.
- SQLite is suitable for a single-process demo only. Production requires PostgreSQL, encrypted secrets, proper authentication/RBAC, shared rate limiting and a durable job queue.

Never commit `.env` or customer data.
