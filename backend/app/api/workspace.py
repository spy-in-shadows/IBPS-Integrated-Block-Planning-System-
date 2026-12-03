"""
Workspace resolution for API requests.

Every request is bound to one workspace's StateService:
- ``X-Workspace-Id`` header (or ``workspace_id`` query parameter, used by plain
  download links that cannot set headers) -> that visitor's private workspace.
- neither -> the shared read-only default workspace (demo fixture).

An anonymous visitor in public demo mode (a guest, ``app/auth/guest.py``) who sends a
workspace id gets that id's guest workspace: in memory only, never saved, and separate
from the saved workspace a planner logged in with the same id uses.
"""

from dataclasses import dataclass
from typing import Optional

from fastapi import Depends, Header, HTTPException, Query, Request, status

from app.auth.dependencies import Actor, is_guest_request, require_planner, require_planner_or_guest
from app.auth.guest import (
    client_ip,
    guest_solve_limit,
    guest_solve_limiter,
    guest_solve_time_limit_seconds,
    guest_solve_window_seconds,
    rate_limit_message,
)
from app.auth.users import User
from app.config import set_solve_time_cap
from app.services.state_service import (
    WORKSPACE_HEADER,
    StateService,
    is_valid_workspace_id,
    set_current_state,
    workspace_registry,
)


async def resolve_workspace(
    x_workspace_id: Optional[str] = Header(
        None,
        alias=WORKSPACE_HEADER,
        description="Random per-browser workspace id (8-64 chars: letters, digits, '-' or '_'). "
        "Omit it to read the shared read-only demo workspace.",
    ),
    workspace_id: Optional[str] = Query(
        None,
        description="Same as the X-Workspace-Id header; for download links that cannot send headers.",
    ),
    guest_link: bool = Query(
        False,
        alias="guest",
        description="With workspace_id: a guest's download link, for their guest workspace. Download links "
        "cannot send a login, so without it a workspace_id link reads the saved workspace.",
    ),
    guest: bool = Depends(is_guest_request),
) -> StateService:
    """Pick the request's workspace and bind it so services' ``get_state()`` return it.

    Declared ``async`` on purpose: it runs in the request's own task, so the context
    variable it sets is copied into the threadpool that runs sync endpoints. Each
    request has its own task/context, so the value never leaks into another request.
    """
    raw = x_workspace_id if x_workspace_id is not None else workspace_id
    if raw is None or not raw.strip():
        state = workspace_registry.default
    else:
        ws = raw.strip()
        if not is_valid_workspace_id(ws):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid {WORKSPACE_HEADER}: use 8-64 letters, digits, '-' or '_'.",
            )
        # A header request knows whether it is logged in. A download link (query parameter
        # only) never carries a login, so it reads the guest workspace only when it says so.
        is_guest = guest if x_workspace_id is not None else guest and guest_link
        state = workspace_registry.get(ws, guest=is_guest)
    set_current_state(state)
    return state


def _check_private(state: StateService) -> StateService:
    if state.read_only:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"The shared demo workspace is read-only. Send an {WORKSPACE_HEADER} header "
                "to upload data, reset, switch datasets or generate plans in your own workspace."
            ),
        )
    return state


async def require_writable_workspace(
    user: User = Depends(require_planner),
    state: StateService = Depends(resolve_workspace),
) -> StateService:
    """Guard for every endpoint that changes data and needs a planner.

    Needs a PLANNER login (401 anonymous, 403 VIEWER; checked first) and a private
    workspace: the shared default workspace stays read-only for everyone.
    """
    return _check_private(state)


@dataclass(frozen=True)
class WorkspaceChange:
    state: StateService
    actor: Actor


async def require_guest_writable_workspace(
    actor: Actor = Depends(require_planner_or_guest),
    state: StateService = Depends(resolve_workspace),
) -> WorkspaceChange:
    """Guard for the changes a guest may make too (baseline plan, reset to the demo fixture).

    A PLANNER, or a guest in their own guest workspace; a VIEWER gets 403.
    """
    return WorkspaceChange(_check_private(state), actor)


async def require_solve_workspace(
    request: Request,
    change: WorkspaceChange = Depends(require_guest_writable_workspace),
) -> WorkspaceChange:
    """Guard for endpoints that run CP-SAT (optimise, what-if): ``require_guest_writable_workspace``,
    plus for guests the solve rate limit (429) and the solve-time cap of ``app/auth/guest.py``.

    Declared ``async`` like ``resolve_workspace``: the time cap is a context variable set in
    the request's own task, so the sync endpoint's threadpool sees it.
    """
    if change.actor.guest:
        limit, window = guest_solve_limit(), guest_solve_window_seconds()
        workspace = (request.headers.get(WORKSPACE_HEADER) or request.query_params.get("workspace_id") or "").strip()
        keys = (f"ip:{client_ip(request)}", f"ws:{workspace}")
        retry_after = guest_solve_limiter.try_acquire(keys, limit, window)
        if retry_after is not None:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=rate_limit_message(limit, window, retry_after),
                headers={"Retry-After": str(max(1, int(retry_after + 0.999)))},
            )
        set_solve_time_cap(guest_solve_time_limit_seconds())
    return change
