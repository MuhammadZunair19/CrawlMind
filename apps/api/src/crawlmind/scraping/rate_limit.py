"""Per-origin asynchronous rate limiting."""

import asyncio
import time
from collections import defaultdict
from collections.abc import Awaitable, Callable
from typing import Protocol

from redis.asyncio import Redis


class RateLimiter(Protocol):
    async def wait(self, domain: str, requests_per_second: float) -> None: ...


class DomainRateLimiter:
    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._clock = clock
        self._sleep = sleep
        self._locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._last_request: dict[str, float] = {}

    async def wait(self, domain: str, requests_per_second: float) -> None:
        interval = 1.0 / requests_per_second
        async with self._locks[domain]:
            now = self._clock()
            remaining = interval - (now - self._last_request.get(domain, now - interval))
            if remaining > 0:
                await self._sleep(remaining)
            self._last_request[domain] = self._clock()


_RESERVE_SLOT = """
local current = redis.call('GET', KEYS[1])
local now = tonumber(ARGV[1])
local interval = tonumber(ARGV[2])
local next_at = now
if current and tonumber(current) > now then next_at = tonumber(current) end
local reserved = next_at + interval
redis.call('SET', KEYS[1], reserved, 'PX', tonumber(ARGV[3]))
return next_at - now
"""


class DistributedRateLimitUnavailable(RuntimeError):
    """Raised when the authoritative cross-process limiter is unavailable."""


class ValkeyDomainRateLimiter:
    """Atomic per-host slot reservation shared by every worker and API process."""

    def __init__(
        self,
        client: Redis,
        *,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._client = client
        self._clock = clock
        self._sleep = sleep

    async def wait(self, domain: str, requests_per_second: float) -> None:
        normalized = domain.encode("idna").decode("ascii").lower().rstrip(".")
        interval_ms = max(1, int(1000 / requests_per_second))
        ttl_ms = max(60_000, interval_ms * 10)
        try:
            delay_ms = await self._client.eval(
                _RESERVE_SLOT,
                1,
                f"crawlmind:rate:{normalized}",
                int(self._clock() * 1000),
                interval_ms,
                ttl_ms,
            )
        except Exception as exc:
            raise DistributedRateLimitUnavailable(
                "distributed rate limiter is unavailable; scraping is denied"
            ) from exc
        if int(delay_ms) > 0:
            await self._sleep(int(delay_ms) / 1000)
