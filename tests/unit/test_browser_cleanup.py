from typing import Any

from crawlmind.scraping.browser import BrowserScraper
from crawlmind.scraping.models import ExtractionField, ExtractionSchema, ScrapeRequest
from crawlmind.scraping.robots import AllowAllRobotsChecker
from crawlmind.scraping.security import UrlSafetyPolicy


async def public_resolver(_host: str, _port: int) -> set[str]:
    return {"93.184.216.34"}


class FakeResponse:
    status = 200


class FakeRequest:
    url = "http://127.0.0.1/private"


class FakeRoute:
    request = FakeRequest()

    def __init__(self, outcomes: list[str]) -> None:
        self.outcomes = outcomes

    async def continue_(self) -> None:
        self.outcomes.append("continued")

    async def abort(self, reason: str) -> None:
        self.outcomes.append(reason)


class FakePage:
    url = "https://example.com/"

    def __init__(self, closed: list[str], route_outcomes: list[str]) -> None:
        self.closed = closed
        self.route_outcomes = route_outcomes

    async def route(self, _pattern: str, handler: Any) -> None:
        await handler(FakeRoute(self.route_outcomes))

    async def goto(self, _url: str, **_kwargs: Any) -> FakeResponse:
        return FakeResponse()

    async def content(self) -> str:
        return "<html><p class='value'>rendered</p></html>"

    async def wait_for_selector(self, _selector: str, **_kwargs: Any) -> None:
        return None

    async def close(self) -> None:
        self.closed.append("page")


class FakeContext:
    def __init__(self, closed: list[str], route_outcomes: list[str]) -> None:
        self.closed = closed
        self.route_outcomes = route_outcomes

    async def new_page(self) -> FakePage:
        return FakePage(self.closed, self.route_outcomes)

    async def route_web_socket(self, _pattern: str, _handler: Any) -> None:
        return None

    async def close(self) -> None:
        self.closed.append("context")


class FakeBrowser:
    def __init__(self, closed: list[str], route_outcomes: list[str]) -> None:
        self.closed = closed
        self.route_outcomes = route_outcomes
        self.context_options: dict[str, Any] = {}

    async def new_context(self, **kwargs: Any) -> FakeContext:
        self.context_options.update(kwargs)
        assert kwargs["accept_downloads"] is False
        assert kwargs["service_workers"] == "block"
        return FakeContext(self.closed, self.route_outcomes)

    async def close(self) -> None:
        self.closed.append("browser")


class FakeChromium:
    def __init__(self, closed: list[str], route_outcomes: list[str]) -> None:
        self.closed = closed
        self.route_outcomes = route_outcomes

    async def launch(self, **_kwargs: Any) -> FakeBrowser:
        return FakeBrowser(self.closed, self.route_outcomes)


class FakePlaywright:
    def __init__(self, closed: list[str], route_outcomes: list[str]) -> None:
        self.chromium = FakeChromium(closed, route_outcomes)
        self.closed = closed

    async def stop(self) -> None:
        self.closed.append("playwright")


class FakeStarter:
    def __init__(self, closed: list[str], route_outcomes: list[str]) -> None:
        self.closed = closed
        self.route_outcomes = route_outcomes

    async def start(self) -> FakePlaywright:
        return FakePlaywright(self.closed, self.route_outcomes)


async def test_browser_result_and_every_resource_is_closed() -> None:
    closed: list[str] = []
    route_outcomes: list[str] = []

    def factory() -> FakeStarter:
        return FakeStarter(closed, route_outcomes)

    scraper = BrowserScraper(
        UrlSafetyPolicy(resolver=public_resolver),
        robots=AllowAllRobotsChecker(),
        playwright_factory=factory,
    )
    result = await scraper.scrape(
        ScrapeRequest(
            url="https://example.com/",
            extraction=ExtractionSchema(fields=[ExtractionField(name="value", selector=".value")]),
        )
    )

    assert result.data == {"value": "rendered"}
    assert route_outcomes == ["blockedbyclient"]
    assert closed == ["page", "context", "browser", "playwright"]
