"""Bounded breadth-first same-domain crawler and pagination helper."""

import asyncio
from collections import deque
from collections.abc import Awaitable, Callable
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from crawlmind.scraping.base import Scraper
from crawlmind.scraping.errors import UnsafeUrlError
from crawlmind.scraping.models import CrawlRequest, CrawlResult, ScrapeResult
from crawlmind.scraping.security import normalize_url


class Crawler:
    def __init__(self, scraper: Scraper) -> None:
        self._scraper = scraper

    async def crawl(
        self,
        request: CrawlRequest,
        cancellation_check: Callable[[], Awaitable[bool]] | None = None,
    ) -> CrawlResult:
        start = normalize_url(str(request.scrape.url))
        if urlsplit(str(request.scrape.url)).username is not None:
            raise UnsafeUrlError("credentials in destination URLs are forbidden")
        start_host = urlsplit(start).hostname
        queue: deque[tuple[str, int]] = deque([(start, 0)])
        seen: set[str] = set()
        pages = []
        errors: dict[str, str] = {}

        async def fetch(
            url: str, depth: int
        ) -> tuple[str, int, ScrapeResult | None, Exception | None]:
            try:
                scrape_request = request.scrape.model_copy(update={"url": url})
                result = await self._scraper.scrape(scrape_request)
                return url, depth, result, None
            except Exception as exc:
                return url, depth, None, exc

        while queue and len(seen) < request.max_pages:
            if cancellation_check is not None and await cancellation_check():
                raise asyncio.CancelledError
            batch: list[tuple[str, int]] = []
            while queue and len(batch) < request.concurrency and len(seen) < request.max_pages:
                url, depth = queue.popleft()
                if url in seen:
                    continue
                seen.add(url)
                batch.append((url, depth))
            results = await asyncio.gather(*(fetch(url, depth) for url, depth in batch))
            if cancellation_check is not None and await cancellation_check():
                raise asyncio.CancelledError
            for url, depth, result, error in results:
                if error is not None:
                    errors[url] = f"{type(error).__name__}: {error}"
                    continue
                if result is None:
                    continue
                pages.append(result)
                if depth >= request.max_depth:
                    continue
                soup = BeautifulSoup(result.html, "lxml")
                for tag in soup.select(request.link_selector):
                    href = tag.get("href")
                    if not isinstance(href, str):
                        continue
                    try:
                        if urlsplit(urljoin(result.final_url, href)).username is not None:
                            continue
                        target = normalize_url(href, base_url=result.final_url)
                    except (UnsafeUrlError, ValueError):
                        target = None
                    if target is None:
                        continue
                    if request.same_domain and urlsplit(target).hostname != start_host:
                        continue
                    if (
                        target not in seen
                        and all(target != queued_url for queued_url, _ in queue)
                        and len(seen) + len(queue) < request.max_pages
                    ):
                        queue.append((target, depth + 1))
        return CrawlResult(pages=pages, errors=errors)
