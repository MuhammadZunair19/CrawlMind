"""Playwright scraper with request interception and deterministic cleanup."""

import time
from contextlib import suppress
from typing import Any

from crawlmind.scraping.browser_proxy import BrowserProxy
from crawlmind.scraping.errors import BrowserUnavailableError, RobotsDeniedError, ScrapingError
from crawlmind.scraping.extraction import content_hash, extract
from crawlmind.scraping.models import ScrapeRequest, ScrapeResult
from crawlmind.scraping.rate_limit import DomainRateLimiter, RateLimiter
from crawlmind.scraping.robots import RobotsChecker
from crawlmind.scraping.security import UrlSafetyPolicy


class BrowserScraper:
    def __init__(
        self,
        policy: UrlSafetyPolicy,
        *,
        robots: RobotsChecker,
        user_agent: str = "CrawlMind/0.1",
        playwright_factory: Any | None = None,
        rate_limiter: RateLimiter | None = None,
    ) -> None:
        self._policy = policy
        self._robots = robots
        self._user_agent = user_agent
        self._playwright_factory = playwright_factory
        self._rate_limiter = rate_limiter or DomainRateLimiter()

    async def scrape(self, request: ScrapeRequest) -> ScrapeResult:
        started = time.monotonic()
        destination = await self._policy.validate(str(request.url))
        await self._rate_limiter.wait(destination.host, request.requests_per_second)
        if request.respect_robots_txt and not await self._robots.allowed(
            destination.url, self._user_agent, request.timeout_seconds
        ):
            raise RobotsDeniedError("robots.txt disallows this URL")

        if self._playwright_factory is None:
            from playwright.async_api import async_playwright

            factory = async_playwright
        else:
            factory = self._playwright_factory
        playwright = browser = context = page = None
        proxy = BrowserProxy(
            self._policy, timeout=request.timeout_seconds, max_bytes=request.max_response_bytes
        )
        try:
            proxy_url = await proxy.start()
            playwright = await factory().start()
            browser = await playwright.chromium.launch(
                headless=True,
                proxy={"server": proxy_url, "bypass": "<-loopback>"},
                args=[
                    "--disable-quic",
                    "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                ],
            )
            context = await browser.new_context(
                user_agent=self._user_agent,
                accept_downloads=False,
                service_workers="block",
            )
            page = await context.new_page()

            async def safe_route(route: Any) -> None:
                resource_url = route.request.url
                if resource_url.startswith(("data:", "blob:", "about:")):
                    await route.continue_()
                    return
                try:
                    await self._policy.validate(resource_url)
                except Exception:
                    await route.abort("blockedbyclient")
                    return
                await route.continue_()

            await page.route("**/*", safe_route)

            async def reject_websocket(socket: Any) -> None:
                await socket.close()

            await context.route_web_socket("**/*", reject_websocket)
            response = await page.goto(
                destination.url,
                wait_until="domcontentloaded",
                timeout=request.timeout_seconds * 1000,
            )
            if response is None:
                raise ScrapingError("browser navigation returned no response")
            if response.status >= 400:
                raise ScrapingError(f"destination returned HTTP {response.status}")
            final = await self._policy.validate(page.url)
            if request.wait_for_selector:
                await page.wait_for_selector(
                    request.wait_for_selector, timeout=request.timeout_seconds * 1000
                )
            page_html = await page.content()
            if len(page_html.encode("utf-8")) > request.max_response_bytes:
                from crawlmind.scraping.errors import ResponseTooLargeError

                raise ResponseTooLargeError("rendered page exceeds configured limit")
            data, evidence = (
                extract(page_html, request.extraction, base_url=final.url)
                if request.extraction is not None
                else ({}, {})
            )
            return ScrapeResult(
                requested_url=str(request.url),
                final_url=final.url,
                status_code=response.status,
                scraper="browser",
                data=data,
                evidence=evidence,
                content_hash=content_hash(page_html),
                elapsed_seconds=time.monotonic() - started,
                html=page_html,
            )
        except (ScrapingError, RobotsDeniedError):
            raise
        except Exception as exc:
            message = str(exc).lower()
            if "executable doesn't exist" in message or "browserType.launch".lower() in message:
                raise BrowserUnavailableError(
                    "Playwright Chromium is not installed; run `playwright install chromium`"
                ) from exc
            raise ScrapingError("browser scrape failed") from exc
        finally:
            if page is not None:
                with suppress(Exception):
                    await page.close()
            if context is not None:
                with suppress(Exception):
                    await context.close()
            if browser is not None:
                with suppress(Exception):
                    await browser.close()
            if playwright is not None:
                with suppress(Exception):
                    await playwright.stop()
            await proxy.aclose()
