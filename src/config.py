"""Central configuration loaded from environment variables.

On Lambda:    env vars are injected by CDK (from .env at deploy time).
              AWS credentials come from the execution role — no keys needed.
Locally:      load_dotenv() reads .env. Explicit AWS keys are used by boto3.
"""

from __future__ import annotations

import os

from dotenv import load_dotenv

# load_dotenv() is a no-op on Lambda (no .env file present); safe to always call.
load_dotenv()


def _require(key: str) -> str:
    value = os.getenv(key)
    if not value:
        raise EnvironmentError(
            f"Required environment variable '{key}' is not set. See .env.example."
        )
    return value


# ── Reddit ────────────────────────────────────────────────────────────────────
# Credentials are only needed for posting comments (WRITE operations).
# Feed reading uses Reddit's public JSON API and requires no credentials.
REDDIT_CLIENT_ID = os.getenv("REDDIT_CLIENT_ID", "")
REDDIT_CLIENT_SECRET = os.getenv("REDDIT_CLIENT_SECRET", "")
REDDIT_USERNAME = os.getenv("REDDIT_USERNAME", "")
REDDIT_PASSWORD = os.getenv("REDDIT_PASSWORD", "")
REDDIT_USER_AGENT = os.getenv("REDDIT_USER_AGENT", "NewriseMarketingBot/1.0")

_raw_subreddits = os.getenv(
    "REDDIT_SUBREDDITS",
    "startups,SaaS,Entrepreneur,indiehackers,EntrepreneurRideAlong,microsaas,SmallBusiness",
)
REDDIT_SUBREDDITS: list[str] = [
    s.strip() for s in _raw_subreddits.split(",") if s.strip()
]

# ── AWS Bedrock ───────────────────────────────────────────────────────────────
# On Lambda these are intentionally absent — boto3 uses the execution role.
# Locally they are read from .env so boto3 can authenticate without a profile.
AWS_ACCESS_KEY_ID = os.getenv("AWS_ACCESS_KEY_ID", "")
AWS_SECRET_ACCESS_KEY = os.getenv("AWS_SECRET_ACCESS_KEY", "")
# AWS_REGION is injected automatically by the Lambda runtime; falls back for local dev.
AWS_REGION = os.getenv("AWS_REGION", "us-east-1")
BEDROCK_MODEL_ID = os.getenv(
    "BEDROCK_MODEL_ID", "anthropic.claude-3-5-haiku-20241022-v1:0"
)

# ── App Details ───────────────────────────────────────────────────────────────
APP_NAME = os.getenv("APP_NAME", "Newrise")
APP_DESCRIPTION = _require("APP_DESCRIPTION")
APP_URL = os.getenv("APP_URL", "")
APP_TARGET_AUDIENCE = os.getenv("APP_TARGET_AUDIENCE", "startups and founders")

# ── Twilio WhatsApp ───────────────────────────────────────────────────────────
TWILIO_ACCOUNT_SID = _require("TWILIO_ACCOUNT_SID")
TWILIO_AUTH_TOKEN = _require("TWILIO_AUTH_TOKEN")
TWILIO_WHATSAPP_FROM = _require("TWILIO_WHATSAPP_FROM")
TWILIO_WHATSAPP_TO = _require("TWILIO_WHATSAPP_TO")

# ── Webhook Server (local dev only) ──────────────────────────────────────────
WEBHOOK_HOST = os.getenv("WEBHOOK_HOST", "0.0.0.0")
WEBHOOK_PORT = int(os.getenv("WEBHOOK_PORT", "8000"))

# ── Scan Settings ─────────────────────────────────────────────────────────────
SCAN_LIMIT = int(os.getenv("SCAN_LIMIT", "50"))
MIN_WORTHY_SCORE = int(os.getenv("MIN_WORTHY_SCORE", "6"))

# ── Database (local dev only — Lambda uses DynamoDB) ─────────────────────────
DB_PATH = os.path.join(
    os.path.dirname(os.path.dirname(__file__)), "data", "marketing.db"
)
