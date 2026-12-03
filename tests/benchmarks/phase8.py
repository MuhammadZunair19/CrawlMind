"""Run a bounded, authenticated load sample against the disposable browser fixture stack."""

import argparse
import asyncio
import json
import os
import platform
from collections.abc import Awaitable, Callable
from datetime import datetime
from importlib.metadata import version
from math import ceil
from statistics import median
from time import perf_counter
from typing import Any
from uuid import uuid4

import httpx
from lxml.html import fromstring

from crawlmind.auth.security import CSRF_COOKIE
from crawlmind.scraping.browser import BrowserScraper
from crawlmind.scraping.http import HttpScraper
from crawlmind.scraping.models import ScrapeRequest
from crawlmind.scraping.robots import AllowAllRobotsChecker
from crawlmind.scraping.security import UrlSafetyPolicy


def summary(durations: list[float]) -> dict[str, float]:
    ordered = sorted(durations)
    return {
        "median_ms": round(median(ordered) * 1000, 2),
        "p95_ms": round(ordered[ceil(0.95 * len(ordered)) - 1] * 1000, 2),
        "p99_ms": round(ordered[ceil(0.99 * len(ordered)) - 1] * 1000, 2),
    }


async def request(
    client: httpx.AsyncClient, method: str, path: str, **kwargs: Any
) -> tuple[dict[str, Any], float]:
    start = perf_counter()
    response = await client.request(method, path, **kwargs)
    elapsed = perf_counter() - start
    response.raise_for_status()
    return response.json(), elapsed


async def wait(client: httpx.AsyncClient, path: str) -> dict[str, Any]:
    async with asyncio.timeout(55):
        while True:
            current, _ = await request(client, "GET", path)
            if current["status"] == "succeeded":
                return current
            if current["status"] in {"failed", "partial", "cancelled"}:
                raise RuntimeError("fixture execution did not succeed")
            await asyncio.sleep(0.25)


def seconds(record: dict[str, Any], start: str, end: str) -> float:
    return (
        datetime.fromisoformat(record[end]) - datetime.fromisoformat(record[start])
    ).total_seconds()


async def compare_scrapers(fixture_port: int) -> dict[str, Any]:
    target = f"http://127.0.0.1:{fixture_port}/__fixture/catalog"
    policy = UrlSafetyPolicy.for_tests()
    robots = AllowAllRobotsChecker()
    comparison: dict[str, Any] = {}
    for mode in ("http", "browser"):
        durations: list[float] = []
        records = 0
        started = perf_counter()
        async with HttpScraper(policy, robots=robots) as http:
            scraper = http if mode == "http" else BrowserScraper(policy, robots=robots)
            for _ in range(3):
                before = perf_counter()
                result = await scraper.scrape(
                    ScrapeRequest(url=target, requests_per_second=5, respect_robots_txt=False)
                )
                durations.append(perf_counter() - before)
                records += len(
                    fromstring(result.html).xpath('//article[contains(@class, "product")]')
                )
        elapsed = perf_counter() - started
        comparison[mode] = {
            "pages": 3,
            "records": records,
            "elapsed_seconds": round(elapsed, 3),
            "pages_per_minute": round(180 / elapsed, 2),
            "records_per_minute": round(records * 60 / elapsed, 2),
            **summary(durations),
        }
    return comparison


async def sample(
    concurrency: int, requests: int, operation: Callable[[int], Awaitable[float]]
) -> dict[str, Any]:
    begin = perf_counter()
    gate = asyncio.Semaphore(concurrency)

    async def limited(index: int) -> tuple[float | None, str | None]:
        async with gate:
            try:
                return await operation(index), None
            except httpx.HTTPStatusError as exc:
                return None, str(exc.response.status_code)
            except httpx.HTTPError:
                return None, "transport"

    results = await asyncio.gather(*(limited(index) for index in range(requests)))
    elapsed = perf_counter() - begin
    valid = [duration for duration, _ in results if duration is not None]
    error_statuses: dict[str, int] = {}
    for _, error in results:
        if error:
            error_statuses[error] = error_statuses.get(error, 0) + 1
    return {
        "requests": requests,
        "concurrency": concurrency,
        "seconds": round(elapsed, 3),
        "requests_per_second": round(requests / elapsed, 2),
        "errors": requests - len(valid),
        "error_statuses": error_statuses,
        **(summary(valid) if valid else {}),
    }


async def run(fixture_port: int, web_port: int, levels: list[int], requests: int) -> dict[str, Any]:
    origin = f"http://127.0.0.1:{web_port}"
    fixture = f"http://127.0.0.1:{fixture_port}"
    async with httpx.AsyncClient(
        base_url=fixture, headers={"Origin": origin}, trust_env=False, timeout=15
    ) as client:
        await request(client, "POST", "/__fixture/scene/A_reference")
        credentials = {"email": f"benchmark-{uuid4().hex}@example.com", "password": uuid4().hex}
        await request(
            client,
            "POST",
            "/api/v1/auth/register",
            json={**credentials, "display_name": "Fixture benchmark"},
        )
        await request(client, "POST", "/api/v1/auth/login", json=credentials)
        client.headers["X-CSRF-Token"] = client.cookies[CSRF_COOKIE]

        async def create_job(name: str) -> dict[str, Any]:
            job, _ = await request(
                client,
                "POST",
                "/api/v1/jobs",
                json={
                    "name": name,
                    "target_url": f"{fixture}/__fixture/catalog",
                    "configuration": {
                        "render_mode": "http",
                        "record_container": ".product",
                        "identity_fields": ["title"],
                        "field_formats": {"price": "money"},
                    },
                    "extraction_schema": {
                        "fields": [
                            {"name": "title", "selector": ".product-name"},
                            {"name": "price", "selector": ".product-price", "value_type": "number"},
                        ]
                    },
                },
            )
            return job

        job = await create_job("Phase 8 benchmark")
        job_path = f"/api/v1/jobs/{job['id']}/enqueue"
        workflow, _ = await request(
            client,
            "POST",
            "/api/v1/workflows",
            json={
                "name": "Phase 8 benchmark",
                "graph": {
                    "nodes": [
                        {"id": "start", "type": "manual_trigger", "name": "Start"},
                        {
                            "id": "scrape",
                            "type": "scrape_job",
                            "name": "Scrape",
                            "config": {"job_id": job["id"]},
                        },
                        {"id": "csv", "type": "csv", "name": "CSV"},
                    ],
                    "edges": [
                        {"id": "a", "source": "start", "target": "scrape"},
                        {"id": "b", "source": "scrape", "target": "csv"},
                    ],
                },
            },
        )
        job_submit: list[float] = []
        workflow_submit: list[float] = []
        queue_wait: list[float] = []
        execution: list[float] = []
        workflow_time: list[float] = []
        pages = records = 0
        workload_start = perf_counter()
        for _ in range(3):
            submitted, elapsed = await request(client, "POST", job_path)
            job_submit.append(elapsed)
            run_path = submitted["status_url"]
            result = await wait(client, run_path)
            queue_wait.append(seconds(result, "queued_at", "started_at"))
            execution.append(seconds(result, "started_at", "finished_at"))
            pages += result["pages_processed"]
            records += result["records_extracted"]
            submitted, elapsed = await request(
                client, "POST", f"/api/v1/workflows/{workflow['id']}/execute"
            )
            workflow_submit.append(elapsed)
            result = await wait(client, f"/api/v1/workflow-runs/{submitted['id']}")
            workflow_time.append(seconds(result, "started_at", "finished_at"))
        workload_seconds = perf_counter() - workload_start
        paths = ("/api/v1/dashboard/overview", "/api/v1/records?page=1&page_size=10", run_path)

        async def read(index: int) -> float:
            _, elapsed = await request(client, "GET", paths[index % len(paths)])
            return elapsed

        async def scrape(path: str) -> float:
            submitted, _ = await request(client, "POST", path)
            start = perf_counter()
            await wait(client, submitted["status_url"])
            return perf_counter() - start

        stages = [await sample(level, requests, read) for level in levels]
        duplicate_sample = await sample(2, 4, lambda _: scrape(job_path))
        fixture_jobs = [await create_job(f"Concurrent fixture {index}") for index in range(4)]
        concurrent_scrapes = await sample(
            2, 4, lambda index: scrape(f"/api/v1/jobs/{fixture_jobs[index]['id']}/enqueue")
        )
    return {
        "platform": platform.platform(),
        "processor": platform.processor(),
        "logical_cpus": os.cpu_count(),
        "python": platform.python_version(),
        "httpx": version("httpx"),
        "fixture_pages": pages,
        "fixture_records": records,
        "serial_workload_seconds": round(workload_seconds, 2),
        "job_submission": summary(job_submit),
        "workflow_submission": summary(workflow_submit),
        "job_queue_wait": summary(queue_wait),
        "job_execution": summary(execution),
        "workflow_execution": summary(workflow_time),
        "api_reads": stages,
        "fixture_scraping_sample": concurrent_scrapes,
        "same_job_overlap_sample": duplicate_sample,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture-port", type=int, default=8830)
    parser.add_argument("--web-port", type=int, default=3030)
    parser.add_argument("--requests", type=int, default=30)
    parser.add_argument("--high-load", action="store_true", help="Include the 8-client level")
    parser.add_argument(
        "--scraper-comparison", action="store_true", help="Sample three pages per engine"
    )
    args = parser.parse_args()
    if not 3 <= args.requests <= 50:
        parser.error("choose between 3 and 50 requests per level")
    levels = [1, 2, 4, 8] if args.high_load else [1, 2, 4]
    report = asyncio.run(run(args.fixture_port, args.web_port, levels, args.requests))
    if args.scraper_comparison:
        report["scraper_engine_comparison"] = asyncio.run(compare_scrapers(args.fixture_port))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
