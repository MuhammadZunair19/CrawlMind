"""Common scraper contract."""

from typing import Protocol

from crawlmind.scraping.models import ScrapeRequest, ScrapeResult


class Scraper(Protocol):
    async def scrape(self, request: ScrapeRequest) -> ScrapeResult:
        """Fetch, extract, and validate one page."""
        ...
