"""
FastAPI dependencies for login and roles.

- ``get_current_user``: the user behind the ``Authorization: Bearer <token>`` header,
  or None when there is no header. A bad, expired or unknown-user token is a 401.
- ``require_reader``: read endpoints. Anonymous is fine in public demo mode
  (``IBPS_PUBLIC_DEMO``, on by default); otherwise a VIEWER or PLANNER login is needed.
- ``require_planner``: every endpoint that changes data. 401 without a login,
  403 for a VIEWER.
"""

from typing import Optional

from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer

from app.auth.security import decode_access_token
from app.auth.settings import public_demo_enabled
from app.auth.users import Role, User, get_user

TOKEN_URL = "/api/auth/token"

# auto_error=False: a missing header is not an error here (public demo reads).
oauth2_scheme = OAuth2PasswordBearer(tokenUrl=TOKEN_URL, auto_error=False)

_BEARER = {"WWW-Authenticate": "Bearer"}


def _unauthorized(message: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=message, headers=_BEARER)


async def get_current_user(token: Optional[str] = Depends(oauth2_scheme)) -> Optional[User]:
    if not token:
        return None
    claims = decode_access_token(token)
    if claims is None:
        raise _unauthorized("Your login is invalid or has expired. Please log in again.")
    # The role comes from the database, not the token, so a role change or a removed
    # account takes effect immediately.
    user = get_user(claims["sub"])
    if user is None:
        raise _unauthorized("This account no longer exists. Please log in again.")
    return user


async def require_reader(user: Optional[User] = Depends(get_current_user)) -> Optional[User]:
    if user is None and not public_demo_enabled():
        raise _unauthorized("Log in to view IBPS data (public demo mode is off).")
    return user


async def require_planner(user: Optional[User] = Depends(get_current_user)) -> User:
    if user is None:
        raise _unauthorized("Log in as a planner to change data. Anonymous visitors can only view.")
    if user.role != Role.PLANNER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Only planners can change data; '{user.username}' is a {user.role.value}.",
        )
    return user
