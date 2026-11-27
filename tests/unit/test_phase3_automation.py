from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from crawlmind.config import Settings
from crawlmind.database.models import RunStatus
from crawlmind.execution.coordinator import validate_idempotency_key
from crawlmind.execution.retry_policy import (
    RetryableExecutionError,
    classify_error,
    retry_delay_seconds,
)
from crawlmind.jobs.status import InvalidRunTransitionError, validate_transition
from crawlmind.scheduling.schemas import ScheduleCreate, next_cron_time
from crawlmind.scraping.errors import RobotsDeniedError
from crawlmind.tasks.worker_lifecycle import _signal_worker_id, current_worker_id


def test_idempotency_key_validation() -> None:
    assert validate_idempotency_key("request-123") == "request-123"
    with pytest.raises(ValueError):
        validate_idempotency_key("")
    with pytest.raises(ValueError):
        validate_idempotency_key("contains space")
    with pytest.raises(ValueError):
        validate_idempotency_key("x" * 201)


def test_distributed_run_transitions() -> None:
    validate_transition("pending", RunStatus.QUEUED)
    validate_transition("queued", RunStatus.RUNNING)
    validate_transition("running", RunStatus.RETRYING)
    validate_transition("retrying", RunStatus.QUEUED)
    with pytest.raises(InvalidRunTransitionError):
        validate_transition("succeeded", RunStatus.QUEUED)


def test_retry_classification_and_deterministic_bounded_backoff() -> None:
    assert classify_error(TimeoutError()).retryable is True
    assert classify_error(RetryableExecutionError("temporary")).retryable is True
    assert classify_error(RobotsDeniedError("denied")).retryable is False
    delays = [
        retry_delay_seconds(
            attempt_number=attempt,
            base_delay=5,
            maximum_delay=20,
            stable_key="run-id",
        )
        for attempt in range(1, 6)
    ]
    assert delays == [
        retry_delay_seconds(
            attempt_number=attempt,
            base_delay=5,
            maximum_delay=20,
            stable_key="run-id",
        )
        for attempt in range(1, 6)
    ]
    assert all(5 <= delay <= 20 for delay in delays)


def test_cron_timezone_and_daylight_saving_boundaries() -> None:
    before_spring = datetime(2026, 3, 8, 6, 55, tzinfo=UTC)
    spring = next_cron_time("0 3 * * *", "America/New_York", before_spring)
    assert spring == datetime(2026, 3, 8, 7, 0, tzinfo=UTC)
    before_fall = datetime(2026, 11, 1, 4, 0, tzinfo=UTC)
    fall = next_cron_time("0 9 * * *", "America/New_York", before_fall)
    assert fall == datetime(2026, 11, 1, 14, 0, tzinfo=UTC)
    payload = ScheduleCreate(
        job_id="00000000-0000-0000-0000-000000000001",
        name="Daily",
        cron_expression="0 9 * * *",
        timezone="Asia/Karachi",
    )
    assert payload.timezone == "Asia/Karachi"
    with pytest.raises(ValidationError):
        ScheduleCreate(
            job_id="00000000-0000-0000-0000-000000000001",
            name="Invalid",
            cron_expression="not cron",
            timezone="UTC",
        )


def test_automation_configuration_relationships() -> None:
    with pytest.raises(ValidationError):
        Settings(heartbeat_interval_seconds=90, lease_duration_seconds=90)
    with pytest.raises(ValidationError):
        Settings(task_time_limit_seconds=360, broker_visibility_timeout_seconds=300)


def test_worker_signal_identity_is_unique_per_celery_node(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert current_worker_id("scraping@worker-a") == "scraping@worker-a"
    sender = SimpleNamespace(eventer=SimpleNamespace(hostname="scraping@worker-b"))
    assert _signal_worker_id(sender) == "scraping@worker-b"

    monkeypatch.setenv("CELERY_WORKER_NAME", "maintenance")
    assert current_worker_id().startswith("maintenance@")
