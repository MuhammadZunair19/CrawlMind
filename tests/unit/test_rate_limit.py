from crawlmind.scraping.rate_limit import DomainRateLimiter


async def test_domain_rate_limit_waits_between_same_domain_requests() -> None:
    now = 0.0
    waits: list[float] = []

    def clock() -> float:
        return now

    async def sleep(seconds: float) -> None:
        nonlocal now
        waits.append(seconds)
        now += seconds

    limiter = DomainRateLimiter(clock=clock, sleep=sleep)
    await limiter.wait("example.com", 2)
    await limiter.wait("example.com", 2)

    assert waits == [0.5]
