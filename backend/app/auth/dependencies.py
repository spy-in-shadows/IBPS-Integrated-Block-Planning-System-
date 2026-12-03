"""
FastAPI dependencies for login and roles.

- ``get_current_user``: the user behind the ``Authorization: Bearer <token>`` header,
  or None when there is no header. A bad, expired or unknown-user token is a 401.
- ``require_reader``: read endpoints. Anonymous is fine in public demo mode
  (``IBPS_PUBLIC_DEMO``, on by default); otherwise a VIEWER or PLANNER login is needed.
- ``require_planner``: every endpoint that changes data. 401 without a login,
  403 for a VIEWER.
- ``is_guest_request`` / ``require_planner_or_guest``: the few changes a guest (anonymous
  visitor in public demo mode, see ``app/auth/guest.py``) may make in their own guest
  workspace: generate plans, run what-if re-plans, reset to the demo fixture.
"""

from dataclasses import dataclass
from typing import Optional

from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer

from app.auth.security import decode_access_token
from app.auth.guest import GUEST_ACTOR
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


def _check_planner(user: Optional[User]) -> User:
    if user is None:
        raise _unauthorized("Log in as a planner to change data. Anonymous visitors can only view.")
    if user.role != Role.PLANNER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Only planners can change data; '{user.username}' is a {user.role.value}.",
        )
    return user


async def require_planner(user: Optional[User] = Depends(get_current_user)) -> User:
    return _check_planner(user)


async def is_guest_request(user: Optional[User] = Depends(get_current_user)) -> bool:
    """True for an anonymous visitor while public demo mode is on."""
    return user is None and public_demo_enabled()


@dataclass(frozen=True)
class Actor:
    """Who makes a change: a PLANNER, or a guest (``user`` None)."""

    user: Optional[User]
    guest: bool

    @property
    def name(self) -> str:
        """Name recorded in audit logs."""
        return GUEST_ACTOR if self.guest or self.user is None else self.user.name


async def require_planner_or_guest(
    guest: bool = Depends(is_guest_request),
    user: Optional[User] = Depends(get_current_user),
) -> Actor:
    """A PLANNER, or a guest in public demo mode. A VIEWER login stays read-only (403);
    with public demo mode off an anonymous visitor gets 401, as for every change."""
    if guest:
        return Actor(user=None, guest=True)
    return Actor(user=_check_planner(user), guest=False)
