"""
Workspace resolution for API requests.

Every request is bound to one workspace's StateService:
- ``X-Workspace-Id`` header (or ``workspace_id`` query parameter, used by plain
  download links that cannot set headers) -> that visitor's private workspace.
- neither -> the shared read-only default workspace (demo fixture).
"""

from typing import Optional

from fastapi import Depends, Header, HTTPException, Query, status

from app.auth.dependencies import require_planner
from app.auth.users import User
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
        state = workspace_registry.get(ws)
    set_current_state(state)
    return state


async def require_writable_workspace(
    user: User = Depends(require_planner),
    state: StateService = Depends(resolve_workspace),
) -> StateService:
    """Guard for every endpoint that changes data.

    Needs a PLANNER login (401 anonymous, 403 VIEWER; checked first) and a private
    workspace: the shared default workspace stays read-only for everyone.
    """
    if state.read_only:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"The shared demo workspace is read-only. Send an {WORKSPACE_HEADER} header "
                "to upload data, reset, switch datasets or generate plans in your own workspace."
            ),
        )
    return state
