"""
Database settings.

``DATABASE_URL`` picks the database. Unset means a local SQLite file (``ibps.db`` at
the repository root). In production point it at PostgreSQL (Render Postgres, Neon, or
the ``db`` service in docker-compose.yml).

Hosted providers hand out ``postgres://...`` or ``postgresql://...`` URLs. SQLAlchemy
needs to be told which driver to use, so both are rewritten to
``postgresql+psycopg://...`` (psycopg 3, installed from requirements.txt).
"""

import os
from pathlib import Path

ENV_DATABASE_URL = "DATABASE_URL"
# "0"/"false"/"no" turns off running Alembic migrations when the API first touches the DB.
ENV_DB_AUTO_MIGRATE = "IBPS_DB_AUTO_MIGRATE"
# Workspaces untouched for this many days are deleted from the DB at startup (0 = keep forever).
ENV_WORKSPACE_RETENTION_DAYS = "IBPS_WORKSPACE_RETENTION_DAYS"
DEFAULT_WORKSPACE_RETENTION_DAYS = 30

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_SQLITE_PATH = REPO_ROOT / "ibps.db"


def normalize_database_url(url: str) -> str:
    """Give bare PostgreSQL URLs the psycopg 3 driver; leave everything else alone."""
    url = url.strip()
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


def database_url() -> str:
    """The SQLAlchemy URL to use, read from ``DATABASE_URL`` each call."""
    raw = os.getenv(ENV_DATABASE_URL, "")
    if not raw.strip():
        return f"sqlite:///{DEFAULT_SQLITE_PATH}"
    return normalize_database_url(raw)


def auto_migrate_enabled() -> bool:
    return os.getenv(ENV_DB_AUTO_MIGRATE, "1").strip().lower() not in ("0", "false", "no", "off")


def workspace_retention_days() -> int:
    raw = os.getenv(ENV_WORKSPACE_RETENTION_DAYS, "").strip()
    if not raw:
        return DEFAULT_WORKSPACE_RETENTION_DAYS
    try:
        return max(0, int(raw))
    except ValueError as exc:
        raise ValueError(f"Environment variable {ENV_WORKSPACE_RETENTION_DAYS}={raw!r} is not a valid int") from exc
