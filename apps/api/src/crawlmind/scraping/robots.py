"""robots.txt checking with bounded in-memory caching."""

import time
from collections.abc import Callable
from typing import Protocol
from urllib.parse import urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

import httpx

from crawlmind.scraping.security import UrlSafetyPolicy


class RobotsChecker(Protocol):
    async def allowed(self, url: str, user_agent: str, timeout_seconds: float) -> bool: ...


class AllowAllRobotsChecker:
    """Test helper for tests that do not exercise robots fetching."""

    async def allowed(self, url: str, user_agent: str, timeout_seconds: float) -> bool:
        return True


class HttpRobotsChecker:
    """Fetch and parse robots rules; failures deny access conservatively."""

    _MAX_ROBOTS_BYTES = 512 * 1024

    def __init__(
        self,
        client: httpx.AsyncClient,
        policy: UrlSafetyPolicy,
        *,
        cache_ttl_seconds: float = 3600,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._client = client
        self._policy = policy
        self._cache_ttl = cache_ttl_seconds
        self._clock = clock
        self._cache: dict[str, tuple[float, RobotFileParser | None]] = {}

    async def allowed(self, url: str, user_agent: str, timeout_seconds: float) -> bool:
        parsed = urlsplit(url)
        origin = urlunsplit((parsed.scheme, parsed.netloc, "", "", ""))
        robots_url = f"{origin}/robots.txt"
        cached = self._cache.get(origin)
        if cached and self._clock() - cached[0] < self._cache_ttl:
            parser = cached[1]
            return True if parser is None else parser.can_fetch(user_agent, url)

        await self._policy.validate(robots_url)
        try:
            outbound = self._client.build_request(
                "GET",
                robots_url,
                headers={"User-Agent": user_agent},
                timeout=timeout_seconds,
            )
            response = await self._client.send(
                outbound,
                stream=True,
                follow_redirects=False,
            )
        except httpx.HTTPError:
            # Network uncertainty is not permission.
            self._cache[origin] = (self._clock(), RobotFileParser())
            return False
        try:
            if response.status_code in {401, 403}:
                parser = RobotFileParser()
                parser.parse(["User-agent: *", "Disallow: /"])
            elif response.status_code == 200:
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > self._MAX_ROBOTS_BYTES:
                        parser = RobotFileParser()
                        parser.parse(["User-agent: *", "Disallow: /"])
                        break
                else:
                    parser = RobotFileParser()
                    parser.set_url(robots_url)
                    parser.parse(body.decode("utf-8", errors="replace").splitlines())
            elif 400 <= response.status_code < 500:
                parser = None
            else:
                parser = RobotFileParser()
                parser.parse(["User-agent: *", "Disallow: /"])
        finally:
            await response.aclose()
        self._cache[origin] = (self._clock(), parser)
        return True if parser is None else parser.can_fetch(user_agent, url)
