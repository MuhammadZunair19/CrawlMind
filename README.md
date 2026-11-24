# CrawlMind

CrawlMind is a self-hosted, security-first web scraping and workflow automation platform. The current repository contains **Phase 1 only**: the production-oriented API foundation and core scraping engine. Database jobs, distributed workers, local AI, selector recovery, authentication, workflows, and the dashboard remain intentionally deferred to the phases in [`PLAN.md`](PLAN.md).

## Implemented features

- FastAPI application factory with versioned liveness/readiness endpoints, OpenAPI, JSON logs, and correlation IDs.
- A typed scraper contract with bounded HTTP, Playwright, and automatic-selection implementations.
- CSS, XPath, HTML metadata, attribute, multi-value, typed URL/number/integer/boolean, and required-field extraction.
- Content hashing, URL normalization, same-domain breadth-first pagination/crawling, depth/page limits, and per-domain rate limiting.
- Manual redirect handling, robots.txt enforcement, retries with exponential backoff, request timeouts, response-size limits, and structured failures.
- SSRF controls for schemes, credentials, host allowlists, IP literals, all DNS answers, private/reserved/link-local/loopback ranges, metadata hosts, redirects, final browser URLs, and browser subresources.
- Controlled local fixtures and unit/integration/browser coverage.
- A rootless, capability-dropped Docker service and GitHub Actions quality gates.

## Architecture

```mermaid
flowchart TB
  Client --> API[FastAPI /api/v1]
  API --> Application[Application layer]
  Application --> Auto[Automatic scraper]
  Auto -->|default| HTTP[HTTPX scraper]
  Auto -->|rendering justified| Browser[Playwright scraper]
  HTTP & Browser --> Policy[URL safety policy]
  HTTP --> Robots[robots.txt cache]
  HTTP --> Limits[rate / retry / timeout / size]
  HTTP & Browser --> Extract[CSS / XPath / metadata extraction]
  Extract --> Validate[Pydantic-backed validation]
```

The scraper boundary is a Python `Protocol`; later job and worker services can depend on it without importing HTTP or browser internals. Production composition always uses the public-network policy. Localhost access exists only through an explicit `UrlSafetyPolicy.for_tests()` factory used by fixture tests.

See [`docs/architecture/phase-1.md`](docs/architecture/phase-1.md) for security decisions and residual risks.

## Pinned Phase 1 stack

The `pyproject.toml` pins the resolved Python 3.12 toolchain: FastAPI 0.121.3, Pydantic 2.12.4, HTTPX 0.28.1, Playwright 1.56.0, Scrapy 2.13.4, Beautiful Soup 4.14.2, lxml 6.0.2, Uvicorn 0.38.0, Ruff 0.14.6, mypy 1.18.2, and pytest 9.0.1. Exact pins make developer, CI, and image behavior reproducible; upgrades should be made as a tested set.

Scrapy is pinned as the high-volume crawling engine required by the product stack. Phase 1's bounded crawler uses the common scraper contract so security behavior stays identical; a Scrapy-backed distributed adapter is deferred until worker lifecycle and persistence arrive.

## Windows setup

Requirements: Python 3.12, Git, and optionally Docker Desktop.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
python -m playwright install chromium
Copy-Item .env.example .env
uvicorn crawlmind.main:app --reload
```

Open [http://localhost:8000/docs](http://localhost:8000/docs) or check:

```powershell
Invoke-RestMethod http://localhost:8000/api/v1/health/ready
```

If PowerShell blocks activation, call `.\.venv\Scripts\python.exe` and `.\.venv\Scripts\uvicorn.exe` directly; changing the machine execution policy is unnecessary.

## Docker setup

The Playwright base image includes the compatible browser system libraries.

```powershell
Copy-Item .env.example .env
docker compose build
docker compose up --wait
Invoke-RestMethod http://localhost:8000/api/v1/health
docker compose down
```

Only the API is included in Phase 1 Compose. PostgreSQL, pgvector, Valkey, Celery, Ollama, Prometheus, and Grafana are introduced when their owning phases are implemented.

## Scraper usage

Phase 1 intentionally exposes only health HTTP endpoints; persisted jobs and their REST endpoints belong to Phase 2. The engine is usable as a library:

```python
import asyncio

from crawlmind.scraping.http import HttpScraper
from crawlmind.scraping.models import ExtractionField, ExtractionSchema, ScrapeRequest
from crawlmind.scraping.security import UrlSafetyPolicy


async def main() -> None:
    request = ScrapeRequest(
        url="https://books.toscrape.com/",
        extraction=ExtractionSchema(
            fields=[ExtractionField(name="titles", selector="article.product_pod h3 a", attribute="title", multiple=True)]
        ),
    )
    async with HttpScraper(UrlSafetyPolicy()) as scraper:
        result = await scraper.scrape(request)
        print(result.data)


asyncio.run(main())
```

Use only sources you are authorized to scrape. The example is illustrative and is not used by tests.

## Verification

```powershell
.\.venv\Scripts\ruff.exe format --check .
.\.venv\Scripts\ruff.exe check .
.\.venv\Scripts\mypy.exe apps/api/src
.\.venv\Scripts\pytest.exe
```

Browser tests need the matching Chromium binary. Install it with `.\.venv\Scripts\playwright.exe install chromium`. All tests use controlled local HTML or deterministic in-process transports and require no paid API or public website.

## Security considerations

- CrawlMind permits only HTTP(S), rejects URL credentials, validates all resolved addresses, and rejects an entire DNS answer if any address is non-public.
- Every redirect is processed manually and revalidated. Browser navigation, final URLs, and subresources pass through the same policy; downloads and service workers are disabled.
- robots.txt is respected by default. An unavailable robots file denies access conservatively; explicit 4xx responses other than authorization denial mean no rules are present.
- Limits are enforced for timeout, retries, redirects, response bytes, crawl pages/depth, and request rate.
- Scraped HTML is parsed as data and never interpreted as instructions. Phase 1 has no feature that executes user or page-supplied code.
- Browser processes should run in an isolated container/network in deployment. Application validation reduces SSRF risk but is not a substitute for egress firewalling.

Never enable the test-only local-network policy in production. Destination allowlists can be configured with `CRAWLMIND_DESTINATION_ALLOWLIST`.

## Current limitations

- The API currently provides health/OpenAPI only; job CRUD and execution endpoints start in Phase 2.
- No database, durable history, exports, queue, schedules, AI, recovery, notifications, authentication, frontend, or metrics stack exists yet.
- DNS resolution is validated before connection, but application-level checks cannot fully eliminate the resolution-to-connect race. Production deployment should enforce worker egress at the network layer; a future transport can pin validated addresses while preserving TLS SNI.
- Browser response bodies are bounded after DOM serialization; network-level response-body interception will be hardened before untrusted multi-tenant execution.
- Scrapy is selected and pinned but its distributed runner is deferred until Phase 3 worker orchestration.

## Roadmap and status

- [`PLAN.md`](PLAN.md) defines all eight phases and acceptance criteria.
- [`PROGRESS.md`](PROGRESS.md) records actual commands, results, decisions, and known issues.
- [`AGENTS.md`](AGENTS.md) contains repository-wide engineering and security rules.

Licensed under the MIT License. See [`LICENSE`](LICENSE).

