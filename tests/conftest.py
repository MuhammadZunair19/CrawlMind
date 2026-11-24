from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest

from crawlmind.scraping.robots import AllowAllRobotsChecker
from crawlmind.scraping.security import UrlSafetyPolicy

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def fixture_dir() -> Path:
    return FIXTURES


@pytest.fixture
def test_policy() -> UrlSafetyPolicy:
    return UrlSafetyPolicy.for_tests()


@pytest.fixture
def allow_robots() -> AllowAllRobotsChecker:
    return AllowAllRobotsChecker()


@pytest.fixture
async def api_client() -> AsyncIterator[httpx.AsyncClient]:
    from crawlmind.main import create_app

    class ReadyDatabase:
        session_factory = None

        async def ping(self) -> bool:
            return True

        async def dispose(self) -> None:
            return None

    transport = httpx.ASGITransport(app=create_app(database=ReadyDatabase()))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client
