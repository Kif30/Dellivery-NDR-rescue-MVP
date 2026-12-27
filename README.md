# Dellivery NDR Rescue

**An AI-powered Non-Delivery Report (NDR) resolution system designed to reduce Return to Origin (RTO) shipments through intelligent, multilingual customer conversations.**

## Overview

Failed delivery attempts create additional operational costs, increase delivery delays, and contribute to Return to Origin (RTO) shipments.

Dellivery NDR Rescue addresses this problem using an AI-powered conversational agent that communicates with customers, understands delivery-related issues, collects the necessary information, and coordinates delivery resolutions through a Transport Management System (TMS).

The application also provides an operations dashboard where teams can monitor shipments, review customer conversations, and take over cases requiring human intervention.

## Key Features

### AI-powered customer conversations
- Understands customer intent using an LLM.
- Supports English, Hindi, Hinglish, and Tamil.
- Handles delivery-related queries and reason-specific NDR workflows.
- Extracts structured information from customer messages.
- Requests customer confirmation before operational actions.
- Supports customer-requested human assistance.

### NDR resolution
- Delivery reattempt scheduling.
- Address correction.
- Prepaid payment-mode conversion.
- Customer refusal and RTO workflows.
- Customer opt-out handling.

### TMS integration
- Retrieves NDR and shipment information.
- Performs shipment updates through TMS APIs.
- Supports pagination and retry handling.
- Uses idempotency to prevent duplicate write operations.
- Maintains shipment and conversation timelines.

### Operations dashboard
- NDR shipment monitoring.
- Shipment search and filtering.
- Conversation history and status.
- Human takeover functionality.
- Operational metrics and monitoring.
- Voice fallback session monitoring.

### Safety and reliability
- PII masking.
- Explicit customer confirmation before operational actions.
- STOP opt-out handling.
- Human escalation.
- Idempotent write operations.
- API authentication and audit logging.

### Voice fallback
- Identifies eligible unanswered conversations.
- Supports configurable no-response timeouts.
- Checks consent, DND status, calling windows, and attempt limits.
- Includes provider adapters for Twilio and Exotel.
- Includes a mock provider for testing.

**Note:** Voice and messaging integrations use mock providers by default. Live customer communication requires the corresponding provider credentials and compliance configuration.

## Architecture

```text
                TMS / NDR Events
                       |
                       v
              FastAPI Backend
                       |
              NDR Orchestrator
                       |
             AI Conversation Agent
                       |
             Intent & Slot Extraction
                       |
              Customer Confirmation
                       |
                TMS Integration
                       |
                TMS Writeback
                       |
             Conversation Timeline
                       |
                       v
              Operations Dashboard
```

Customer communication providers can be connected through the messaging and voice integration layers.

## Technology Stack

| Component | Technology |
|---|---|
| Frontend | Next.js |
| Backend | Python, FastAPI |
| AI / LLM | Groq API |
| Database | SQLite |
| API Integration | REST APIs |
| Testing | Pytest |
| Frontend Build | Next.js |
| Version Control | Git, GitHub |

## Project Structure

```text
dellivery-ndr-rescue-mvp/
│
├── backend/
│   ├── app/
│   ├── tests/
│   ├── run.py
│   └── requirements.txt
│
├── frontend/
│   ├── app/
│   ├── components/
│   ├── public/
│   └── package.json
│
├── .venv/
├── .gitignore
└── README.md
```

*The structure above is a high-level overview; individual files and modules may vary.*

## Getting Started

### Prerequisites

- Python 3.11 or compatible version.
- Node.js and npm.
- Git.
- TMS sandbox API credentials.
- Groq API key.

### 1. Clone the repository

```bash
git clone https://github.com/Kif30/Dellivery-NDR-rescue-mvp.git

cd Dellivery-NDR-rescue-mvp
```

### 2. Set up the backend

Create a virtual environment:

```bash
python -m venv .venv
```

Activate it on Windows:

```powershell
.venv\Scripts\Activate.ps1
```

Install dependencies:

```bash
cd backend

pip install -r requirements.txt
```

Create a `.env` file in the backend directory and configure the required environment variables:

```env
TMS_API_KEY=your_tms_api_key
GROQ_API_KEY=your_groq_api_key
```

Add the other configuration values required by your environment, including authentication, provider, and webhook settings.

Start the backend:

```bash
python run.py
```

Backend API documentation:

http://localhost:8000/docs

### Deploy the backend to Railway

Create a Railway service from this repository on branch `updt2` (switch to
`main` after merging), with the root directory set to `/backend`. Attach a
Volume to the backend service and set its mount path to `/data`. Railway should
use Python and install `requirements.txt`; set this start command:

```bash
uvicorn app.main:app --host 0.0.0.0 --port $PORT
```

Set these Railway service variables (replace placeholders with real values):

```env
APP_ENV=production
API_ACCESS_TOKEN=<generate-a-long-random-secret>
FRONTEND_ORIGINS=https://dellivery-ndr-rescue-mvp-f2tx.vercel.app
DATABASE_PATH=/data/dellivery.db
TMS_BASE_URL=https://d2fx6o52qv8n2b.cloudfront.net
TMS_API_KEY=<your-tms-api-key>
GROQ_API_KEY=<your-groq-api-key>
LLM_PROVIDER=groq
LLM_MODEL=openai/gpt-oss-120b
EVAL_ENABLED=false
MESSAGING_PROVIDER=mock
VOICE_PROVIDER=mock
```

`DATABASE_PATH` is optional if Railway supplies `RAILWAY_VOLUME_MOUNT_PATH`;
the backend then stores `dellivery.db` under that mount automatically. The
Volume must be mounted before deploy. Keep the service to one replica when
using SQLite. Existing data in the old `dellivery.db` is not moved
automatically; copy it to the Volume before switching paths if it must be kept.

### Deploy the frontend to Vercel

Configure the Vercel project to use the `/frontend` root directory, the Next.js
framework preset, and branch `updt2` until it is merged. Set this environment
variable for Production (and Preview if needed), then redeploy:

```env
NEXT_PUBLIC_API_URL=https://dellivery-ndr-rescue-mvp-production.up.railway.app
```

Do not put `API_ACCESS_TOKEN` in a `NEXT_PUBLIC_` variable. Enter the Railway
token in the dashboard's access-token field. `/health` is a public connectivity
check; the API is served under `/api/...`.

### 3. Set up the frontend

Open another terminal:

```bash
cd frontend

npm install

npm run dev
```

Open the application:

http://localhost:3000

## Running Tests

From the backend directory:

```bash
python -m pytest -q
```

The current backend test suite has **106 passing tests**.

Build the frontend for production:

```bash
npm run build
```

## Evaluation and API Testing

The backend exposes evaluation endpoints for testing customer conversations.

Start an NDR conversation:

```http
POST /api/eval/conversations
```

Example request:

```json
{
  "awb": "YOUR_AWB_NUMBER",
  "tms_api_key": "YOUR_TMS_API_KEY"
}
```

Send a customer message:

```http
POST /api/eval/conversations/{conversation_id}/messages
```

Example request:

```json
{
  "text": "Please reschedule my delivery for tomorrow evening."
}
```

These endpoints support testing the conversation workflow and agent responses.

## Design Decisions

**1. Confirmation before execution**

The agent should not directly execute an operational action based only on an interpreted customer message. It collects the required information, validates it, and obtains confirmation.

**2. Separation of AI and business logic**

The LLM handles natural-language understanding, while the backend controls validation, business rules, and TMS operations.

**3. Idempotent operations**

Idempotency keys and event deduplication help prevent duplicate actions during retries or repeated event processing.

**4. Human-in-the-loop**

Cases requiring human judgement can be transferred to the operations team.

**5. Provider abstraction**

Messaging and voice providers are separated from the core conversation workflow, allowing external integrations to be configured independently.

## Current Limitations

- Live WhatsApp messaging requires external provider configuration.
- Live voice calling requires Twilio or Exotel credentials and compliance setup.
- Mock providers are used for local integration testing.
- Production deployment would require further security hardening, operational monitoring, and scaling validation.
- Real-world performance must be evaluated through a controlled pilot using actual delivery outcomes.

## Future Improvements

- Complete live WhatsApp integration.
- Enable production voice communication.
- Improve agent evaluation using real customer conversation datasets.
- Introduce advanced analytics for shipment recovery.
- Add stronger role-based access control.
- Expand operational monitoring and scalability.

## Project Objective

The objective is to demonstrate how AI-powered customer communication can help logistics operations resolve failed delivery attempts, improve customer experience, reduce manual intervention, and ultimately minimise RTO shipments.

---

**Built as an AI-powered NDR Rescue MVP.**