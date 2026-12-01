"""
IBPS — Integrated Block Planning System
Main FastAPI Application & Server Entrypoint.
"""

import sys
from pathlib import Path
from contextlib import asynccontextmanager
import logging

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

# Add backend root to sys.path
backend_dir = Path(__file__).resolve().parent.parent
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

from app.core.config import server_settings
from app.core.errors import (
    http_exception_handler,
    validation_exception_handler,
    generic_exception_handler,
)
from app.api.routes import (
    auth_router,
    health_router,
    dashboard_router,
    tasks_router,
    blocks_router,
    plans_router,
    what_if_router,
    diagnostics_router,
    datasets_router,
    ingestion_router,
)
from app.services.state_service import StateService
from app.api.workspace import resolve_workspace
from app.db.config import workspace_retention_days
from app.db.store import get_store
from app.auth.dependencies import require_reader
from app.auth.users import seed_demo_users

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("ibps.server")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Opens the database, then pre-computes the shared demo workspace's plans.

    The database is opened (and migrated, unless IBPS_DB_AUTO_MIGRATE=0) here so a bad
    DATABASE_URL stops startup instead of failing the first workspace request. The demo
    planner (and optional viewer) accounts are then created from environment variables.
    Workspaces are rebuilt from the database lazily, on their first request.
    """
    store = get_store()
    purged = store.purge_idle(workspace_retention_days())
    if purged:
        logger.info("Deleted %d workspace(s) idle for over %d days.", purged, workspace_retention_days())
    seed_demo_users(store)
    logger.info("Initializing IBPS Railway Optimization State...")
    state = StateService.get_instance()
    logger.info(
        f"IBPS State Loaded successfully ({len(state.tasks)} tasks, {len(state.blocks)} blocks, {len(state.trains)} trains)."
    )
    yield
    logger.info("IBPS Railway Optimization Service shutting down.")


def create_app() -> FastAPI:
    """FastAPI application factory."""
    app = FastAPI(
        title="IBPS — Integrated Block Planning System API",
        description=(
            "AI-Powered Automatic Block Planning to Maximize Asset Availability for Train Operations on Indian Railways.\n\n"
            "**Permanent Positioning Notice:** *IBPS provides AI-assisted decision support for maintenance block planning. "
            "Final approval and override remain with authorized railway personnel.*"
        ),
        version=server_settings.app_version,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=lifespan,
        # Bind every request to its visitor's workspace (X-Workspace-Id header).
        dependencies=[Depends(resolve_workspace)],
    )

    # CORS Middleware
    app.add_middleware(
        CORSMiddleware,
        allow_origins=server_settings.cors_origins,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Exception Handlers
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)
    app.add_exception_handler(RequestValidationError, validation_exception_handler)
    app.add_exception_handler(Exception, generic_exception_handler)

    # Include API Routers under /api
    # Health and login are always open. Every data router needs require_reader
    # (anonymous allowed only in public demo mode); endpoints that change data also
    # need a PLANNER login (require_writable_workspace -> require_planner).
    prefix = server_settings.api_prefix
    app.include_router(health_router, prefix=prefix)
    app.include_router(auth_router, prefix=prefix)
    readers = [Depends(require_reader)]
    for router in (
        dashboard_router,
        tasks_router,
        blocks_router,
        plans_router,
        what_if_router,
        diagnostics_router,
        datasets_router,
        ingestion_router,
    ):
        app.include_router(router, prefix=prefix, dependencies=readers)

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn
    host = server_settings.host
    port = server_settings.port
    print(f"Starting IBPS FastAPI Server on http://{host}:{port} ...")
    uvicorn.run("app.main:app", host=host, port=port, reload=True)
