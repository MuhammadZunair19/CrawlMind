"""FastAPI application factory."""

from collections.abc import Awaitable, Callable
from uuid import uuid4

from fastapi import FastAPI, Request, Response

from crawlmind.api.health import router as health_router
from crawlmind.config import Settings, get_settings
from crawlmind.logging import configure_logging, correlation_id


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved = settings or get_settings()
    configure_logging(resolved.log_level)
    app = FastAPI(
        title="CrawlMind API",
        version="0.1.0",
        description="Security-first self-hosted scraping platform",
    )
    app.state.settings = resolved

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
    return app


app = create_app()
