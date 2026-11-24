import httpx
import pytest

from crawlmind.scraping.errors import ResponseTooLargeError, ScrapingError, UnsafeUrlError
from crawlmind.scraping.http import HttpScraper
from crawlmind.scraping.models import ExtractionField, ExtractionSchema, RenderMode, ScrapeRequest
from crawlmind.scraping.rate_limit import DomainRateLimiter
from crawlmind.scraping.robots import AllowAllRobotsChecker
from crawlmind.scraping.security import UrlSafetyPolicy


async def public_resolver(_host: str, _port: int) -> set[str]:
    return {"93.184.216.34"}


def request(url: str = "https://example.com/") -> ScrapeRequest:
    return ScrapeRequest(
        url=url,
        render_mode=RenderMode.HTTP,
        extraction=ExtractionSchema(fields=[ExtractionField(name="title", selector="h1")]),
        respect_robots_txt=False,
        requests_per_second=100,
    )


def no_wait_limiter() -> DomainRateLimiter:
    return DomainRateLimiter(sleep=_no_sleep)


async def _no_sleep(_seconds: float) -> None:
    return None


async def test_static_scrape_and_redirect_are_validated() -> None:
    calls: list[str] = []

    def handler(incoming: httpx.Request) -> httpx.Response:
        calls.append(str(incoming.url))
        if incoming.url.path == "/":
            return httpx.Response(302, headers={"Location": "/final"})
        return httpx.Response(200, text="<h1>Hello</h1>", headers={"Content-Type": "text/html"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    scraper = HttpScraper(
        UrlSafetyPolicy(resolver=public_resolver),
        client=client,
        robots=AllowAllRobotsChecker(),
        rate_limiter=no_wait_limiter(),
        sleep=_no_sleep,
    )
    result = await scraper.scrape(request())
    await client.aclose()

    assert calls == ["https://example.com/", "https://example.com/final"]
    assert result.data == {"title": "Hello"}
    assert result.final_url == "https://example.com/final"
    assert result.scraper == "http"


async def test_redirect_to_private_address_is_rejected_before_request() -> None:
    calls = 0

    def handler(_incoming: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(302, headers={"Location": "http://127.0.0.1/admin"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    scraper = HttpScraper(
        UrlSafetyPolicy(resolver=public_resolver),
        client=client,
        robots=AllowAllRobotsChecker(),
        rate_limiter=no_wait_limiter(),
    )
    with pytest.raises(UnsafeUrlError):
        await scraper.scrape(request())
    await client.aclose()

    assert calls == 1


async def test_retries_transient_status() -> None:
    calls = 0

    def handler(_incoming: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls < 3:
            return httpx.Response(503)
        return httpx.Response(200, text="<h1>Recovered</h1>", headers={"Content-Type": "text/html"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    scraper = HttpScraper(
        UrlSafetyPolicy(resolver=public_resolver),
        client=client,
        robots=AllowAllRobotsChecker(),
        rate_limiter=no_wait_limiter(),
        sleep=_no_sleep,
    )
    result = await scraper.scrape(request())
    await client.aclose()

    assert calls == 3
    assert result.data["title"] == "Recovered"


async def test_timeout_is_bounded_and_reported() -> None:
    def handler(incoming: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("late", request=incoming)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    scraper = HttpScraper(
        UrlSafetyPolicy(resolver=public_resolver),
        client=client,
        robots=AllowAllRobotsChecker(),
        rate_limiter=no_wait_limiter(),
        sleep=_no_sleep,
    )
    with pytest.raises(ScrapingError, match="after 3 attempts"):
        await scraper.scrape(request())
    await client.aclose()


async def test_response_size_limit() -> None:
    def handler(_incoming: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"<h1>" + b"x" * 2000 + b"</h1>")

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    scraper = HttpScraper(
        UrlSafetyPolicy(resolver=public_resolver),
        client=client,
        robots=AllowAllRobotsChecker(),
        rate_limiter=no_wait_limiter(),
    )
    with pytest.raises(ResponseTooLargeError):
        await scraper.scrape(request().model_copy(update={"max_response_bytes": 1024}))
    await client.aclose()
