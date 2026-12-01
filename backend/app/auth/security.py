"""
Password hashing (bcrypt) and access tokens (JWT, HS256).
"""

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

import bcrypt
import jwt

from app.auth.settings import JWT_ALGORITHM, jwt_expire_minutes, jwt_secret

# bcrypt only uses the first 72 bytes of a password; longer ones are refused instead
# of being silently truncated.
MAX_PASSWORD_BYTES = 72


class PasswordTooLongError(ValueError):
    pass


def _password_bytes(password: str) -> bytes:
    raw = password.encode("utf-8")
    if len(raw) > MAX_PASSWORD_BYTES:
        raise PasswordTooLongError(f"Passwords may be at most {MAX_PASSWORD_BYTES} bytes.")
    return raw


def hash_password(password: str) -> str:
    """bcrypt hash (random salt, cost 12) of ``password``."""
    if not password:
        raise ValueError("Password must not be empty.")
    return bcrypt.hashpw(_password_bytes(password), bcrypt.gensalt(rounds=12)).decode("ascii")


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(_password_bytes(password), password_hash.encode("ascii"))
    except (PasswordTooLongError, ValueError):
        return False


# Checked against when the username does not exist, so a login for an unknown user takes
# as long as one with a wrong password (no username probing by timing).
_DUMMY_HASH = bcrypt.hashpw(b"ibps-no-such-user", bcrypt.gensalt(rounds=12)).decode("ascii")


def burn_password_check(password: str) -> None:
    verify_password(password, _DUMMY_HASH)


def create_access_token(username: str, role: str, expires_minutes: Optional[int] = None) -> str:
    now = datetime.now(timezone.utc)
    minutes = expires_minutes if expires_minutes is not None else jwt_expire_minutes()
    claims = {"sub": username, "role": role, "iat": now, "exp": now + timedelta(minutes=minutes)}
    return jwt.encode(claims, jwt_secret(), algorithm=JWT_ALGORITHM)


def decode_access_token(token: str) -> Optional[Dict[str, Any]]:
    """The token's claims, or None if it is malformed, forged or expired."""
    try:
        claims = jwt.decode(
            token, jwt_secret(), algorithms=[JWT_ALGORITHM], options={"require": ["sub", "exp"]}
        )
    except jwt.PyJWTError:
        return None
    if not isinstance(claims.get("sub"), str) or not claims["sub"]:
        return None
    return claims
