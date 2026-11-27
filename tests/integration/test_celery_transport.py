import os
import time
from uuid import uuid4

import pytest
from celery import Celery  # type: ignore[import-untyped]
from celery.contrib.testing.worker import start_worker  # type: ignore[import-untyped]
from redis import Redis

pytestmark = [pytest.mark.integration, pytest.mark.valkey, pytest.mark.celery]


def test_real_worker_consumes_json_task_over_valkey() -> None:
    url = os.getenv("CRAWLMIND_TEST_BROKER_URL")
    if not url:
        pytest.skip("CRAWLMIND_TEST_BROKER_URL is not configured")
    key = f"crawlmind:test:celery:{uuid4()}"
    app = Celery("crawlmind-transport-test", broker=url)
    app.conf.update(
        accept_content=["json"],
        task_serializer="json",
        result_backend=None,
        task_ignore_result=True,
        worker_prefetch_multiplier=1,
    )

    @app.task(name=f"crawlmind.test.record.{uuid4()}")
    def record(value: str) -> None:
        client = Redis.from_url(url)
        try:
            client.set(key, value, ex=30)
        finally:
            client.close()

    client = Redis.from_url(url)
    try:
        with start_worker(
            app,
            pool="solo",
            concurrency=1,
            perform_ping_check=False,
            queues=["celery-integration"],
        ):
            record.apply_async(args=["executed"], queue="celery-integration")
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and client.get(key) is None:
                time.sleep(0.05)
            assert client.get(key) == b"executed"
    finally:
        client.delete(key)
        client.close()
