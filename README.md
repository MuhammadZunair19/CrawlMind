# CrawlMind

CrawlMind is a self-hosted, security-first web scraping and workflow automation platform. Phases 1 and 2 provide the secure scraping engine plus PostgreSQL-backed jobs, immutable versions, bounded manual execution, persistent runs and records, exact deduplication, historical observations, and CSV/JSON exports.

Distributed workers, schedules, local AI, selector recovery, authentication, workflows, notifications, and the frontend remain intentionally deferred.

## Current capabilities

- FastAPI with OpenAPI, correlation IDs, structured application logs, liveness, and database-aware readiness.
- HTTPX and Playwright scrapers behind a typed interface, with automatic HTTP-first selection.
- CSS, XPath, metadata, attribute, multi-value, and typed extraction.
- robots.txt, SSRF/DNS/redirect/browser-route checks, rate limiting, retries, timeouts, response limits, and bounded concurrent crawling.
- Async SQLAlchemy 2 with asyncpg, pooled request sessions, graceful disposal, and PostgreSQL JSONB.
- Alembic upgrade/downgrade migration with immutable-version and run-transition triggers.
- Job CRUD with archival deletion semantics and atomic immutable configuration versions.
- Request-scoped manual execution with persisted failure states, conflict prevention, cancellation handling, and stale-run reconciliation.
- Deterministic normalization, SHA-256 identity/content hashes, atomic PostgreSQL upserts, and run-specific observations.
- Paginated/filterable/sortable jobs, runs, and records.
- Bounded CSV/JSON exports with stable ordering and spreadsheet-formula protection.

Architecture and security decisions are documented in [Phase 1](docs/architecture/phase-1.md) and [Phase 2](docs/architecture/phase-2.md).

## Architecture

```mermaid
flowchart LR
  Client --> API[FastAPI on loopback]
  API --> Jobs[Job/version service]
  API --> Runs[Manual execution service]
  Runs --> Scrapers[HTTPX / Playwright]
  Scrapers --> Safety[URL + robots + resource policy]
  Runs --> Normalize[Normalization + hashes]
  Jobs & Runs & Normalize --> DB[(PostgreSQL)]
  DB --> Export[Bounded CSV / JSON]
```

The API is an unauthenticated trusted-local application until Phase 6. Do not bind it to a public interface or place it on an untrusted network.

## Technology versions

Direct Python dependencies are pinned in `pyproject.toml`, including Python 3.12, FastAPI 0.121.3, Pydantic 2.12.4, SQLAlchemy 2.0.58, asyncpg 0.32.0, Alembic 1.20.1, HTTPX 0.28.1, Playwright 1.56.0, Scrapy 2.13.4, Beautiful Soup 4.14.2, and lxml 6.0.2. Docker Compose uses PostgreSQL 17.7 Alpine.

## Windows development

Requirements: Python 3.12 and either PostgreSQL or Docker Desktop.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
python -m playwright install chromium
Copy-Item .env.example .env
```

For a standalone PostgreSQL installation, set a local asyncpg URL and migrate:

```powershell
$env:CRAWLMIND_DATABASE_URL = "postgresql+asyncpg://crawlmind:password@127.0.0.1:5432/crawlmind"
alembic upgrade head
uvicorn crawlmind.main:app --host 127.0.0.1 --port 8000 --reload
```

Open [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs). Liveness remains available during a database outage; readiness returns HTTP 503.

## Docker Compose

Set a non-default password in `.env`, then start PostgreSQL and the API:

```powershell
Copy-Item .env.example .env
docker compose build
docker compose up --wait
Invoke-RestMethod http://127.0.0.1:8000/api/v1/health/ready
```

PostgreSQL is not published to the host. The API waits for database health, applies `alembic upgrade head`, and binds host exposure to `127.0.0.1:8000`. Database data persists in `crawlmind-postgres`.

Create a database backup inside the container and copy it out:

```powershell
docker compose exec postgres pg_dump -U crawlmind -d crawlmind -Fc -f /tmp/crawlmind.dump
docker compose cp postgres:/tmp/crawlmind.dump .\crawlmind.dump
```

Restore into a separately prepared empty database with `pg_restore`. To intentionally erase all local development data, stop the stack and run `docker compose down --volumes`; this is destructive and cannot be undone without a backup.

## Migrations

```powershell
alembic upgrade head
alembic current
alembic history
alembic upgrade head --sql
# Explicit rollback only after review:
alembic downgrade -1
```

The application never uses `create_all` and never performs automatic downgrades.

## API example

Create a job:

```powershell
$body = @{
  name = "Product monitor"
  target_url = "https://books.toscrape.com/"
  configuration = @{
    render_mode = "http"
    pagination = @{ link_selector = "li.next a"; max_pages = 3; crawl_depth = 2; same_domain = $true }
    request_timeout_seconds = 20
    retry_limit = 2
    requests_per_second = 1
    concurrency_limit = 2
    destination_allowlist = @("books.toscrape.com")
    identity_fields = @("title")
  }
  extraction_schema = @{
    fields = @(
      @{ name = "title"; selector = "article.product_pod h3 a"; attribute = "title"; required = $true }
      @{ name = "price"; selector = ".price_color"; required = $true }
    )
  }
} | ConvertTo-Json -Depth 10
$job = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/v1/jobs -ContentType application/json -Body $body
$run = Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/v1/jobs/$($job.id)/run"
Invoke-RestMethod "http://127.0.0.1:8000/api/v1/runs/$($run.id)/records"
```

Exports use persisted data:

```powershell
Invoke-WebRequest "http://127.0.0.1:8000/api/v1/records/export?format=csv&job_id=$($job.id)" -OutFile records.csv
Invoke-WebRequest "http://127.0.0.1:8000/api/v1/records/export?format=json&job_id=$($job.id)" -OutFile records.json
```

`DELETE /api/v1/jobs/{id}` archives and disables a job. It does not delete versions, runs, records, or observations.

## Testing

```powershell
ruff format --check .
ruff check .
mypy apps/api/src
pytest
python -m pip check
python -m compileall -q apps/api/src
docker compose config --quiet
```

PostgreSQL tests require an isolated database and refuse names not ending in `_test`:

```powershell
docker compose --profile test up -d --wait postgres-test
$env:CRAWLMIND_TEST_DATABASE_URL = "postgresql+asyncpg://crawlmind_test:crawlmind-test-only@127.0.0.1:55432/crawlmind_test"
pytest -m postgres
docker compose --profile test down
```

They exercise upgrade/downgrade, CRUD/version immutability, archive behavior, successful/failed/partial execution, duplicate and changed records, concurrent upserts, provenance, rollback, conflicts, pagination, exports, and readiness. They never use SQLite or public websites.

## Security and limitations

- Job settings can narrow but cannot widen global URL, robots, timeout, rate, page, depth, concurrency, or response-size policies.
- SQL statements use SQLAlchemy-bound values; filter and sort fields are allowlisted.
- CSV formulas are neutralized, export filenames are fixed, and record/byte limits prevent unbounded exports.
- Database credentials are environment-provided and must never be committed or logged.
- Manual executions are bounded but do not survive a process crash. Use `/api/v1/runs/reconcile-stale` after an interrupted process; durable workers arrive in Phase 3.
- Identity falls back to canonical source URL when no identity fields are configured. Jobs extracting multiple logical records per page should configure reliable identity fields.
- Application SSRF checks cannot fully eliminate the DNS resolution-to-connect race. Production worker egress controls remain required.

See [PLAN.md](PLAN.md), [PROGRESS.md](PROGRESS.md), and [AGENTS.md](AGENTS.md) for scope and actual verification status.

Licensed under the MIT License.

