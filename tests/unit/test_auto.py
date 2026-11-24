import pytest

from crawlmind.scraping.auto import AutomaticScraper
from crawlmind.scraping.errors import ExtractionValidationError
from crawlmind.scraping.models import (
    ExtractionField,
    ExtractionSchema,
    RenderMode,
    ScrapeRequest,
    ScrapeResult,
)


def request(mode: RenderMode = RenderMode.AUTO) -> ScrapeRequest:
    return ScrapeRequest(
        url="https://example.com/",
        render_mode=mode,
        extraction=ExtractionSchema(fields=[ExtractionField(name="value", selector="p")]),
    )


def result(scraper: str, html: str = "<p>ok</p>") -> ScrapeResult:
    return ScrapeResult(
        requested_url="https://example.com/",
        final_url="https://example.com/",
        status_code=200,
        scraper=scraper,
        data={"value": "ok"},
        evidence={},
        content_hash="a" * 64,
        elapsed_seconds=0,
        html=html,
    )


class StubScraper:
    def __init__(self, response: ScrapeResult | Exception) -> None:
        self.response = response
        self.calls = 0

    async def scrape(self, _request: ScrapeRequest) -> ScrapeResult:
        self.calls += 1
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


async def test_auto_prefers_http_for_complete_static_page() -> None:
    http = StubScraper(result("http"))
    browser = StubScraper(result("browser"))

    resolved = await AutomaticScraper(http, browser).scrape(request())

    assert resolved.scraper == "http"
    assert browser.calls == 0


@pytest.mark.parametrize(
    "http_response",
    [
        result("http", '<div id="app"></div><script src="app.js"></script>'),
        ExtractionValidationError("missing rendered field"),
    ],
)
async def test_auto_escalates_when_rendering_is_justified(
    http_response: ScrapeResult | Exception,
) -> None:
    http = StubScraper(http_response)
    browser = StubScraper(result("browser"))

    resolved = await AutomaticScraper(http, browser).scrape(request())

    assert resolved.scraper == "browser"
    assert browser.calls == 1
