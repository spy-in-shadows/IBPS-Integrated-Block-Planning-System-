"""API routes package."""

from app.api.routes.health import router as health_router
from app.api.routes.auth import router as auth_router
from app.api.routes.dashboard import router as dashboard_router
from app.api.routes.tasks import router as tasks_router
from app.api.routes.blocks import router as blocks_router
from app.api.routes.plans import router as plans_router
from app.api.routes.what_if import router as what_if_router
from app.api.routes.diagnostics import router as diagnostics_router
from app.api.routes.datasets import router as datasets_router
from app.api.routes.ingestion import router as ingestion_router
from app.api.routes.benchmark import router as benchmark_router
from app.api.routes.joint_plan import router as joint_plan_router

__all__ = [
    "auth_router",
    "health_router",
    "dashboard_router",
    "tasks_router",
    "blocks_router",
    "plans_router",
    "what_if_router",
    "diagnostics_router",
    "datasets_router",
    "ingestion_router",
    "benchmark_router",
    "joint_plan_router",
]
