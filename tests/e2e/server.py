"""Disposable FastAPI, Celery, and local catalog fixture for browser testing."""

import argparse
import asyncio
import json
import os
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from datetime import timedelta
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import uvicorn
from celery import Celery  # type: ignore[import-untyped]
from celery.contrib.testing.worker import start_worker  # type: ignore[import-untyped]
from cryptography.fernet import Fernet
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, PlainTextResponse
from kombu import Queue  # type: ignore[import-untyped]
from sqlalchemy import select
from sqlalchemy.engine import make_url

from crawlmind.api.access import CurrentActor
from crawlmind.auth.cli import LocalIdentity, create_account
from crawlmind.auth.security import Passwords
from crawlmind.config import Settings
from crawlmind.database import Database
from crawlmind.database.accounts import UserAccount
from crawlmind.database.models import utc_now
from crawlmind.database.workflows import NotificationChannel, Workflow, WorkflowNodeRun
from crawlmind.jobs.errors import JobConfigurationError
from crawlmind.jobs.execution import ManualExecutionService
from crawlmind.jobs.schemas import JobCreate, JobExecutionConfiguration
from crawlmind.jobs.service import JobService
from crawlmind.main import create_app
from crawlmind.messaging.outbox import OutboxDispatcher
from crawlmind.recovery.service import RecoveryService
from crawlmind.scheduling.service import ScheduleDispatcher
from crawlmind.scraping.http import HttpScraper
from crawlmind.scraping.robots import HttpRobotsChecker
from crawlmind.scraping.security import UrlSafetyPolicy
from crawlmind.tasks.worker_lifecycle import touch_worker
from crawlmind.workflows.engine import WorkflowEngine
from crawlmind.workflows.notifications import DeliveryService, ProtectedDelivery, cipher
from crawlmind.workflows.schedules import dispatch_due as dispatch_workflows

DATASET = Path(__file__).resolve().parents[1] / "fixtures" / "phase5" / "development.json"


def make_app(*, origin: str, listener_port: int = 8830) -> FastAPI:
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
        notification_keys=Fernet.generate_key().decode(),
        notification_allowed_hosts="127.0.0.1,example.com",
    )
    policy = UrlSafetyPolicy.for_tests()
    database = Database(settings)
    sessions = database.require_session_factory()
    celery = Celery("crawlmind-browser-fixture", broker=broker, set_as_current=False)
    celery.conf.update(
        task_default_queue="scraping",
        task_queues=(Queue("scraping"), Queue("ai")),
        task_serializer="json",
        accept_content=["json"],
        task_ignore_result=True,
    )
    dataset = json.loads(DATASET.read_text(encoding="utf-8"))
    scenes = {case["name"]: case.get("html", dataset["reference"]) for case in dataset["cases"]}
    scenes["price_changed"] = dataset["reference"].replace("$799", "$679")
    state = {"scene": "A_reference"}
    dispatcher_pause = asyncio.Event()
    deliveries: list[dict[str, str]] = []

    @asynccontextmanager
    async def scrapers(_config: JobExecutionConfiguration) -> AsyncIterator[HttpScraper]:
        async with httpx.AsyncClient(trust_env=False, timeout=4) as client:
            yield HttpScraper(policy, client=client, robots=HttpRobotsChecker(client, policy))

    @celery.task(name="crawlmind.execute_run", shared=False, lazy=False)  # type: ignore[misc]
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

    @celery.task(name="crawlmind.execute_recovery", shared=False, lazy=False)  # type: ignore[misc]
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

    def consume_workflow(identifier: str, generation: int, *, delivery: bool = False) -> None:
        async def execute() -> None:
            worker = Database(settings)
            try:
                worker_sessions = worker.require_session_factory()
                if delivery:
                    await DeliveryService(
                        worker_sessions,
                        settings,
                        ProtectedDelivery.for_tests(settings),
                    ).execute(UUID(identifier), generation)
                else:
                    await WorkflowEngine(worker_sessions, settings).execute(
                        UUID(identifier), generation
                    )
            finally:
                await worker.dispose()

        asyncio.run(execute())

    @celery.task(name="crawlmind.execute_workflow_node", shared=False, lazy=False)  # type: ignore[misc]
    def consume_node(node_id: str, generation: int) -> None:
        consume_workflow(node_id, generation)

    @celery.task(name="crawlmind.deliver_notification", shared=False, lazy=False)  # type: ignore[misc]
    def consume_delivery(delivery_id: str, generation: int) -> None:
        consume_workflow(delivery_id, generation, delivery=True)

    app = create_app(
        settings, database=database, url_policy=policy, scraper_context_factory=scrapers
    )
    original_lifespan = app.router.lifespan_context

    async def tick() -> None:
        scheduler = ScheduleDispatcher(sessions, settings)
        dispatcher = OutboxDispatcher(sessions, celery, settings)
        workflows = WorkflowEngine(sessions, settings)
        cycles = 0
        while True:
            if cycles % 30 == 0:
                async with sessions() as session:
                    await touch_worker(session, settings, worker_id="playwright-scraper")
                    await session.commit()
            await scheduler.dispatch_due()
            await dispatch_workflows(sessions, settings)
            await workflows.reconcile()
            if not dispatcher_pause.is_set():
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

    @app.post("/api/v1/__fixture/existing-hybrid-job", status_code=201, include_in_schema=False)
    async def seed_existing_hybrid_job(payload: JobCreate, actor: CurrentActor) -> dict[str, UUID]:
        """Persist a job as if it had been created before local AI was disabled."""
        if (
            str(payload.target_url) != f"http://127.0.0.1:{listener_port}/__fixture/catalog"
            or payload.configuration.extraction_strategy != "hybrid"
            or payload.configuration.ai_allow_fallback
        ):
            raise JobConfigurationError("expected the controlled hybrid fixture")
        creation_settings = settings.model_copy(update={"ai_enabled": True})
        async with sessions() as session:
            job = await JobService(session, creation_settings, policy).create(
                payload, owner_id=actor.user.id
            )
        return {"id": job.id}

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

    @app.post("/__fixture/workflows/{workflow_id}/due", include_in_schema=False)
    async def make_due(workflow_id: UUID) -> dict[str, bool]:
        async with sessions() as session, session.begin():
            workflow = await session.get(Workflow, workflow_id, with_for_update=True)
            if workflow is None or not workflow.enabled or workflow.next_run_at is None:
                return {"ready": False}
            workflow.next_run_at = utc_now() - timedelta(seconds=30)
        return {"ready": True}

    @app.post("/__fixture/channels/{channel_id}/local", include_in_schema=False)
    async def configure_local_webhook(channel_id: UUID, request: Request) -> dict[str, bool]:
        async with sessions() as session, session.begin():
            channel = await session.get(NotificationChannel, channel_id, with_for_update=True)
            if channel is None or channel.channel_type != "webhook":
                return {"ready": False}
            port = request.url.port or 8830
            channel.encrypted_configuration = (
                cipher(settings)
                .encrypt(
                    json.dumps(
                        {
                            "url": f"http://127.0.0.1:{port}/__fixture/receive",
                            "bearer": "browser-fixture-only",
                        }
                    ).encode()
                )
                .decode()
            )
        deliveries.clear()
        return {"ready": True}

    @app.post("/__fixture/receive", include_in_schema=False)
    async def receive(request: Request) -> PlainTextResponse:
        if request.headers.get("authorization") != "Bearer browser-fixture-only":
            return PlainTextResponse("", status_code=403)
        contents = await request.json()
        deliveries.append(
            {
                "identity": request.headers.get("idempotency-key", ""),
                "message": contents["message"],
            }
        )
        return PlainTextResponse("", status_code=503 if len(deliveries) == 1 else 204)

    @app.get("/__fixture/deliveries", include_in_schema=False)
    async def fixture_deliveries() -> list[dict[str, str]]:
        return deliveries

    @app.post("/__fixture/workflow-dispatch/pause", include_in_schema=False)
    async def pause_dispatch() -> dict[str, bool]:
        dispatcher_pause.set()
        return {"paused": True}

    @app.post("/__fixture/workflow-runs/{run_id}/interrupt", include_in_schema=False)
    async def interrupt_run(run_id: UUID) -> dict[str, bool]:
        """Claim a fixture node in a private Celery worker and kill that process."""
        if not dispatcher_pause.is_set():
            return {"interrupted": False}
        namespace = f"browser-interrupt-{uuid4()}:"
        lane = Celery("browser-interruption", broker=broker, set_as_current=False)
        lane.conf.broker_transport_options = {"global_keyprefix": namespace}
        worker: asyncio.subprocess.Process | None = None
        try:
            async with sessions() as session:
                step = await session.scalar(
                    select(WorkflowNodeRun).where(
                        WorkflowNodeRun.workflow_run_id == run_id,
                        WorkflowNodeRun.status == "queued",
                    )
                )
            if step is None:
                return {"interrupted": False}
            node_id = step.id
            worker = await asyncio.create_subprocess_exec(
                sys.executable,
                str(Path(__file__).with_name("stalled_workflow_worker.py")),
                env={**os.environ, "CRAWLMIND_WORKFLOW_TEST_NAMESPACE": namespace},
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await asyncio.to_thread(
                lane.send_task,
                "crawlmind.execute_workflow_node",
                queue="scraping",
                kwargs={"node_id": str(node_id), "generation": step.generation},
            )
            async with asyncio.timeout(15):
                while worker.returncode is None:
                    async with sessions() as session:
                        current = await session.get(WorkflowNodeRun, node_id)
                        if current is not None and current.status == "running":
                            return {"interrupted": True}
                    await asyncio.sleep(0.1)
        except TimeoutError:
            return {"interrupted": False}
        finally:
            if worker is not None:
                if worker.returncode is None:
                    worker.kill()
                await worker.wait()
            lane.close()
            dispatcher_pause.clear()
        return {"interrupted": False}

    return app


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8830)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--origin", default="http://127.0.0.1:3030")
    options = parser.parse_args()
    uvicorn.run(
        make_app(origin=options.origin, listener_port=options.port),
        host=options.host,
        port=options.port,
        access_log=False,
    )
