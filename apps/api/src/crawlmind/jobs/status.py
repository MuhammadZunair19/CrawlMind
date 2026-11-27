"""Validated scraping-run lifecycle transitions."""

from crawlmind.database.models import RunStatus

_TRANSITIONS: dict[RunStatus, frozenset[RunStatus]] = {
    RunStatus.PENDING: frozenset(
        {RunStatus.QUEUED, RunStatus.RUNNING, RunStatus.FAILED, RunStatus.CANCELLED}
    ),
    RunStatus.QUEUED: frozenset({RunStatus.RUNNING, RunStatus.FAILED, RunStatus.CANCELLED}),
    RunStatus.RUNNING: frozenset(
        {
            RunStatus.RETRYING,
            RunStatus.SUCCEEDED,
            RunStatus.PARTIALLY_SUCCEEDED,
            RunStatus.FAILED,
            RunStatus.CANCELLED,
        }
    ),
    RunStatus.RETRYING: frozenset(
        {RunStatus.QUEUED, RunStatus.RUNNING, RunStatus.FAILED, RunStatus.CANCELLED}
    ),
    RunStatus.SUCCEEDED: frozenset(),
    RunStatus.PARTIALLY_SUCCEEDED: frozenset(),
    RunStatus.FAILED: frozenset(),
    RunStatus.CANCELLED: frozenset(),
}


class InvalidRunTransitionError(ValueError):
    pass


def validate_transition(current: str, target: RunStatus) -> None:
    try:
        current_status = RunStatus(current)
    except ValueError as exc:
        raise InvalidRunTransitionError(f"unknown run status {current!r}") from exc
    if target not in _TRANSITIONS[current_status]:
        raise InvalidRunTransitionError(
            f"run cannot transition from {current_status.value} to {target.value}"
        )
