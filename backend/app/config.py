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