"""Run the opt-in catalog demo through the disposable fixture API."""

import argparse
import asyncio
from getpass import getpass
from typing import Any
from uuid import uuid4

import httpx

from crawlmind.auth.security import CSRF_COOKIE

API = "http://127.0.0.1:8830"
ORIGIN = "http://127.0.0.1:3030"


async def request(client: httpx.AsyncClient, method: str, path: str, **values: Any) -> Any:
    response = await client.request(method, path, **values)
    if response.is_error:
        body = response.json()
        code = body.get("error", {}).get("code", "request_failed")
        raise RuntimeError(f"{method} {path} returned {response.status_code} ({code})")
    return response.json() if response.content else None


async def wait_state(client: httpx.AsyncClient, path: str, state: str) -> dict[str, Any]:
    async with asyncio.timeout(55):
        while True:
            response = await request(client, "GET", path)
            if response["status"] == state:
                return dict(response)
            await asyncio.sleep(0.5)


async def run_demo(email: str, password: str) -> None:
    async with httpx.AsyncClient(base_url=API, headers={"Origin": ORIGIN}, trust_env=False) as http:
        await request(http, "POST", "/__fixture/scene/A_reference")
        data = {"email": email, "password": password}
        await request(
            http, "POST", "/api/v1/auth/register", json={**data, "display_name": "Catalog operator"}
        )
        await request(http, "POST", "/api/v1/auth/login", json=data)
        http.headers["X-CSRF-Token"] = http.cookies[CSRF_COOKIE]
        job = await request(
            http,
            "POST",
            "/api/v1/jobs",
            json={
                "name": "Catalog monitor",
                "description": "A repeatable catalog with a controlled selector change.",
                "target_url": f"{API}/__fixture/catalog",
                "configuration": {
                    "render_mode": "http",
                    "record_container": ".product",
                    "identity_fields": ["title"],
                    "field_formats": {"price": "money"},
                    "requests_per_second": 20,
                },
                "extraction_schema": {
                    "fields": [
                        {"name": "title", "selector": ".product-name"},
                        {"name": "price", "selector": ".product-price", "value_type": "number"},
                    ]
                },
                "recovery_policy": {"mode": "suggest_only"},
            },
        )
        name = job["id"]
        original = await request(http, "POST", f"/api/v1/jobs/{name}/enqueue")
        await wait_state(http, original["status_url"], "succeeded")
        inventory = await request(
            http,
            "POST",
            "/api/v1/jobs",
            json={
                "name": "Availability monitor",
                "target_url": f"{API}/__fixture/catalog",
                "configuration": {
                    "render_mode": "http",
                    "record_container": ".product",
                    "identity_fields": ["title"],
                    "requests_per_second": 20,
                },
                "extraction_schema": {
                    "fields": [
                        {"name": "title", "selector": ".product-name"},
                        {
                            "name": "availability",
                            "selector": ".availability",
                            "value_type": "boolean",
                        },
                    ],
                },
            },
        )
        inventory_run = await request(http, "POST", f"/api/v1/jobs/{inventory['id']}/enqueue")
        await wait_state(http, inventory_run["status_url"], "succeeded")
        schedule = await request(
            http,
            "POST",
            "/api/v1/schedules",
            json={
                "job_id": name,
                "name": "Catalog hourly",
                "cron_expression": "0 * * * *",
                "timezone": "UTC",
            },
        )
        triggered = await request(http, "POST", f"/api/v1/schedules/{schedule['id']}/trigger")
        await wait_state(http, f"/api/v1/runs/{triggered['last_run_id']}", "succeeded")
        await request(http, "POST", f"/api/v1/schedules/{schedule['id']}/disable")
        await request(http, "POST", "/__fixture/scene/B_classes")
        broken = await request(http, "POST", f"/api/v1/jobs/{name}/enqueue")
        await wait_state(http, broken["status_url"], "failed")
        proposed = await request(http, "POST", f"/api/v1/runs/{broken['run_id']}/recover")
        recovery = await wait_state(http, proposed["status_url"], "awaiting_approval")
        await request(http, "POST", "/api/v1/auth/logout")
        print(f"Sign in at {ORIGIN}/login with {email}")
        print(f"Review and approve the candidate at {ORIGIN}/recovery/{recovery['id']}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--email", default=f"catalog-demo-{uuid4().hex[:8]}@example.com")
    options = parser.parse_args()
    password = getpass("Choose a disposable demo password: ")
    if password != getpass("Repeat password: "):
        raise SystemExit("Passwords do not match")
    try:
        asyncio.run(run_demo(options.email, password))
    except (httpx.HTTPError, RuntimeError, TimeoutError):
        raise SystemExit("Demo did not complete. Check the disposable fixture services.") from None


if __name__ == "__main__":
    main()
