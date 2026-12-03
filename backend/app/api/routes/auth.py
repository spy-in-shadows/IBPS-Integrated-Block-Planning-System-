"""
API Router - Login (OAuth2 password flow) and the current user.
"""

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm

from app.auth.dependencies import get_current_user
from app.auth.guest import guest_solve_limit, guest_solve_time_limit_seconds, guest_solve_window_seconds
from app.auth.security import create_access_token
from app.auth.settings import jwt_expire_minutes, public_demo_enabled
from app.auth.users import User, authenticate
from app.schemas.auth import AuthConfigResponse, CurrentUserResponse, TokenResponse

router = APIRouter(tags=["Authentication"])


def _user_response(user: User) -> CurrentUserResponse:
    return CurrentUserResponse(
        username=user.username, display_name=user.name, role=user.role.value, can_edit=user.is_planner
    )


@router.post(
    "/auth/token",
    response_model=TokenResponse,
    summary="Log In (OAuth2 Password Flow)",
    description=(
        "Form fields `username` and `password` (application/x-www-form-urlencoded). Returns a bearer token; "
        "send it as `Authorization: Bearer <token>`. PLANNER tokens can change data, VIEWER tokens can only read."
    ),
    responses={401: {"description": "Wrong username or password"}},
)
def login(form: OAuth2PasswordRequestForm = Depends()):
    user = authenticate(form.username.strip(), form.password)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Wrong username or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    minutes = jwt_expire_minutes()
    return TokenResponse(
        access_token=create_access_token(user.username, user.role.value, minutes),
        expires_in=minutes * 60,
        username=user.username,
        display_name=user.name,
        role=user.role.value,
    )


@router.get(
    "/auth/me",
    response_model=CurrentUserResponse,
    summary="Current User",
    responses={401: {"description": "No login, or the token is invalid/expired"}},
)
def me(user: Optional[User] = Depends(get_current_user)):
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Not logged in.", headers={"WWW-Authenticate": "Bearer"}
        )
    return _user_response(user)


@router.get(
    "/auth/config",
    response_model=AuthConfigResponse,
    summary="Login Mode",
    description=(
        "Whether public demo mode is on, who is logged in (if a token was sent), and whether this visitor is a "
        "guest (anonymous in public demo mode) with the guest solve limits."
    ),
)
def auth_config(user: Optional[User] = Depends(get_current_user)):
    public_demo = public_demo_enabled()
    return AuthConfigResponse(
        public_demo=public_demo,
        user=_user_response(user) if user is not None else None,
        guest_mode=public_demo and user is None,
        guest_solve_limit=guest_solve_limit(),
        guest_solve_window_seconds=guest_solve_window_seconds(),
        guest_solve_time_limit_seconds=guest_solve_time_limit_seconds(),
    )
