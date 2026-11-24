from pathlib import Path

from pytest_httpserver import HTTPServer

from crawlmind.scraping.crawler import Crawler
from crawlmind.scraping.http import HttpScraper
from crawlmind.scraping.models import (
    CrawlRequest,
    ExtractionField,
    ExtractionSchema,
    ScrapeRequest,
)
from crawlmind.scraping.robots import AllowAllRobotsChecker
from crawlmind.scraping.security import UrlSafetyPolicy


async def test_local_fixture_pagination_is_bounded(
    httpserver: HTTPServer, fixture_dir: Path
) -> None:
    page1 = (fixture_dir / "catalog" / "page1.html").read_text(encoding="utf-8")
    page2 = (fixture_dir / "catalog" / "page2.html").read_text(encoding="utf-8")
    httpserver.expect_request("/catalog/page1.html").respond_with_data(
        page1, content_type="text/html"
    )
    httpserver.expect_request("/catalog/page2.html").respond_with_data(
        page2, content_type="text/html"
    )
    scraper = HttpScraper(
        UrlSafetyPolicy.for_tests(),
        robots=AllowAllRobotsChecker(),
    )
    crawl_request = CrawlRequest(
        scrape=ScrapeRequest(
            url=httpserver.url_for("/catalog/page1.html"),
            extraction=ExtractionSchema(
                fields=[ExtractionField(name="title", selector=".product h2")]
            ),
            respect_robots_txt=False,
            requests_per_second=100,
        ),
        link_selector="a.next[href]",
        max_depth=2,
        max_pages=2,
    )

    result = await Crawler(scraper).crawl(crawl_request)
    await scraper.aclose()

    assert [page.data["title"] for page in result.pages] == ["Alpha Book", "Beta Book"]
    assert result.errors == {}
