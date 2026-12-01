"""
User accounts, stored in the ``users`` table of the same database as the workspaces.

Accounts are created from environment variables at startup (``seed_demo_users``);
there is no sign-up endpoint.
"""

import logging
import os
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Optional

from app.auth.security import burn_password_check, hash_password, verify_password
from app.auth.settings import (
    ENV_DEMO_PLANNER_NAME,
    ENV_DEMO_PLANNER_PASSWORD,
    ENV_DEMO_PLANNER_USERNAME,
    ENV_DEMO_VIEWER_NAME,
    ENV_DEMO_VIEWER_PASSWORD,
    ENV_DEMO_VIEWER_USERNAME,
)
from app.db.models import UserRow
from app.db.store import WorkspaceStore, get_store

logger = logging.getLogger("ibps.auth")

MAX_USERNAME_LENGTH = 80


class Role(str, Enum):
    PLANNER = "PLANNER"  # may change data: upload, reset, optimise, pin/move/approve, what-if
    VIEWER = "VIEWER"  # read-only


@dataclass(frozen=True)
class User:
    username: str
    role: Role
    display_name: Optional[str] = None

    @property
    def name(self) -> str:
        """Name recorded in audit logs and as ``approved_by``."""
        return self.display_name or self.username

    @property
    def is_planner(self) -> bool:
        return self.role == Role.PLANNER


def _to_user(row: UserRow) -> User:
    return User(username=row.username, role=Role(row.role), display_name=row.display_name)


def _store(store: Optional[WorkspaceStore]) -> WorkspaceStore:
    return store if store is not None else get_store()


def get_user(username: str, store: Optional[WorkspaceStore] = None) -> Optional[User]:
    with _store(store).transaction() as session:
        row = session.get(UserRow, username)
        return _to_user(row) if row is not None else None


def authenticate(username: str, password: str, store: Optional[WorkspaceStore] = None) -> Optional[User]:
    """The user if ``password`` is right, else None (also None for unknown usernames)."""
    with _store(store).transaction() as session:
        row = session.get(UserRow, username)
        if row is None:
            burn_password_check(password)
            return None
        if not verify_password(password, row.password_hash):
            return None
        return _to_user(row)


def upsert_user(
    username: str,
    password: str,
    role: Role,
    display_name: Optional[str] = None,
    store: Optional[WorkspaceStore] = None,
) -> User:
    """Create the user, or update its role, name and password (re-hashed only if changed)."""
    username = username.strip()
    if not username or len(username) > MAX_USERNAME_LENGTH:
        raise ValueError(f"Username must be 1-{MAX_USERNAME_LENGTH} characters.")
    now = datetime.now()
    with _store(store).transaction() as session:
        row = session.get(UserRow, username)
        if row is None:
            row = UserRow(username=username, created_at=now, password_hash=hash_password(password))
            session.add(row)
        elif not verify_password(password, row.password_hash):
            row.password_hash = hash_password(password)
        row.role = Role(role).value
        row.display_name = (display_name or "").strip() or None
        row.updated_at = now
        session.flush()
        return _to_user(row)


def _seed_one(role: Role, user_var: str, password_var: str, name_var: str, store: Optional[WorkspaceStore]) -> Optional[User]:
    username = os.getenv(user_var, "").strip()
    password = os.getenv(password_var, "")
    if not username and not password:
        return None
    if not username or not password:
        logger.warning("Set both %s and %s to create the demo %s account.", user_var, password_var, role.value)
        return None
    user = upsert_user(username, password, role, os.getenv(name_var), store=store)
    logger.info("Demo %s account '%s' is ready.", role.value, user.username)
    return user


def seed_demo_users(store: Optional[WorkspaceStore] = None) -> list[User]:
    """Create/update the demo planner (and optional viewer) from environment variables."""
    seeded = [
        _seed_one(Role.PLANNER, ENV_DEMO_PLANNER_USERNAME, ENV_DEMO_PLANNER_PASSWORD, ENV_DEMO_PLANNER_NAME, store),
        _seed_one(Role.VIEWER, ENV_DEMO_VIEWER_USERNAME, ENV_DEMO_VIEWER_PASSWORD, ENV_DEMO_VIEWER_NAME, store),
    ]
    return [u for u in seeded if u is not None]
