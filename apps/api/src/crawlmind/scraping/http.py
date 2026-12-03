"""Bounded HTTP scraper with redirect and network-policy enforcement."""

import asyncio
import time
from collections.abc import Awaitable, Callable
from urllib.parse import urljoin

import httpx

from crawlmind.scraping.errors import (
    ResponseTooLargeError,
    RobotsDeniedError,
    ScrapingError,
)
from crawlmind.scraping.extraction import content_hash, extract
from crawlmind.scraping.models import ScrapeRequest, ScrapeResult
from crawlmind.scraping.rate_limit import DomainRateLimiter, RateLimiter
from crawlmind.scraping.robots import HttpRobotsChecker, RobotsChecker
from crawlmind.scraping.security import UrlSafetyPolicy
from crawlmind.scraping.transport import checked_http_client


class HttpScraper:
    """Fetch static HTML, using manual redirects so each hop is validated."""

    def __init__(
        self,
        policy: UrlSafetyPolicy,
        *,
        client: httpx.AsyncClient | None = None,
        robots: RobotsChecker | None = None,
        rate_limiter: RateLimiter | None = None,
        user_agent: str = "CrawlMind/0.1",
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._policy = policy
        self._client = client or checked_http_client(policy)
        self._owns_client = client is None
        self._robots = robots or HttpRobotsChecker(self._client, policy)
        self._rate_limiter = rate_limiter or DomainRateLimiter()
        self._user_agent = user_agent
        self._sleep = sleep

    async def __aenter__(self) -> "HttpScraper":
        return self

    async def __aexit__(self, *_args: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def _request_with_retries(self, url: str, request: ScrapeRequest) -> httpx.Response:
        last_error: httpx.HTTPError | None = None
        for attempt in range(request.max_retries + 1):
            try:
                outbound = self._client.build_request(
                    "GET",
                    url,
                    headers={
                        "User-Agent": self._user_agent,
                        "Accept": "text/html,application/xhtml+xml",
                    },
                    timeout=request.timeout_seconds,
                )
                response = await self._client.send(
                    outbound,
                    stream=True,
                    follow_redirects=False,
                )
                if response.status_code not in {429, 500, 502, 503, 504}:
                    return response
                if attempt == request.max_retries:
                    return response
                await response.aclose()
            except httpx.HTTPError as exc:
                last_error = exc
                if attempt == request.max_retries:
                    raise ScrapingError(f"request failed after {attempt + 1} attempts") from exc
            await self._sleep(min(2**attempt, 8))
        raise ScrapingError("request failed") from last_error

    async def _read_bounded(self, response: httpx.Response, limit: int) -> bytes:
        declared = response.headers.get("Content-Length")
        if declared is not None:
            try:
                if int(declared) > limit:
                    raise ResponseTooLargeError("declared response size exceeds configured limit")
            except ValueError:
                pass
        body = bytearray()
        async for chunk in response.aiter_bytes():
            body.extend(chunk)
            if len(body) > limit:
                raise ResponseTooLargeError("response size exceeds configured limit")
        return bytes(body)

    async def scrape(self, request: ScrapeRequest) -> ScrapeResult:
        started = time.monotonic()
        current_url = str(request.url)
        response: httpx.Response | None = None
        for redirect_count in range(request.max_redirects + 1):
            destination = await self._policy.validate(current_url)
            current_url = destination.url
            await self._rate_limiter.wait(destination.host, request.requests_per_second)
            if request.respect_robots_txt and not await self._robots.allowed(
                current_url, self._user_agent, request.timeout_seconds
            ):
                raise RobotsDeniedError("robots.txt disallows this URL")
            response = await self._request_with_retries(current_url, request)
            if response.is_redirect:
                location = response.headers.get("Location")
                await response.aclose()
                if not location:
                    raise ScrapingError("redirect response has no Location header")
                if redirect_count >= request.max_redirects:
                    raise ScrapingError("maximum redirect count exceeded")
                # Validation occurs at the top of the next iteration.
                current_url = urljoin(current_url, location)
                continue
            break
        if response is None:
            raise ScrapingError("no response received")
        try:
            response.raise_for_status()
            content_type = response.headers.get("Content-Type", "").lower()
            if content_type and "html" not in content_type and "xhtml" not in content_type:
                raise ScrapingError("destination did not return HTML")
            body = await self._read_bounded(response, request.max_response_bytes)
            encoding = response.encoding or "utf-8"
            page_html = body.decode(encoding, errors="replace")
            data, evidence = (
                extract(page_html, request.extraction, base_url=current_url)
                if request.extraction is not None
                else ({}, {})
            )
            return ScrapeResult(
                requested_url=str(request.url),
                final_url=current_url,
                status_code=response.status_code,
                scraper="http",
                data=data,
                evidence=evidence,
                content_hash=content_hash(page_html),
                elapsed_seconds=time.monotonic() - started,
                html=page_html,
            )
        except httpx.HTTPStatusError as exc:
            raise ScrapingError(f"destination returned HTTP {response.status_code}") from exc
        finally:
            await response.aclose()
