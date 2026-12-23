"""
Guest mode (P24): what an anonymous visitor may do when ``IBPS_PUBLIC_DEMO`` is on.

A guest (no login, public demo mode on, own ``X-Workspace-Id``) gets a private workspace
that lives in memory only, so nothing a guest does is saved to the database. A guest may
generate the baseline and an optimised plan, run what-if re-plans, load the joint weekly
plan's dataset and reset to the demo fixture. Approving, editing plans, uploading data and
switching to any other dataset still need a PLANNER login.

Guest solves (optimise and what-if: every CP-SAT solve a guest can start) are limited:

- ``IBPS_GUEST_SOLVE_LIMIT`` solves (default 6) per ``IBPS_GUEST_SOLVE_WINDOW_SECONDS``
  (default 600) for each client IP and, separately, for each guest workspace. Past the
  limit the API answers 429 with a ``Retry-After`` header.
- ``IBPS_GUEST_SOLVE_TIME_LIMIT_SECONDS`` (default 20): CP-SAT time for both passes of one
  guest solve together. Guest optimisations always use the ``fixed_windows`` profile
  (the benchmark's setting).

The client IP is the first address in ``X-Forwarded-For`` (set by the Vercel / Render
proxies in front of the API), else the socket address. A client can forge that header,
so the per-IP limit stops casual over-use, not a determined attacker; the per-workspace
limit and the solve-time cap still bound each guest's cost.
"""

import math
import os
import threading
import time
from collections import OrderedDict, deque
from typing import Callable, Deque, Optional, Tuple

from fastapi import Request

ENV_GUEST_SOLVE_LIMIT = "IBPS_GUEST_SOLVE_LIMIT"
ENV_GUEST_SOLVE_WINDOW_SECONDS = "IBPS_GUEST_SOLVE_WINDOW_SECONDS"
ENV_GUEST_SOLVE_TIME_LIMIT_SECONDS = "IBPS_GUEST_SOLVE_TIME_LIMIT_SECONDS"

DEFAULT_GUEST_SOLVE_LIMIT = 6
DEFAULT_GUEST_SOLVE_WINDOW_SECONDS = 600.0
DEFAULT_GUEST_SOLVE_TIME_LIMIT_SECONDS = 20.0

# Guest optimisations always use this profile (balanced weights, whole block windows).
GUEST_OBJECTIVE_PROFILE = "fixed_windows"
GUEST_ACTOR = "Guest (not saved)"

# Most keys (IPs + workspaces) the limiter remembers; the least recently used go first.
MAX_TRACKED_KEYS = 10_000


def _env_positive(name: str, default, cast):
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = cast(raw.strip())
    except ValueError as exc:
        raise ValueError(f"Environment variable {name}={raw!r} is not a valid {cast.__name__}") from exc
    if value <= 0:
        raise ValueError(f"Environment variable {name} must be greater than 0")
    return value


def guest_solve_limit() -> int:
    return _env_positive(ENV_GUEST_SOLVE_LIMIT, DEFAULT_GUEST_SOLVE_LIMIT, int)


def guest_solve_window_seconds() -> float:
    return _env_positive(ENV_GUEST_SOLVE_WINDOW_SECONDS, DEFAULT_GUEST_SOLVE_WINDOW_SECONDS, float)


def guest_solve_time_limit_seconds() -> float:
    return _env_positive(ENV_GUEST_SOLVE_TIME_LIMIT_SECONDS, DEFAULT_GUEST_SOLVE_TIME_LIMIT_SECONDS, float)


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    first = forwarded.split(",")[0].strip()
    if first:
        return first
    return request.client.host if request.client else "unknown"


def _window_text(seconds: float) -> str:
    if seconds % 60 == 0:
        minutes = int(seconds // 60)
        return f"{minutes} minute{'s' if minutes != 1 else ''}"
    return f"{seconds:g} seconds"


class GuestSolveLimiter:
    """Sliding-window counter: at most ``limit`` solves per ``window`` seconds per key."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._hits: "OrderedDict[str, Deque[float]]" = OrderedDict()

    def try_acquire(self, keys: Tuple[str, ...], limit: int, window: float) -> Optional[float]:
        """Record one solve for every key and return None, or return the seconds until one
        is allowed again (nothing recorded) when any key is at its limit."""
        now = self._clock()
        cutoff = now - window
        with self._lock:
            wait = 0.0
            for key in keys:
                hits = self._hits.get(key)
                if hits is None:
                    continue
                while hits and hits[0] <= cutoff:
                    hits.popleft()
                if len(hits) >= limit:
                    wait = max(wait, hits[0] + window - now)
            if wait > 0:
                return wait
            for key in keys:
                hits = self._hits.pop(key, None) or deque()
                hits.append(now)
                self._hits[key] = hits
            while len(self._hits) > MAX_TRACKED_KEYS:
                self._hits.popitem(last=False)
            return None

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


guest_solve_limiter = GuestSolveLimiter()


def rate_limit_message(limit: int, window: float, retry_after: float) -> str:
    return (
        f"Guest limit reached: {limit} plan solves per {_window_text(window)}. "
        f"Please try again in {max(1, math.ceil(retry_after))} s, or log in as a planner."
    )
