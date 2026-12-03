"""
API Router - Health & System Status.
"""

from fastapi import APIRouter
from app.schemas.health import HealthResponse, WarmupResponse
from app.services.warmup_service import solver_warmup

router = APIRouter(tags=["Health"])


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="System Health & Mode Check",
    description="Returns service health, API version, and synthetic data mode verification.",
)
def get_health():
    return HealthResponse()


@router.post(
    "/health/warm",
    response_model=WarmupResponse,
    summary="Warm Up the Solver",
    description=(
        "Starts one tiny CP-SAT solve (3 demo-fixture tasks, 2 s limit) in the background and returns at once. "
        "Runs at most once per server process; later calls only report its state. Open, like /health: the "
        "frontend calls it after a cold start."
    ),
)
def warm_solver():
    started = solver_warmup.start()
    return WarmupResponse(started=started, status=solver_warmup.status, seconds=solver_warmup.seconds)
