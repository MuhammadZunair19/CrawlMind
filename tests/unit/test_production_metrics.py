import secrets

import httpx

from crawlmind.config import Settings
from crawlmind.main import create_app


async def test_metrics_require_explicit_enablement() -> None:
    app = create_app(Settings())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://app"
    ) as client:
        assert (await client.get("/internal/metrics")).status_code == 404


async def test_metrics_are_protected_and_do_not_label_user_paths() -> None:
    token = secrets.token_hex(32)
    app = create_app(Settings(metrics_enabled=True, metrics_token=token))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://app"
    ) as client:
        assert (await client.get("/internal/metrics")).status_code == 401
        assert (
            await client.get("/private-key-canary?record=private-record-canary")
        ).status_code == 404
        assert (await client.get("/api/v1/health/live")).status_code == 200
        metrics = await client.get(
            "/internal/metrics", headers={"Authorization": f"Bearer {token}"}
        )
        assert metrics.status_code == 200
        assert metrics.headers["cache-control"] == "no-store"
        assert "crawlmind_database_up 0.0" in metrics.text
        assert "crawlmind_broker_up 0.0" in metrics.text
        assert 'route="/api/v1/health/live"' in metrics.text
        assert 'route="unmatched"' in metrics.text
        assert "private-key-canary" not in metrics.text
        assert "private-record-canary" not in metrics.text
        assert token not in metrics.text
