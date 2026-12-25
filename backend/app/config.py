"""Central application settings."""
import os

TMS_BASE_URL = os.getenv("TMS_BASE_URL", "https://d2fx6o52qv8n2b.cloudfront.net").rstrip("/")
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./dellivery.db")
EVAL_ENABLED = os.getenv("EVAL_ENABLED", "false").lower() == "true"
