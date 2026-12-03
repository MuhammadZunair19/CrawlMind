"""FastAPI application factory."""

import logging
import re
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, Request, Response
from sqlalchemy.exc import SQLAlchemyError

from crawlmind.api.access import AuditAction, admin_only, protect_resource, request_actor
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
        request_id = supplied if re.fullmatch(r"[a-zA-Z0-9_.-]{1,96}", supplied) else str(uuid4())
        token = correlation_id.set(request_id)
        try:
            response = await call_next(request)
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
            correlation_id.reset(token)

    app.include_router(health_router, prefix="/api/v1")
    app.include_router(auth_router, prefix="/api/v1")
    app.include_router(admin_router, prefix="/api/v1")
    app.include_router(dashboard_router, prefix="/api/v1")
    app.include_router(workflows_router, prefix="/api/v1")
    app.include_router(workflow_monitoring_router, prefix="/api/v1")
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
    install_error_handlers(app)
    return app


app = create_app()
