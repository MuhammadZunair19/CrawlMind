import httpx
import pytest


@pytest.mark.parametrize(
    "path,status", [("health", "ok"), ("health/live", "alive"), ("health/ready", "ready")]
)
async def test_health_endpoints_have_version_and_correlation_id(
    api_client: httpx.AsyncClient, path: str, status: str
) -> None:
    response = await api_client.get(f"/api/v1/{path}", headers={"X-Correlation-ID": "test-id"})

    assert response.status_code == 200
    assert response.json() == {"status": status, "version": "0.1.0"}
    assert response.headers["X-Correlation-ID"] == "test-id"
