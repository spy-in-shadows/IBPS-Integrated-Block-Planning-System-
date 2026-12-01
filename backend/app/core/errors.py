"""
Error handling and exception handlers for FastAPI.
Ensures standard, structured JSON error responses without exposing raw stack traces.
"""

from fastapi import Request, status
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
import logging

logger = logging.getLogger("ibps.api")


async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    error = {
        "status_code": exc.status_code,
        "message": exc.detail,
        "path": str(request.url.path),
    }
    # Structured detail ({"message": ..., "reasons": [...]}) keeps "message" a string
    # and adds the reasons list next to it.
    if isinstance(exc.detail, dict) and "message" in exc.detail:
        error["message"] = exc.detail["message"]
        if "reasons" in exc.detail:
            error["reasons"] = exc.detail["reasons"]
    # Keep the exception's headers (e.g. WWW-Authenticate: Bearer on a 401).
    return JSONResponse(status_code=exc.status_code, content={"error": error}, headers=getattr(exc, "headers", None))


async def validation_exception_handler(request: Request, exc: RequestValidationError):
    errors = []
    for err in exc.errors():
        loc = " -> ".join(str(l) for l in err.get("loc", []))
        errors.append(f"{loc}: {err.get('msg', 'Invalid input')}")

    return JSONResponse(
        status_code=422,
        content={
            "error": {
                "status_code": 422,
                "message": "Request validation failed.",
                "details": errors,
                "path": str(request.url.path),
            }
        },
    )


async def generic_exception_handler(request: Request, exc: Exception):
    logger.error(f"Unhandled exception during {request.method} {request.url.path}: {exc}", exc_info=True)
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={
            "error": {
                "status_code": status.HTTP_500_INTERNAL_SERVER_ERROR,
                "message": "Internal railway optimization service error. Please try again.",
                "path": str(request.url.path),
            }
        },
    )
