"""
Pydantic Schemas - Login and roles.
"""

from typing import Optional

from pydantic import BaseModel, Field


class TokenResponse(BaseModel):
    """OAuth2 password-flow token response (RFC 6749 field names)."""
    access_token: str
    token_type: str = Field(default="bearer")
    expires_in: int = Field(description="Seconds until the token expires")
    username: str
    display_name: str = Field(description="Name recorded as approver / audit-log actor")
    role: str = Field(description="PLANNER or VIEWER")


class CurrentUserResponse(BaseModel):
    username: str
    display_name: str
    role: str
    can_edit: bool = Field(description="True for PLANNER")


class AuthConfigResponse(BaseModel):
    public_demo: bool = Field(description="Anonymous visitors may use read endpoints")
    user: Optional[CurrentUserResponse] = Field(default=None, description="The logged-in user, if a valid token was sent")
    guest_mode: bool = Field(
        default=False,
        description="True for an anonymous visitor in public demo mode: may generate plans, run what-if and reset "
        "to the demo fixture in a guest workspace that is not saved; approving and uploading need a planner",
    )
    guest_solve_limit: int = Field(description="Guest solves (optimise, what-if) allowed per window, per IP and per workspace")
    guest_solve_window_seconds: float = Field(description="Length of the guest rate-limit window")
    guest_solve_time_limit_seconds: float = Field(description="CP-SAT time cap of one guest solve (both passes)")
