from pathlib import Path

import pytest
from pytest_httpserver import HTTPServer

from crawlmind.scraping.browser import BrowserScraper
from crawlmind.scraping.models import ExtractionField, ExtractionSchema, ScrapeRequest
from crawlmind.scraping.robots import AllowAllRobotsChecker
from crawlmind.scraping.security import UrlSafetyPolicy


@pytest.mark.browser
async def test_javascript_rendered_fixture(httpserver: HTTPServer, fixture_dir: Path) -> None:
    rendered = (fixture_dir / "rendered.html").read_text(encoding="utf-8")
    httpserver.expect_request("/rendered.html").respond_with_data(
        rendered, content_type="text/html"
    )
    scraper = BrowserScraper(UrlSafetyPolicy.for_tests(), robots=AllowAllRobotsChecker())

    result = await scraper.scrape(
        ScrapeRequest(
            url=httpserver.url_for("/rendered.html"),
            wait_for_selector=".rendered",
            extraction=ExtractionSchema(
                fields=[ExtractionField(name="message", selector=".rendered")]
            ),
            respect_robots_txt=False,
        )
    )

    assert result.data == {"message": "JavaScript works"}
    assert result.scraper == "browser"
