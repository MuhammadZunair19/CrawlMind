from pathlib import Path

import pytest
from pytest_httpserver import HTTPServer

from crawlmind.recovery.dom import Document, inspect_page
from crawlmind.recovery.engine import eligible_changes, rank_candidates
from crawlmind.recovery.evaluation import CONFIG, SCHEMA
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


@pytest.mark.browser
async def test_browser_preserves_fixture_redirects_through_checked_proxy(
    httpserver: HTTPServer,
) -> None:
    httpserver.expect_request("/redirect").respond_with_data(
        "", status=302, headers={"Location": "/final"}
    )
    httpserver.expect_request("/final").respond_with_data(
        "<main>Redirected fixture</main>", content_type="text/html"
    )
    scraper = BrowserScraper(UrlSafetyPolicy.for_tests(), robots=AllowAllRobotsChecker())
    result = await scraper.scrape(
        ScrapeRequest(url=httpserver.url_for("/redirect"), respect_robots_txt=False)
    )
    assert result.final_url == httpserver.url_for("/final")
    assert "Redirected fixture" in result.html


@pytest.mark.browser
async def test_recovery_uses_browser_rendered_record_boundaries(httpserver: HTTPServer) -> None:
    original = """<article class='product'><h2 class='product-name'>Lens A</h2>
    <span class='product-price'>$45</span><p class='availability'>In stock</p></article>
    <article class='product'><h2 class='product-name'>Lens B</h2>
    <span class='product-price'>$55</span><p class='availability'>Out of stock</p></article>"""
    changed = original.replace("product-price", "current-price")
    httpserver.expect_request("/recover-rendered").respond_with_data(
        f"""<main id='root'></main><script>
        document.querySelector('#root').innerHTML = `{changed}`;
        </script>""",
        content_type="text/html",
    )
    url = httpserver.url_for("/recover-rendered")
    scraper = BrowserScraper(UrlSafetyPolicy.for_tests(), robots=AllowAllRobotsChecker())
    rendered = await scraper.scrape(
        ScrapeRequest(url=url, wait_for_selector=".current-price", respect_robots_txt=False)
    )
    doc = Document(rendered.html, url)
    history = inspect_page(
        Document(original, url), SCHEMA, CONFIG.field_formats, ".product"
    ).profile
    assert history is not None and rendered.scraper == "browser"
    old = inspect_page(doc, SCHEMA, CONFIG.field_formats, ".product", history)
    diagnostic = eligible_changes(doc, old, SCHEMA, CONFIG, [history])
    ranked = rank_candidates(SCHEMA, CONFIG, [doc], [history], diagnostic, 3)
    assert not ranked.ambiguous
    best = ranked.candidates[0]
    recovered = inspect_page(doc, best.schema, CONFIG.field_formats, best.plan.container)
    assert [(row["title"], row["current_price"]) for row in recovered.records] == [
        ("Lens A", "45"),
        ("Lens B", "55"),
    ]
