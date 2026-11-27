import os

import pytest
from redis.asyncio import Redis

from crawlmind.scraping.rate_limit import ValkeyDomainRateLimiter

pytestmark = [pytest.mark.integration, pytest.mark.valkey]


async def test_two_clients_share_one_domain_rate_limit() -> None:
    url = os.getenv("CRAWLMIND_TEST_BROKER_URL")
    if not url:
        pytest.skip("CRAWLMIND_TEST_BROKER_URL is not configured")
    first_client = Redis.from_url(url)
    second_client = Redis.from_url(url)
    waits: list[float] = []

    async def record_wait(delay: float) -> None:
        waits.append(delay)

    try:
        await first_client.flushdb()
        first = ValkeyDomainRateLimiter(first_client, clock=lambda: 1_000, sleep=record_wait)
        second = ValkeyDomainRateLimiter(second_client, clock=lambda: 1_000, sleep=record_wait)
        await first.wait("Example.COM.", 2)
        await second.wait("example.com", 2)
        assert waits == [0.5]
    finally:
        await first_client.aclose()
        await second_client.aclose()
