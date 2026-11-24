import httpx

from crawlmind.main import create_app


class UnavailableDatabase:
    session_factory = None

    async def ping(self) -> bool:
        return False

    async def dispose(self) -> None:
        return None


async def test_readiness_fails_without_disclosing_database_details() -> None:
    app = create_app(database=UnavailableDatabase())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get("/api/v1/health/ready")

    assert response.status_code == 503
    assert response.json() == {"status": "not_ready", "version": "0.1.0"}
