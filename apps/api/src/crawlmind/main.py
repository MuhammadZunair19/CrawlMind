"""FastAPI application factory."""

from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, Request, Response

from crawlmind.api.ai import router as ai_router
from crawlmind.api.dead_letters import router as dead_letters_router
from crawlmind.api.errors import install_error_handlers
from crawlmind.api.health import router as health_router
from crawlmind.api.jobs import router as jobs_router
from crawlmind.api.monitoring import router as monitoring_router
from crawlmind.api.records import router as records_router
from crawlmind.api.recovery import router as recovery_router
from crawlmind.api.runs import router as runs_router
from crawlmind.api.schedules import router as schedules_router
from crawlmind.config import Settings, get_settings
from crawlmind.database import Database
from crawlmind.jobs.execution import (
    ManualExecutionService,
    ScraperContextFactory,
    production_scraper_context_factory,
)
from crawlmind.logging import configure_logging, correlation_id
from crawlmind.scraping.security import UrlSafetyPolicy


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
        request_id = request.headers.get("X-Correlation-ID") or str(uuid4())
        token = correlation_id.set(request_id)
        try:
            response = await call_next(request)
            response.headers["X-Correlation-ID"] = request_id
            return response
        finally:
            correlation_id.reset(token)

    app.include_router(health_router, prefix="/api/v1")
    app.include_router(jobs_router, prefix="/api/v1")
    app.include_router(runs_router, prefix="/api/v1")
    app.include_router(records_router, prefix="/api/v1")
    app.include_router(schedules_router, prefix="/api/v1")
    app.include_router(dead_letters_router, prefix="/api/v1")
    app.include_router(monitoring_router, prefix="/api/v1")
    app.include_router(ai_router, prefix="/api/v1")
    app.include_router(recovery_router, prefix="/api/v1")
    install_error_handlers(app)
    return app


app = create_app()
