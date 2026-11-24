"""Per-origin asynchronous rate limiting."""

import asyncio
import time
from collections import defaultdict
from collections.abc import Awaitable, Callable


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
