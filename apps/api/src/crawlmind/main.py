"""FastAPI application factory."""

import logging
import re
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from secrets import compare_digest
from time import monotonic
from typing import Any
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, Request, Response
from fastapi.routing import APIRoute, iter_route_contexts
from sqlalchemy.exc import SQLAlchemyError

from crawlmind.api.access import (
    AuditAction,
    admin_only,
    audit_resource,
    declared_route_path,
    protect_resource,
    request_actor,
)
from crawlmind.api.ai import router as ai_router
from crawlmind.api.auth import admin_router
from crawlmind.api.auth import router as auth_router
from crawlmind.api.dashboard import router as dashboard_router
from crawlmind.api.dead_letters import router as dead_letters_router
from crawlmind.api.errors import install_error_handlers
from crawlmind.api.health import router as health_router
from crawlmind.api.jobs import router as jobs_router
from crawlmind.api.monitoring import router as monitoring_router
from crawlmind.api.records import router as records_router
from crawlmind.api.recovery import router as recovery_router
from crawlmind.api.runs import router as runs_router
from crawlmind.api.schedules import router as schedules_router
from crawlmind.api.workflow_monitoring import router as workflow_monitoring_router
from crawlmind.api.workflows import router as workflows_router
from crawlmind.auth.security import Passwords
from crawlmind.auth.service import audit
from crawlmind.config import Settings, get_settings
from crawlmind.database import Database
from crawlmind.jobs.execution import (
    ManualExecutionService,
    ScraperContextFactory,
    production_scraper_context_factory,
)
from crawlmind.logging import configure_logging, correlation_id
from crawlmind.monitoring.metrics import ApplicationMetrics
from crawlmind.scraping.security import UrlSafetyPolicy

logger = logging.getLogger(__name__)


def create_app(
    settings: Settings | None = None,
    *,
    database: Database | Any | None = None,
    url_policy: UrlSafetyPolicy | None = None,
    scraper_context_factory: ScraperContextFactory | None = None,
) -> FastAPI:
    resolved = settings or get_settings()
    configure_logging(resolved.log_level)
    db = database or Database(resolved)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):  # type: ignore[no-untyped-def]
        yield
        await db.dispose()

    app = FastAPI(
        title="CrawlMind API",
        version="0.1.0",
        description="Security-first self-hosted scraping platform",
        lifespan=lifespan,
    )
    app.state.settings = resolved
    app.state.database = db
    app.state.passwords = Passwords()
    app.state.url_policy = url_policy or UrlSafetyPolicy(allowed_hosts=resolved.allowed_hosts)
    metrics = ApplicationMetrics(db, resolved) if resolved.metrics_enabled else None
    factory = getattr(db, "session_factory", None)
    app.state.execution_service = (
        ManualExecutionService(
            factory,
            resolved,
            scraper_context_factory or production_scraper_context_factory(resolved),
        )
        if factory is not None
        else None
    )

    @app.middleware("http")
    async def add_correlation_id(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        supplied = request.headers.get("X-Correlation-ID", "")
        request_id = (
            supplied
            if resolved.env != "production" and re.fullmatch(r"[a-zA-Z0-9_.-]{1,96}", supplied)
            else str(uuid4())
        )
        token = correlation_id.set(request_id)
        started = monotonic()
        status = 500
        track = request.url.path != "/internal/metrics"
        if track and metrics is not None:
            metrics.active.inc()
        try:
            response = await call_next(request)
            status = response.status_code
            response.headers["X-Correlation-ID"] = request_id
            if request.url.path.startswith("/api/"):
                response.headers.setdefault("Cache-Control", "no-store")
                response.headers.setdefault("X-Content-Type-Options", "nosniff")
            action: AuditAction | None = getattr(request.state, "audit_action", None)
            if action is not None:
                try:
                    resource_id = getattr(request.state, "audit_resource_id", None)
                    if action.path_field and action.path_field in request.path_params:
                        resource_id = UUID(str(request.path_params[action.path_field]))
                    async with db.require_session_factory()() as session:
                        audit(
                            session,
                            request_actor(request).user.id,
                            action.action,
                            action.resource,
                            resource_id,
                            request_id,
                            denied=response.status_code >= 400,
                        )
                        await session.commit()
                except (SQLAlchemyError, ValueError):
                    logger.warning("security audit storage failed")
            return response
        finally:
            if track:
                template = declared_route_path(request)
                method = request.method
                if method not in {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}:
                    method = "OTHER"
                duration = monotonic() - started
                if metrics is not None:
                    metrics.active.dec()
                    metrics.requests.labels(method, template, str(status)).inc()
                    metrics.duration.labels(method, template).observe(duration)
                if not template.startswith("/api/v1/health/"):
                    logger.info(
                        "request completed",
                        extra={
                            "route": template,
                            "method": method,
                            "status": status,
                            "duration_ms": round(duration * 1000, 1),
                        },
                    )
            correlation_id.reset(token)

    if metrics is not None and resolved.metrics_token is not None:
        expected = b"Bearer " + resolved.metrics_token.get_secret_value().encode("ascii")

        @app.get("/internal/metrics", include_in_schema=False)
        async def internal_metrics(request: Request) -> Response:
            supplied = request.headers.get("Authorization", "").encode("latin-1")
            if not compare_digest(supplied, expected):
                return Response(status_code=401, headers={"WWW-Authenticate": "Bearer"})
            body, content_type = await metrics.render()
            return Response(
                body, headers={"Content-Type": content_type, "Cache-Control": "no-store"}
            )

    app.include_router(health_router, prefix="/api/v1")
    app.include_router(auth_router, prefix="/api/v1")
    app.include_router(admin_router, prefix="/api/v1")
    app.include_router(dashboard_router, prefix="/api/v1")
    app.include_router(workflows_router, prefix="/api/v1", dependencies=[Depends(audit_resource)])
    app.include_router(
        workflow_monitoring_router, prefix="/api/v1", dependencies=[Depends(audit_resource)]
    )
    app.include_router(monitoring_router, prefix="/api/v1", dependencies=[Depends(admin_only)])
    for router in (
        jobs_router,
        runs_router,
        records_router,
        schedules_router,
        dead_letters_router,
        ai_router,
        recovery_router,
    ):
        app.include_router(router, prefix="/api/v1", dependencies=[Depends(protect_resource)])
    # Included FastAPI routers retain their original APIRoute and prefix separately.
    app.state.declared_route_paths = {
        id(context.original_route): context.path_format
        for context in iter_route_contexts(app.routes)
        if isinstance(context.original_route, APIRoute) and context.path_format is not None
    }
    install_error_handlers(app)
    return app


app = create_app()
