import asyncio
import json
import os
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from time import perf_counter
from uuid import UUID, uuid4

import httpx
import pytest
from celery import Celery  # type: ignore[import-untyped]
from celery.contrib.testing.worker import start_worker  # type: ignore[import-untyped]
from cryptography.fernet import Fernet
from sqlalchemy import func, select
from sqlalchemy.exc import DBAPIError
from werkzeug.wrappers import Response

from crawlmind.config import Settings
from crawlmind.database import Database
from crawlmind.database.models import ScrapingRun, TaskOutbox, utc_now
from crawlmind.database.workflows import NotificationDelivery, WorkflowNodeRun, WorkflowVersion
from crawlmind.jobs.execution import ManualExecutionService
from crawlmind.jobs.schemas import JobExecutionConfiguration
from crawlmind.main import create_app
from crawlmind.messaging.outbox import OutboxDispatcher
from crawlmind.scraping.http import HttpScraper
from crawlmind.scraping.robots import HttpRobotsChecker
from crawlmind.scraping.security import UrlSafetyPolicy
from crawlmind.workflows.engine import WorkflowEngine
from crawlmind.workflows.notifications import DeliveryService, ProtectedDelivery
from crawlmind.workflows.schedules import dispatch_due

pytestmark = [pytest.mark.postgres, pytest.mark.integration]
REFERENCE = json.loads(Path("tests/fixtures/phase5/development.json").read_text(encoding="utf-8"))[
    "reference"
]


@asynccontextmanager
async def scrapers(_config: JobExecutionConfiguration) -> AsyncIterator[HttpScraper]:
    policy = UrlSafetyPolicy.for_tests()
    async with httpx.AsyncClient(trust_env=False, timeout=4) as client:
        yield HttpScraper(policy, client=client, robots=HttpRobotsChecker(client, policy))


def job_payload(url: str) -> dict:
    return {
        "name": "Fixture product catalog",
        "target_url": url,
        "configuration": {
            "render_mode": "http",
            "record_container": ".product",
            "identity_fields": ["title"],
            "field_formats": {"price": "money"},
            "requests_per_second": 40,
        },
        "extraction_schema": {
            "fields": [
                {"name": "title", "selector": ".product-name"},
                {"name": "price", "selector": ".product-price", "value_type": "number"},
            ]
        },
    }


@pytest.fixture
async def harness(postgres_url, httpserver, login_client):
    broker = os.getenv("CRAWLMIND_TEST_BROKER_URL")
    if not broker:
        pytest.skip("CRAWLMIND_TEST_BROKER_URL is not configured")
    html = {"body": REFERENCE, "status": 200}
    attempts = []
    key = Fernet.generate_key().decode()
    settings = Settings(
        database_url=postgres_url,
        broker_url=broker,
        default_requests_per_second=40,
        notification_keys=key,
        notification_allowed_hosts="127.0.0.1,localhost,example.com",
        lease_duration_seconds=15,
        heartbeat_interval_seconds=2,
    )
    httpserver.expect_request("/catalog").respond_with_handler(
        lambda _request: Response(
            html["body"],
            status=html["status"],
            content_type="text/html",
        )
    )
    httpserver.expect_request("/robots.txt").respond_with_data("User-agent: *\nAllow: /\n")

    def receiver(request):
        attempts.append((request.headers.get("Idempotency-Key"), request.json))
        return Response(status=503 if len(attempts) == 1 else 204)

    httpserver.expect_request("/webhook", method="POST").respond_with_handler(receiver)
    db = Database(settings)
    sessions = db.require_session_factory()
    celery = Celery("phase7-test", broker=broker, set_as_current=False)
    celery.conf.update(
        task_default_queue="scraping",
        task_serializer="json",
        accept_content=["json"],
        task_ignore_result=True,
        broker_transport_options={"global_keyprefix": f"phase7-{uuid4()}:"},
    )

    def consume(operation, *args):
        async def work():
            worker = Database(settings)
            try:
                worker_sessions = worker.require_session_factory()
                if operation == "node":
                    await WorkflowEngine(worker_sessions, settings).execute(*args)
                elif operation == "delivery":
                    await DeliveryService(
                        worker_sessions, settings, ProtectedDelivery.for_tests(settings)
                    ).execute(*args)
                else:
                    await ManualExecutionService(
                        worker_sessions, settings, scrapers
                    ).execute_distributed(
                        args[0],
                        task_id=str(celery.current_task.request.id),
                        worker_id="phase7-worker",
                    )
            finally:
                await worker.dispose()

        asyncio.run(work())

    @celery.task(name="crawlmind.execute_workflow_node", shared=False, lazy=False)
    def execute_node(node_id: str, generation: int) -> None:
        consume("node", UUID(node_id), generation)

    @celery.task(name="crawlmind.execute_run", shared=False, lazy=False)
    def execute_scrape(run_id: str) -> None:
        consume("scrape", UUID(run_id))

    @celery.task(name="crawlmind.deliver_notification", shared=False, lazy=False)
    def execute_delivery(delivery_id: str, generation: int) -> None:
        consume("delivery", UUID(delivery_id), generation)

    app = create_app(
        settings,
        database=db,
        url_policy=UrlSafetyPolicy.for_tests(),
        scraper_context_factory=scrapers,
    )
    transport = httpx.ASGITransport(app=app)
    try:
        async with (
            httpx.AsyncClient(transport=transport, base_url="http://testserver") as client,
            httpx.AsyncClient(transport=transport, base_url="http://testserver") as stranger,
        ):
            await login_client(client)
            await login_client(stranger, role="admin")
            job = await client.post(
                "/api/v1/jobs", json=job_payload(httpserver.url_for("/catalog"))
            )
            assert job.status_code == 201, job.text
            yield (
                client,
                stranger,
                job.json()["id"],
                sessions,
                settings,
                celery,
                html,
                attempts,
                key,
            )
    finally:
        await db.dispose()
        celery.close()


async def drive(client, sessions, settings, celery, run_id: str, expected: str) -> float:
    started = perf_counter()
    dispatcher = OutboxDispatcher(sessions, celery, settings)
    engine = WorkflowEngine(sessions, settings)
    for _ in range(200):
        await dispatcher.dispatch_once()
        await engine.reconcile()
        state = await client.get(f"/api/v1/workflow-runs/{run_id}")
        assert state.status_code == 200, state.text
        if state.json()["status"] == expected:
            return perf_counter() - started
        if state.json()["status"] in {"failed", "cancelled", "partially_succeeded", "succeeded"}:
            break
        await asyncio.sleep(0.075)
    events = await client.get(f"/api/v1/workflow-runs/{run_id}/events")
    pytest.fail(f"expected {expected}: {state.json()['status']}, {events.json()}")


async def use_template(client, job_id: str, template_id: str) -> dict:
    response = await client.post(
        f"/api/v1/workflow-templates/{template_id}/instantiate", json={"job_id": job_id}
    )
    assert response.status_code == 201, response.text
    return response.json()


def payload(workflow: dict, **values) -> dict:
    return {
        **{key: workflow[key] for key in ("name", "description", "graph", "layout", "enabled")},
        "expected_revision": workflow["revision"],
        **values,
    }


async def run_workflow(client, workflow_id: str, key: str | None = None) -> tuple[str, float]:
    started = perf_counter()
    response = await client.post(
        f"/api/v1/workflows/{workflow_id}/execute",
        headers={"Idempotency-Key": key or str(uuid4())},
    )
    assert response.status_code == 202, response.text
    return response.json()["id"], perf_counter() - started


async def test_workflow_artifact_version_fencing_and_cross_account_access(
    pg_sessions, harness
) -> None:
    client, stranger, job_id, sessions, settings, celery, *_ = harness
    workflow = await use_template(client, job_id, "structured-pipeline")
    path = f"/api/v1/workflows/{workflow['id']}"
    layout = {**workflow["layout"], "node-0": {"x": 20, "y": 30}}
    layout_only = await client.patch(path, json=payload(workflow, layout=layout))
    assert layout_only.status_code == 200 and layout_only.json()["current_version"] == 1, (
        layout_only.text
    )
    assert (await client.patch(path, json=payload(workflow))).status_code == 409
    assert (await stranger.get(path)).status_code == 404
    assert (
        await stranger.post(
            "/api/v1/workflows/validate", json=payload(workflow) | {"expected_revision": None}
        )
    ).status_code == 422
    other_graph = payload(workflow)
    del other_graph["expected_revision"]
    assert (await stranger.post("/api/v1/workflows/validate", json=other_graph)).status_code == 404
    run_id, submitted = await run_workflow(client, workflow["id"], "phase7-once")
    assert (await run_workflow(client, workflow["id"], "phase7-once"))[0] == run_id
    assert (await stranger.post(f"/api/v1/workflow-runs/{run_id}/cancel")).status_code == 404

    engine = WorkflowEngine(sessions, settings)
    async with sessions() as session:
        started = await session.scalar(
            select(WorkflowNodeRun).where(
                WorkflowNodeRun.workflow_run_id == UUID(run_id),
                WorkflowNodeRun.status == "queued",
            )
        )
        assert started is not None
        node_id, old_generation = started.id, started.generation
    assert await engine._claim(node_id, old_generation) is not None
    async with sessions() as session, session.begin():
        started = await session.get(WorkflowNodeRun, node_id)
        started.lease_expires_at = utc_now() - timedelta(seconds=1)
    recovered_at = perf_counter()
    await engine.reconcile()
    await engine._perform(node_id, old_generation)
    async with sessions() as session:
        attempt = await session.get(WorkflowNodeRun, node_id)
        assert attempt.status == "retrying" and not attempt.output

    with start_worker(
        celery, pool="solo", perform_ping_check=False, concurrency=1, queues=["scraping"]
    ):
        elapsed = await drive(client, sessions, settings, celery, run_id, "succeeded")
        await engine.execute(node_id, old_generation)
    print(
        f"workflow fixture submission_ms={submitted * 1000:.2f} duration_s={elapsed:.3f} "
        f"recovery_s={perf_counter() - recovered_at:.3f}"
    )
    steps = (await client.get(f"/api/v1/workflow-runs/{run_id}/nodes")).json()
    assert len(steps) == 6 and all(item["status"] == "succeeded" for item in steps), steps
    assert next(item for item in steps if item["node_id"] == "node-0")["attempt_count"] == 2
    assert all("rows" not in item["output"] for item in steps)
    artifact = next(item["output"]["artifact_id"] for item in steps if item["node_type"] == "csv")
    artifact_path = f"/api/v1/workflow-runs/{run_id}/artifacts/{artifact}"
    download = await client.get(artifact_path)
    assert download.status_code == 200 and "Laptop A" in download.text and "799" in download.text
    assert (await stranger.get(artifact_path)).status_code == 404
    async with sessions() as session:
        assert await session.scalar(select(func.count()).select_from(ScrapingRun)) == 1
    async with sessions() as session:
        stored = await session.scalar(
            select(WorkflowVersion).where(WorkflowVersion.workflow_id == UUID(workflow["id"]))
        )
        stored.graph_hash = "bad"
        with pytest.raises(DBAPIError):
            await session.commit()


async def test_scheduled_price_change_branches_baseline_and_notification(
    pg_sessions, harness
) -> None:
    client, stranger, job_id, sessions, settings, celery, html, *_ = harness
    workflow = await use_template(client, job_id, "price-monitor")
    path = f"/api/v1/workflows/{workflow['id']}"
    published = await client.patch(path, json=payload(workflow, enabled=True))
    assert published.status_code == 200, published.text
    assert published.json()["next_run_at"]
    rule = await client.post(
        "/api/v1/monitoring-rules",
        json={
            "job_id": job_id,
            "field": "price",
            "comparison": "percentage_decrease",
            "threshold": 10,
        },
    )
    assert rule.status_code == 201, rule.text
    from crawlmind.database.workflows import Workflow

    async with sessions() as session, session.begin():
        scheduled = await session.get(Workflow, UUID(workflow["id"]))
        scheduled.next_run_at = utc_now() - timedelta(seconds=60)
    schedule_started = perf_counter()
    await asyncio.gather(dispatch_due(sessions, settings), dispatch_due(sessions, settings))
    schedule_seconds = perf_counter() - schedule_started
    occurrence = (await client.get(f"{path}/occurrences")).json()
    assert len(occurrence) == 1 and occurrence[0]["status"] == "created", occurrence
    baseline_id = occurrence[0]["run_id"]
    with start_worker(
        celery, pool="solo", perform_ping_check=False, concurrency=1, queues=["scraping"]
    ):
        baseline_time = await drive(client, sessions, settings, celery, baseline_id, "succeeded")
        assert (await client.get("/api/v1/change-events")).json() == []
        initial = (await client.get("/api/v1/monitored-jobs")).json()[0]["baseline_id"]
        stable = html["body"]
        html["body"] = "<main>No products returned temporarily</main>"
        failed_id, _ = await run_workflow(client, workflow["id"])
        await drive(client, sessions, settings, celery, failed_id, "failed")
        assert (await client.get("/api/v1/monitored-jobs")).json()[0]["baseline_id"] == initial
        html["body"] = stable.replace("$799", "$679")
        change_id, _ = await run_workflow(client, workflow["id"])
        changed_time = await drive(client, sessions, settings, celery, change_id, "succeeded")
        same_id, _ = await run_workflow(client, workflow["id"])
        await drive(client, sessions, settings, celery, same_id, "succeeded")
    events = (
        await client.get(f"/api/v1/change-events?job_id={job_id}&field=price&change_type=modified")
    ).json()
    assert len(events) == 1, events
    assert (
        events[0]["detail"]["previous_value"] == "799"
        and events[0]["detail"]["current_value"] == "679"
    ), events
    assert events[0]["detail"]["matched_rules"] == [rule.json()["id"]]
    for run, expected in (
        (baseline_id, ("skipped", "succeeded")),
        (change_id, ("succeeded", "skipped")),
    ):
        steps = {
            item["node_id"]: item
            for item in (await client.get(f"/api/v1/workflow-runs/{run}/nodes")).json()
        }
        assert (steps["node-5"]["status"], steps["node-6"]["status"]) == expected, steps
    assert (
        await stranger.get(f"/api/v1/monitored-jobs/{job_id}/observations?field=price")
    ).status_code == 404
    history = await client.get(
        f"/api/v1/monitored-jobs/{job_id}/observations?field=price&record_id={events[0]['record_id']}"
    )
    assert history.status_code == 200 and {point["value"] for point in history.json()} == {
        "679",
        "799",
    }, history.text
    messages = (await client.get("/api/v1/notifications")).json()
    assert len(messages) == 1 and "679" in messages[0]["message"], messages
    assert (await client.get(f"/api/v1/notification-deliveries?job_id={job_id}")).json() == messages
    async with sessions() as session:
        step = await session.scalar(
            select(WorkflowNodeRun).where(
                WorkflowNodeRun.workflow_run_id == UUID(change_id),
                WorkflowNodeRun.node_type == "change_detection",
            )
        )
        detection_ms = (step.finished_at - step.started_at).total_seconds() * 1000
    print(
        f"price fixture baseline_s={baseline_time:.3f} changed_s={changed_time:.3f} "
        f"dispatch_seconds={schedule_seconds:.3f} detection_ms={detection_ms:.3f}"
    )


async def test_equivalent_fan_out_with_serial_and_parallel_admission(pg_sessions, harness) -> None:
    client, _, job_id, sessions, settings, celery, *_ = harness
    steps = [
        {"id": "start", "type": "manual_trigger", "name": "Start"},
        {"id": "scrape", "type": "scrape_job", "name": "Scrape", "config": {"job_id": job_id}},
    ]
    edges = [{"id": "edge-start", "source": "start", "target": "scrape"}]
    for index in range(6):
        steps.append({"id": f"output-{index}", "type": "json", "name": f"JSON output {index + 1}"})
        edges.append({"id": f"edge-{index}", "source": "scrape", "target": f"output-{index}"})
    created = await client.post(
        "/api/v1/workflows",
        json={
            "name": "Equivalent fan-out benchmark",
            "graph": {"nodes": steps, "edges": edges},
        },
    )
    assert created.status_code == 201, created.text
    workflow_id = created.json()["id"]
    snapshots = []
    with start_worker(
        celery, pool="threads", perform_ping_check=False, concurrency=4, queues=["scraping"]
    ):
        for slots in (1, 4):
            settings.workflow_parallel_nodes = slots
            run_id, _ = await run_workflow(client, workflow_id)
            elapsed = await drive(client, sessions, settings, celery, run_id, "succeeded")
            rows = (await client.get(f"/api/v1/workflow-runs/{run_id}/nodes")).json()
            outputs = [
                item["output"]["artifact_id"] for item in rows if item["node_type"] == "json"
            ]
            assert len(set(outputs)) == 6
            artifacts = [
                (await client.get(f"/api/v1/workflow-runs/{run_id}/artifacts/{identifier}")).json()
                for identifier in outputs
            ]
            assert all(artifact["metadata"]["count"] == 2 for artifact in artifacts)
            snapshots.append(artifacts)
            print(f"fanout slots={slots} work_s={elapsed:.3f} outputs_per_second={6 / elapsed:.3f}")
    assert snapshots[0] == snapshots[1]


async def test_notification_retry_uses_stable_identity_and_encrypted_credentials(
    pg_sessions, harness, httpserver
) -> None:
    client, stranger, _job_id, sessions, settings, celery, _html, attempts, key = harness
    secret = "phase7-fixture-secret"
    response = await client.post(
        "/api/v1/notification-channels",
        json={
            "name": "Isolated destination",
            "channel_type": "webhook",
            "configuration": {"url": "https://example.com/fixture", "bearer": secret},
        },
    )
    assert response.status_code == 201 and secret not in response.text, response.text
    from crawlmind.database.workflows import NotificationChannel

    channel_id = response.json()["id"]
    async with sessions() as session, session.begin():
        channel = await session.get(NotificationChannel, UUID(channel_id))
        assert secret not in channel.encrypted_configuration
        assert secret.encode() in Fernet(key).decrypt(channel.encrypted_configuration.encode())
        channel.encrypted_configuration = (
            Fernet(key)
            .encrypt(
                json.dumps(
                    {
                        "url": httpserver.url_for("/webhook"),
                        "bearer": secret,
                    }
                ).encode()
            )
            .decode()
        )
    assert (
        await stranger.post(f"/api/v1/notification-channels/{channel_id}/test")
    ).status_code == 404
    before = perf_counter()
    queued = await client.post(f"/api/v1/notification-channels/{channel_id}/test")
    assert queued.status_code == 202 and queued.json()["status"] == "pending", queued.text
    delivery_id = UUID(queued.json()["id"])
    dispatcher = OutboxDispatcher(sessions, celery, settings)
    async with sessions() as session:
        outbox = await session.scalar(
            select(TaskOutbox).where(TaskOutbox.notification_delivery_id == delivery_id)
        )
        assert set(outbox.payload) == {"delivery_id", "generation"} and secret not in str(
            outbox.payload
        )
    with start_worker(
        celery, pool="solo", perform_ping_check=False, concurrency=1, queues=["scraping"]
    ):
        for _ in range(100):
            await dispatcher.dispatch_once()
            async with sessions() as session:
                delivery = await session.get(NotificationDelivery, delivery_id)
                if delivery.status == "delivered":
                    break
            await asyncio.sleep(0.075)
        assert delivery.status == "delivered", delivery.error_code
        await DeliveryService(sessions, settings, ProtectedDelivery.for_tests(settings)).execute(
            delivery_id, 1
        )
        assert attempts == [(str(delivery_id), {"message": "CrawlMind test notification"})] * 2
        assert delivery.attempt_count == 2
    listed = await client.get("/api/v1/notification-deliveries")
    assert secret not in listed.text and listed.json()[0]["status"] == "delivered"
    print(
        f"notification loopback retry_s={perf_counter() - before:.3f}, "
        f"accepted_attempts={len(attempts)}"
    )


async def test_monitoring_requires_complete_scope_for_removals(pg_sessions, harness) -> None:
    client, _, job_id, sessions, settings, celery, html, *_ = harness
    complete = await use_template(client, job_id, "price-monitor")
    conservative = await use_template(client, job_id, "price-monitor")
    for workflow, removal in ((complete, True), (conservative, False)):
        graph = workflow["graph"]
        compare = next(node for node in graph["nodes"] if node["type"] == "change_detection")
        compare["config"]["complete_single_page_scope"] = removal
        updated = await client.patch(
            f"/api/v1/workflows/{workflow['id']}",
            json=payload(workflow, enabled=True, graph=graph),
        )
        assert updated.status_code == 200, updated.text
    with start_worker(
        celery, pool="solo", perform_ping_check=False, concurrency=1, queues=["scraping"]
    ):
        for workflow in (complete, conservative):
            run, _ = await run_workflow(client, workflow["id"])
            await drive(client, sessions, settings, celery, run, "succeeded")
        html["body"] = REFERENCE.replace("Laptop B", "Laptop C")
        for workflow in (complete, conservative):
            run, _ = await run_workflow(client, workflow["id"])
            await drive(client, sessions, settings, celery, run, "succeeded")
    result = await client.get("/api/v1/change-events")
    assert result.status_code == 200, result.text
    events = result.json()
    assert (
        sum(
            event["change_type"] == "added" and event["detail"]["title"] == "Laptop C"
            for event in events
        )
        == 2
    )
    assert [
        (event["change_type"], event["detail"]["title"])
        for event in events
        if event["change_type"] == "removed"
    ] == [
        ("removed", "Laptop B"),
    ]


async def test_real_worker_interruption_and_cancellation(pg_sessions, harness) -> None:
    client, stranger, job, sessions, settings, celery, *_ = harness
    workflow = await use_template(client, job, "structured-pipeline")
    run, _ = await run_workflow(client, workflow["id"])
    child_env = os.environ.copy()
    child_env["CRAWLMIND_WORKFLOW_TEST_NAMESPACE"] = celery.conf.broker_transport_options[
        "global_keyprefix"
    ]
    worker = await asyncio.create_subprocess_exec(
        sys.executable,
        "tests/e2e/stalled_workflow_worker.py",
        env=child_env,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        dispatcher = OutboxDispatcher(sessions, celery, settings)
        assert await dispatcher.dispatch_once() == 1
        deadline = perf_counter() + 20
        while True:
            async with sessions() as session:
                step = await session.scalar(
                    select(WorkflowNodeRun).where(
                        WorkflowNodeRun.workflow_run_id == UUID(run),
                        WorkflowNodeRun.node_type == "manual_trigger",
                    )
                )
                if step.status == "running":
                    node_id, generation = step.id, step.generation
                    break
            assert worker.returncode is None and perf_counter() < deadline
            await asyncio.sleep(0.20)
    finally:
        if worker.returncode is None:
            worker.kill()
        await worker.wait()
    lost_at = perf_counter()
    engine = WorkflowEngine(sessions, settings)
    with start_worker(
        celery, pool="solo", perform_ping_check=False, concurrency=1, queues=["scraping"]
    ):
        settled = await drive(client, sessions, settings, celery, run, "succeeded")
    await engine._perform(node_id, generation)
    async with sessions() as session:
        stored = await session.get(WorkflowNodeRun, node_id)
        assert stored.generation == generation + 1 and stored.attempt_count == 2
        assert await session.scalar(select(func.count()).select_from(ScrapingRun)) == 1
    print(f"process interruption recovery_s={perf_counter() - lost_at:.3f}, drive_s={settled:.3f}")

    run, _ = await run_workflow(client, workflow["id"])
    for node_type in ("manual_trigger", "scrape_job"):
        async with sessions() as session:
            step = await session.scalar(
                select(WorkflowNodeRun).where(
                    WorkflowNodeRun.workflow_run_id == UUID(run),
                    WorkflowNodeRun.node_type == node_type,
                )
            )
        await engine.execute(step.id, step.generation)
    async with sessions() as session:
        linked = await session.get(WorkflowNodeRun, step.id)
        assert linked.linked_scraping_run_id is not None and linked.status == "waiting"
    cancelled = await client.post(f"/api/v1/workflow-runs/{run}/cancel")
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"
    await engine.reconcile()
    async with sessions() as session:
        child = await session.get(ScrapingRun, linked.linked_scraping_run_id)
        assert child.status == "cancelled"
    assert (await stranger.post(f"/api/v1/workflow-runs/{run}/cancel")).status_code == 404
