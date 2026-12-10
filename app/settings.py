"""Runtime settings, all overridable with environment variables (12-factor)."""
from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

DATABASE_URL = os.getenv("UT_DATABASE_URL", f"sqlite:///{BASE_DIR / 'ut.db'}")
INTEGRATIONS_DIR = Path(os.getenv("UT_INTEGRATIONS_DIR", BASE_DIR / "integrations")).resolve()

# Token required for the management API and UI (messages, integrations, resend).
# Leave empty only for local development.
ADMIN_TOKEN = os.getenv("UT_ADMIN_TOKEN", "")

# Truncate stored payloads above this size (bytes) to protect the DB.
MAX_STORED_PAYLOAD = int(os.getenv("UT_MAX_STORED_PAYLOAD", 5 * 1024 * 1024))
# Timeout for outbound HTTP calls (seconds)
HTTP_TIMEOUT = float(os.getenv("UT_HTTP_TIMEOUT", "30"))
# Retries for outbound delivery
DELIVERY_RETRIES = int(os.getenv("UT_DELIVERY_RETRIES", "2"))
