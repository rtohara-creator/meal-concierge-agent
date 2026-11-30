"""Runtime configuration: model routing and secure secret loading.

No API keys are hardcoded. Gemini is called through Vertex AI using
Application Default Credentials (ADC). Any other secret is read from Google
Cloud Secret Manager at runtime.
"""

from __future__ import annotations

import functools
import os

# --- Strategic model routing -------------------------------------------------
# FAST model: routing, extraction, list building, guardrail checks.
# REASONING model: multi-step planning and self-evaluation.
FAST_MODEL = os.getenv("FAST_MODEL", "gemini-2.5-flash")
REASONING_MODEL = os.getenv("REASONING_MODEL", "gemini-2.5-pro")

# --- Persistence -------------------------------------------------------------
# Local default is SQLite; in production point this at Cloud SQL (Postgres).
SESSION_DB_URL = os.getenv("SESSION_DB_URL", "sqlite+aiosqlite:///./sessions.db")
AGENT_ENGINE_ID = os.getenv("AGENT_ENGINE_ID", "")  # Enables Vertex AI Memory Bank.
GOOGLE_CLOUD_PROJECT = os.getenv("GOOGLE_CLOUD_PROJECT", "")
GOOGLE_CLOUD_LOCATION = os.getenv("GOOGLE_CLOUD_LOCATION", "us-central1")


@functools.lru_cache(maxsize=None)
def get_secret(secret_id: str, version: str = "latest") -> str:
  """Fetches a secret value from Google Cloud Secret Manager.

  Args:
    secret_id: Secret name, for example "session-db-password".
    version: Secret version. Defaults to "latest".

  Returns:
    The decoded secret payload.
  """
  from google.cloud import secretmanager

  client = secretmanager.SecretManagerServiceClient()
  name = f"projects/{GOOGLE_CLOUD_PROJECT}/secrets/{secret_id}/versions/{version}"
  return client.access_secret_version(name=name).payload.data.decode("utf-8")


def resolve_session_db_url() -> str:
  """Builds the session DB URL, injecting the DB password from Secret Manager.

  If SESSION_DB_URL contains the placeholder "{DB_PASSWORD}", the password is
  read from the "session-db-password" secret. Otherwise the URL is used as is
  (for example local SQLite, which needs no secret).
  """
  if "{DB_PASSWORD}" in SESSION_DB_URL:
    return SESSION_DB_URL.replace("{DB_PASSWORD}", get_secret("session-db-password"))
  return SESSION_DB_URL
