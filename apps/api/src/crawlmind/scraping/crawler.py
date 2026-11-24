"""Bounded breadth-first same-domain crawler and pagination helper."""

from collections import deque
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from crawlmind.scraping.base import Scraper
from crawlmind.scraping.errors import UnsafeUrlError
from crawlmind.scraping.models import CrawlRequest, CrawlResult
from crawlmind.scraping.security import normalize_url


class Crawler:
    def __init__(self, scraper: Scraper) -> None:
        self._scraper = scraper

    async def crawl(self, request: CrawlRequest) -> CrawlResult:
        start = normalize_url(str(request.scrape.url))
        start_host = urlsplit(start).hostname
        queue: deque[tuple[str, int]] = deque([(start, 0)])
        seen: set[str] = set()
        pages = []
        errors: dict[str, str] = {}
        while queue and len(seen) < request.max_pages:
            url, depth = queue.popleft()
            if url in seen:
                continue
            seen.add(url)
            try:
                scrape_request = request.scrape.model_copy(update={"url": url})
                result = await self._scraper.scrape(scrape_request)
                pages.append(result)
            except Exception as exc:
                errors[url] = f"{type(exc).__name__}: {exc}"
                continue
            if depth >= request.max_depth:
                continue
            soup = BeautifulSoup(result.html, "lxml")
            for tag in soup.select(request.link_selector):
                href = tag.get("href")
                if not isinstance(href, str):
                    continue
                try:
                    target = normalize_url(href, base_url=result.final_url)
                except (UnsafeUrlError, ValueError):
                    target = None
                if target is None:
                    continue
                if request.same_domain and urlsplit(target).hostname != start_host:
                    continue
                if target not in seen:
                    queue.append((target, depth + 1))
        return CrawlResult(pages=pages, errors=errors)
