import pytest

from crawlmind.database.models import RunStatus
from crawlmind.jobs.status import InvalidRunTransitionError, validate_transition


@pytest.mark.parametrize(
    "current,target",
    [
        ("pending", RunStatus.RUNNING),
        ("pending", RunStatus.CANCELLED),
        ("running", RunStatus.SUCCEEDED),
        ("running", RunStatus.PARTIALLY_SUCCEEDED),
        ("running", RunStatus.FAILED),
    ],
)
def test_valid_run_transitions(current: str, target: RunStatus) -> None:
    validate_transition(current, target)


@pytest.mark.parametrize(
    "current,target",
    [
        ("succeeded", RunStatus.RUNNING),
        ("failed", RunStatus.RUNNING),
        ("pending", RunStatus.SUCCEEDED),
    ],
)
def test_invalid_run_transitions(current: str, target: RunStatus) -> None:
    with pytest.raises(InvalidRunTransitionError):
        validate_transition(current, target)
