"""Bounded application-level execution retry policy."""

import hashlib
from dataclasses import dataclass

import httpx

from crawlmind.scraping.errors import (
    BrowserUnavailableError,
    RobotsDeniedError,
    UnsafeUrlError,
)


@dataclass(frozen=True, slots=True)
class ErrorClassification:
    category: str
    retryable: bool


class RetryableExecutionError(RuntimeError):
    """A page-level transient failure after bounded transport retries."""


def classify_error(exc: BaseException) -> ErrorClassification:
    if isinstance(exc, (UnsafeUrlError, RobotsDeniedError, ValueError)):
        return ErrorClassification("policy_or_validation", False)
    if isinstance(exc, (TimeoutError, httpx.TimeoutException, httpx.NetworkError)):
        return ErrorClassification("temporary_network", True)
    if isinstance(exc, BrowserUnavailableError):
        return ErrorClassification("browser_unavailable", True)
    if isinstance(exc, RetryableExecutionError):
        return ErrorClassification("temporary_page_failure", True)
    return ErrorClassification("execution_failure", False)


def retry_delay_seconds(
    *, attempt_number: int, base_delay: int, maximum_delay: int, stable_key: str
) -> int:
    """Exponential delay with deterministic bounded jitter for repeatable recovery tests."""

    exponential = min(maximum_delay, base_delay * (2 ** max(0, attempt_number - 1)))
    digest = hashlib.sha256(f"{stable_key}:{attempt_number}".encode()).digest()
    jitter = int.from_bytes(digest[:2], "big") % max(1, min(base_delay, exponential) + 1)
    return int(min(maximum_delay, exponential + jitter))
