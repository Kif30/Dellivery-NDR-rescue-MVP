"""Central application settings."""

import os
from pathlib import Path
from dotenv import load_dotenv

# Load the backend/.env file regardless of the terminal's working directory.
ENV_FILE = Path(__file__).resolve().parents[1] / ".env"
load_dotenv(ENV_FILE)

# TMS configuration
TMS_BASE_URL = os.getenv(
    "TMS_BASE_URL",
    "https://d2fx6o52qv8n2b.cloudfront.net"
).rstrip("/")
TMS_API_KEY = os.getenv("TMS_API_KEY", "")
FRONTEND_ORIGINS = [
    origin.strip().rstrip("/")
    for origin in os.getenv("FRONTEND_ORIGINS", "http://localhost:3000").split(",")
    if origin.strip()
]
FRONTEND_ORIGIN_REGEX = os.getenv("FRONTEND_ORIGIN_REGEX", "").strip() or None
API_ACCESS_TOKEN = os.getenv("API_ACCESS_TOKEN", "").strip()
EVALUATOR_ACCESS_TOKEN = os.getenv("EVALUATOR_ACCESS_TOKEN", "").strip()
EVALUATOR_SESSION_SECRET = os.getenv("EVALUATOR_SESSION_SECRET", "").strip()
EVALUATOR_SESSION_TTL_SECONDS = int(os.getenv("EVALUATOR_SESSION_TTL_SECONDS", "3600"))
EVALUATOR_RATE_LIMIT_PER_MINUTE = int(os.getenv("EVALUATOR_RATE_LIMIT_PER_MINUTE", "120"))
APP_ENV = os.getenv("APP_ENV", "development").lower()
TMS_WEBHOOK_SECRET = os.getenv("TMS_WEBHOOK_SECRET", "")
DATA_RETENTION_DAYS = int(os.getenv("DATA_RETENTION_DAYS", "0"))

# Messaging provider configuration
MESSAGING_PROVIDER = os.getenv("MESSAGING_PROVIDER", "mock").lower()
WHATSAPP_ACCESS_TOKEN = os.getenv("WHATSAPP_ACCESS_TOKEN", "")
WHATSAPP_PHONE_NUMBER_ID = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "")
WHATSAPP_WEBHOOK_VERIFY_TOKEN = os.getenv("WHATSAPP_WEBHOOK_VERIFY_TOKEN", "")
WHATSAPP_APP_SECRET = os.getenv("WHATSAPP_APP_SECRET", "")

# Voice configuration & compliance (Asia/Kolkata calling window)
VOICE_PROVIDER = os.getenv("VOICE_PROVIDER", "mock").lower()
VOICE_WEBHOOK_SECRET = os.getenv("VOICE_WEBHOOK_SECRET", "")
VOICE_CALL_WINDOW_START_HOUR = int(os.getenv("VOICE_CALL_WINDOW_START_HOUR", "9"))
VOICE_CALL_WINDOW_END_HOUR = int(os.getenv("VOICE_CALL_WINDOW_END_HOUR", "21"))
VOICE_REQUIRE_CONSENT = os.getenv("VOICE_REQUIRE_CONSENT", "true").lower() == "true"
VOICE_DND_CHECK_ENABLED = os.getenv("VOICE_DND_CHECK_ENABLED", "true").lower() == "true"
VOICE_MAX_ATTEMPTS_PER_CONVERSATION = int(os.getenv("VOICE_MAX_ATTEMPTS_PER_CONVERSATION", "1"))
VOICE_NO_RESPONSE_TIMEOUT_MINUTES = int(os.getenv("VOICE_NO_RESPONSE_TIMEOUT_MINUTES", "60"))
VOICE_STATUS_CALLBACK_URL = os.getenv("VOICE_STATUS_CALLBACK_URL", "")
TWILIO_ACCOUNT_SID = os.getenv("TWILIO_ACCOUNT_SID", "")
TWILIO_AUTH_TOKEN = os.getenv("TWILIO_AUTH_TOKEN", "")
TWILIO_FROM_NUMBER = os.getenv("TWILIO_FROM_NUMBER", "")
EXOTEL_API_KEY = os.getenv("EXOTEL_API_KEY", "")
EXOTEL_API_TOKEN = os.getenv("EXOTEL_API_TOKEN", "")
EXOTEL_SID = os.getenv("EXOTEL_SID", "")
EXOTEL_CALLER_ID = os.getenv("EXOTEL_CALLER_ID", "")

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./dellivery.db")
EVAL_ENABLED = os.getenv("EVAL_ENABLED", "false").lower() == "true"

# LLM configuration
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "groq").lower()
LLM_MODEL = os.getenv("LLM_MODEL", "openai/gpt-oss-120b")
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_BASE_URL = os.getenv(
    "GROQ_BASE_URL",
    "https://api.groq.com/openai/v1"
).rstrip("/")

COST_PER_RTO = float(os.getenv("COST_PER_RTO", "175"))
COD_FIRST_ATTEMPT_FAILURE_RATE = float(os.getenv("COD_FIRST_ATTEMPT_FAILURE_RATE", "0.18"))
MESSAGE_COST = float(os.getenv("MESSAGE_COST", "0"))
LLM_COST_PER_CONVERSATION = float(os.getenv("LLM_COST_PER_CONVERSATION", "0"))
OPERATIONAL_COST_PER_CONVERSATION = float(os.getenv("OPERATIONAL_COST_PER_CONVERSATION", "0"))
OPERATIONAL_COST_IS_ACTUAL = os.getenv("OPERATIONAL_COST_IS_ACTUAL", "false").lower() == "true"
