"""Disposable FastAPI, Celery, and local catalog fixture for browser testing."""

import argparse
import asyncio
import json
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from uuid import UUID

import httpx
import uvicorn
from celery import Celery  # type: ignore[import-untyped]
from celery.contrib.testing.worker import start_worker  # type: ignore[import-untyped]
from fastapi import FastAPI
from fastapi.responses import HTMLResponse, PlainTextResponse
from kombu import Queue  # type: ignore[import-untyped]
from sqlalchemy import select
from sqlalchemy.engine import make_url

from crawlmind.auth.cli import LocalIdentity, create_account
from crawlmind.auth.security import Passwords
from crawlmind.config import Settings
from crawlmind.database import Database
from crawlmind.database.accounts import UserAccount
from crawlmind.jobs.execution import ManualExecutionService
from crawlmind.jobs.schemas import JobExecutionConfiguration
from crawlmind.main import create_app
from crawlmind.messaging.outbox import OutboxDispatcher
from crawlmind.recovery.service import RecoveryService
from crawlmind.scheduling.service import ScheduleDispatcher
from crawlmind.scraping.http import HttpScraper
from crawlmind.scraping.robots import HttpRobotsChecker
from crawlmind.scraping.security import UrlSafetyPolicy
from crawlmind.tasks.worker_lifecycle import touch_worker

DATASET = Path(__file__).resolve().parents[1] / "fixtures" / "phase5" / "development.json"


def make_app(*, origin: str) -> FastAPI:
    url = os.environ["CRAWLMIND_TEST_DATABASE_URL"]
    if not (make_url(url).database or "").endswith("_test"):
        raise ValueError(
            "browser fixtures require a disposable PostgreSQL database ending in _test"
        )
    broker = os.environ["CRAWLMIND_TEST_BROKER_URL"]
    if not broker.endswith("/15"):
        raise ValueError("browser fixtures require a disposable Valkey database at index 15")
    settings = Settings(
        database_url=url,
        broker_url=broker,
        registration_enabled=True,
        auth_allowed_origins=origin,
        ai_enabled=False,
        embeddings_enabled=False,
        semantic_dedup_enabled=False,
        default_requests_per_second=30,
        default_timeout_seconds=30,
        worker_queues="scraping,ai",
        worker_concurrency=1,
    )
    policy = UrlSafetyPolicy.for_tests()
    database = Database(settings)
    sessions = database.require_session_factory()
    celery = Celery("crawlmind-browser-fixture", broker=broker)
    celery.conf.update(
        task_default_queue="scraping",
        task_queues=(Queue("scraping"), Queue("ai")),
        task_serializer="json",
        accept_content=["json"],
        task_ignore_result=True,
    )
    dataset = json.loads(DATASET.read_text(encoding="utf-8"))
    scenes = {case["name"]: case.get("html", dataset["reference"]) for case in dataset["cases"]}
    state = {"scene": "A_reference"}

    @asynccontextmanager
    async def scrapers(_config: JobExecutionConfiguration) -> AsyncIterator[HttpScraper]:
        async with httpx.AsyncClient(trust_env=False, timeout=4) as client:
            yield HttpScraper(policy, client=client, robots=HttpRobotsChecker(client, policy))

    @celery.task(name="crawlmind.execute_run")  # type: ignore[misc]
    def consume_run(run_id: str) -> None:
        async def execute() -> None:
            worker = Database(settings)
            try:
                worker_sessions = worker.require_session_factory()
                run = UUID(run_id)
                await ManualExecutionService(
                    worker_sessions, settings, scrapers
                ).execute_distributed(
                    run, task_id=str(celery.current_task.request.id), worker_id="playwright-scraper"
                )
                await RecoveryService(worker_sessions, settings, scrapers).finish_verification(run)
            finally:
                await worker.dispose()

        asyncio.run(execute())

    @celery.task(name="crawlmind.execute_recovery")  # type: ignore[misc]
    def consume_recovery(attempt_id: str, generation: int) -> None:
        async def execute() -> None:
            worker = Database(settings)
            try:
                await RecoveryService(worker.require_session_factory(), settings, scrapers).execute(
                    UUID(attempt_id), generation
                )
            finally:
                await worker.dispose()

        asyncio.run(execute())

    app = create_app(
        settings, database=database, url_policy=policy, scraper_context_factory=scrapers
    )
    original_lifespan = app.router.lifespan_context

    async def tick() -> None:
        scheduler = ScheduleDispatcher(sessions, settings)
        dispatcher = OutboxDispatcher(sessions, celery, settings)
        cycles = 0
        while True:
            if cycles % 30 == 0:
                async with sessions() as session:
                    await touch_worker(session, settings, worker_id="playwright-scraper")
                    await session.commit()
            await scheduler.dispatch_due()
            await dispatcher.dispatch_once()
            cycles += 1
            await asyncio.sleep(0.3)

    @asynccontextmanager
    async def lifespan(instance: FastAPI) -> AsyncIterator[None]:
        email = os.environ.get("CRAWLMIND_E2E_ADMIN_EMAIL")
        password = os.environ.get("CRAWLMIND_E2E_ADMIN_PASSWORD")
        async with original_lifespan(instance):
            if email and password:
                digest = await Passwords().hash(password)
                async with sessions() as session:
                    if not await session.scalar(
                        select(UserAccount.id).where(
                            UserAccount.normalized_email == email.casefold()
                        )
                    ):
                        await create_account(
                            session,
                            LocalIdentity(email=email, display_name="Local operator"),
                            digest,
                            role="admin",
                        )
            with start_worker(
                celery,
                pool="solo",
                concurrency=1,
                perform_ping_check=False,
                queues=["scraping", "ai"],
            ):
                loop = asyncio.create_task(tick())
                try:
                    yield
                finally:
                    loop.cancel()
                    with suppress(asyncio.CancelledError):
                        await loop

    app.router.lifespan_context = lifespan

    @app.get("/__fixture/catalog", response_class=HTMLResponse, include_in_schema=False)
    async def catalog() -> str:
        return scenes[state["scene"]]

    @app.get("/robots.txt", response_class=PlainTextResponse, include_in_schema=False)
    async def robots() -> str:
        return "User-agent: *\nAllow: /__fixture/catalog\n"

    @app.post("/__fixture/scene/{name}", include_in_schema=False)
    async def choose_scene(name: str) -> dict[str, str]:
        if name not in scenes:
            raise ValueError("unknown controlled fixture")
        state["scene"] = name
        return state

    return app


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8830)
    parser.add_argument("--origin", default="http://127.0.0.1:3030")
    options = parser.parse_args()
    uvicorn.run(
        make_app(origin=options.origin), host="127.0.0.1", port=options.port, access_log=False
    )
