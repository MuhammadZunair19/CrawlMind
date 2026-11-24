import httpx

from crawlmind.scraping.robots import HttpRobotsChecker
from crawlmind.scraping.security import UrlSafetyPolicy


async def public_resolver(_host: str, _port: int) -> set[str]:
    return {"93.184.216.34"}


async def test_robots_rules_are_parsed_and_cached() -> None:
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, text="User-agent: *\nDisallow: /private")

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    checker = HttpRobotsChecker(client, UrlSafetyPolicy(resolver=public_resolver))

    assert await checker.allowed("https://example.com/public", "CrawlMind", 1)
    assert not await checker.allowed("https://example.com/private/data", "CrawlMind", 1)
    assert calls == 1
    await client.aclose()


async def test_robots_network_failure_denies() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("unavailable", request=request)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    checker = HttpRobotsChecker(client, UrlSafetyPolicy(resolver=public_resolver))

    assert not await checker.allowed("https://example.com/page", "CrawlMind", 1)
    await client.aclose()
