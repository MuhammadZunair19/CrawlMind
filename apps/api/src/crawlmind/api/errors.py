"""Consistent safe error envelopes."""

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from crawlmind.ai.provider import AIError
from crawlmind.auth.security import SecurityError
from crawlmind.database.core import DatabaseNotConfiguredError
from crawlmind.jobs.errors import (
    JobConfigurationError,
    JobError,
    ResourceConflictError,
    ResourceNotFoundError,
)
from crawlmind.logging import correlation_id
from crawlmind.records.export import ExportLimitError

logger = logging.getLogger(__name__)


def error_response(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={
            "error": {
                "code": code,
                "message": message,
                "correlation_id": correlation_id.get(),
            }
        },
    )


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(SecurityError)
    async def security_error_handler(_request: Request, exc: SecurityError) -> JSONResponse:
        return error_response(exc.status, exc.code, str(exc))

    @app.exception_handler(AIError)
    async def ai_error_handler(_request: Request, exc: AIError) -> JSONResponse:
        status = {
            "ai_queue_full": 429,
            "ai_queue_busy": 429,
            "embedding_unavailable": 409,
            "embedding_invalid": 422,
        }.get(exc.code, 503)
        return error_response(status, exc.code, str(exc))

    @app.exception_handler(JobError)
    async def job_error_handler(_request: Request, exc: JobError) -> JSONResponse:
        if isinstance(exc, ResourceNotFoundError):
            status = 404
        elif isinstance(exc, ResourceConflictError):
            status = 409
        elif isinstance(exc, JobConfigurationError):
            status = 422
        else:
            status = 400
        return error_response(status, exc.code, str(exc))

    @app.exception_handler(ExportLimitError)
    async def export_limit_handler(_request: Request, exc: ExportLimitError) -> JSONResponse:
        return error_response(413, "export_limit_exceeded", str(exc))

    @app.exception_handler(DatabaseNotConfiguredError)
    async def missing_database_handler(
        _request: Request, _exc: DatabaseNotConfiguredError
    ) -> JSONResponse:
        return error_response(503, "database_unavailable", "database is not configured")

    @app.exception_handler(SQLAlchemyError)
    async def database_error_handler(_request: Request, exc: SQLAlchemyError) -> JSONResponse:
        logger.error("database operation failed", extra={"exception_type": type(exc).__name__})
        return error_response(503, "database_unavailable", "database operation failed")

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        details: list[dict[str, Any]] = []
        for error in exc.errors():
            details.append(
                {
                    "location": [str(part) for part in error.get("loc", ())],
                    "message": str(error.get("msg", "invalid value")),
                    "type": str(error.get("type", "validation_error")),
                }
            )
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "validation_error",
                    "message": "request validation failed",
                    "correlation_id": correlation_id.get(),
                    "details": details,
                }
            },
        )
