"""Automatic selection that prefers HTTP and escalates only when justified."""

import re

from crawlmind.scraping.base import Scraper
from crawlmind.scraping.errors import ExtractionValidationError
from crawlmind.scraping.models import RenderMode, ScrapeRequest, ScrapeResult

_JS_APP_SIGNALS = re.compile(
    r'<(?:div|main)[^>]+id=["\'](?:root|app|__next)["\'][^>]*>\s*</(?:div|main)>|'
    r"__NEXT_DATA__|data-reactroot",
    re.IGNORECASE,
)


class AutomaticScraper:
    def __init__(self, http_scraper: Scraper, browser_scraper: Scraper) -> None:
        self._http = http_scraper
        self._browser = browser_scraper

    async def scrape(self, request: ScrapeRequest) -> ScrapeResult:
        if request.render_mode is RenderMode.BROWSER:
            return await self._browser.scrape(request)
        if request.render_mode is RenderMode.HTTP:
            return await self._http.scrape(request)
        try:
            result = await self._http.scrape(request)
        except ExtractionValidationError:
            return await self._browser.scrape(request)
        if _JS_APP_SIGNALS.search(result.html):
            return await self._browser.scrape(request)
        return result
