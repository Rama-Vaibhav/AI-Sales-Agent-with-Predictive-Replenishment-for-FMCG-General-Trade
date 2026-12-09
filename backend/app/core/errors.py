"""Domain errors mapped to HTTP responses. Clients never see stack traces."""
from __future__ import annotations

import logging
import uuid

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.core.audit import correlation_id_var

log = logging.getLogger("app.errors")


class DomainError(Exception):
    status_code = 400
    code = "DOMAIN_ERROR"

    def __init__(self, message: str, *, details: dict | None = None):
        super().__init__(message)
        self.message = message
        self.details = details or {}


class NotFoundError(DomainError):
    status_code = 404
    code = "NOT_FOUND"


class ConflictError(DomainError):
    status_code = 409
    code = "CONFLICT"


class ValidationFailed(DomainError):
    status_code = 422
    code = "VALIDATION_FAILED"


class ConfigurationError(DomainError):
    status_code = 500
    code = "CONFIGURATION_ERROR"


def install_error_handling(app: FastAPI) -> None:
    @app.middleware("http")
    async def correlation_middleware(request: Request, call_next):
        cid = request.headers.get("X-Correlation-ID") or uuid.uuid4().hex[:16]
        token = correlation_id_var.set(cid)
        try:
            response = await call_next(request)
        except Exception:  # pragma: no cover - last-resort guard
            log.exception("Unhandled error (correlation_id=%s)", cid)
            response = JSONResponse(
                status_code=500,
                content={"error": {"code": "INTERNAL_ERROR", "message": "Unexpected server error",
                                   "correlation_id": cid}},
            )
        finally:
            correlation_id_var.reset(token)
        response.headers["X-Correlation-ID"] = cid
        return response

    @app.exception_handler(DomainError)
    async def domain_error_handler(_request: Request, exc: DomainError):
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": exc.code, "message": exc.message, "details": exc.details,
                               "correlation_id": correlation_id_var.get()}},
        )


class InsufficientStock(ConflictError):
    code = "INSUFFICIENT_STOCK"


class StateConflict(ConflictError):
    code = "STATE_CONFLICT"


class NotEligible(ConflictError):
    code = "NOT_ELIGIBLE"
