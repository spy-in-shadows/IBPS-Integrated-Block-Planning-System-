"""
Login settings, all read from environment variables (nothing secret is hard-coded).

- ``IBPS_JWT_SECRET``: key that signs access tokens (HS256). Unset = a random key made
  at startup, so tokens stop working when the API restarts (fine locally; set it in
  production - render.yaml has Render generate one).
- ``IBPS_JWT_EXPIRE_MINUTES``: token lifetime, default 480 (one 8-hour shift).
- ``IBPS_PUBLIC_DEMO``: "1" (default) lets anonymous visitors use every read endpoint;
  "0" makes reads need a VIEWER or PLANNER login too. Changes always need PLANNER.
- ``IBPS_DEMO_PLANNER_USERNAME`` / ``IBPS_DEMO_PLANNER_PASSWORD`` (and optional
  ``IBPS_DEMO_PLANNER_NAME``): planner account created or updated at startup.
- ``IBPS_DEMO_VIEWER_USERNAME`` / ``IBPS_DEMO_VIEWER_PASSWORD`` (and optional
  ``IBPS_DEMO_VIEWER_NAME``): optional viewer account, same rules.
"""

import logging
import os
import secrets
import threading
from typing import Optional

logger = logging.getLogger("ibps.auth")

ENV_JWT_SECRET = "IBPS_JWT_SECRET"
ENV_JWT_EXPIRE_MINUTES = "IBPS_JWT_EXPIRE_MINUTES"
ENV_PUBLIC_DEMO = "IBPS_PUBLIC_DEMO"
ENV_DEMO_PLANNER_USERNAME = "IBPS_DEMO_PLANNER_USERNAME"
ENV_DEMO_PLANNER_PASSWORD = "IBPS_DEMO_PLANNER_PASSWORD"
ENV_DEMO_PLANNER_NAME = "IBPS_DEMO_PLANNER_NAME"
ENV_DEMO_VIEWER_USERNAME = "IBPS_DEMO_VIEWER_USERNAME"
ENV_DEMO_VIEWER_PASSWORD = "IBPS_DEMO_VIEWER_PASSWORD"
ENV_DEMO_VIEWER_NAME = "IBPS_DEMO_VIEWER_NAME"

DEFAULT_JWT_EXPIRE_MINUTES = 480
JWT_ALGORITHM = "HS256"
# HS256 keys shorter than this are easy to brute-force.
MIN_JWT_SECRET_LENGTH = 32

_FALSE = ("0", "false", "no", "off")

_generated_secret: Optional[str] = None
_secret_lock = threading.Lock()


def jwt_secret() -> str:
    """The token signing key: ``IBPS_JWT_SECRET``, or one random key per process."""
    global _generated_secret
    configured = os.getenv(ENV_JWT_SECRET, "").strip()
    if configured:
        if len(configured) < MIN_JWT_SECRET_LENGTH:
            raise ValueError(
                f"{ENV_JWT_SECRET} must be at least {MIN_JWT_SECRET_LENGTH} characters "
                "(generate one with: python -c \"import secrets; print(secrets.token_urlsafe(48))\")."
            )
        return configured
    with _secret_lock:
        if _generated_secret is None:
            _generated_secret = secrets.token_urlsafe(48)
            logger.warning(
                "%s is not set: using a random signing key, so logins end when the API restarts.",
                ENV_JWT_SECRET,
            )
        return _generated_secret


def jwt_expire_minutes() -> int:
    raw = os.getenv(ENV_JWT_EXPIRE_MINUTES, "").strip()
    if not raw:
        return DEFAULT_JWT_EXPIRE_MINUTES
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"Environment variable {ENV_JWT_EXPIRE_MINUTES}={raw!r} is not a valid int") from exc
    if value < 1:
        raise ValueError(f"Environment variable {ENV_JWT_EXPIRE_MINUTES} must be at least 1")
    return value


def public_demo_enabled() -> bool:
    """True when anonymous visitors may read (the default)."""
    return os.getenv(ENV_PUBLIC_DEMO, "1").strip().lower() not in _FALSE
