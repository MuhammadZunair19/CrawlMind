# CrawlMind

CrawlMind is a self-hosted, security-first web scraping and workflow automation platform. It supports protected scraping, versioned jobs, durable execution, recurring schedules, and optional local AI extraction.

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
- Atomic asynchronous submission through a PostgreSQL transactional outbox and Valkey/Celery.
- Idempotency keys, execution attempts, leases, heartbeats, fencing, persistent retries, cooperative cancellation, and dead letters.
- Dynamic IANA-timezone cron schedules with deduplicated occurrences, overlap skipping, and bounded misfire coalescing.
- Shared fail-closed domain rate limiting plus worker, queue, outbox, and automation monitoring.
- Optional Ollama schema and selector proposals, evidence-grounded AI and hybrid extraction, and an isolated AI queue.
- Optional offline Sentence Transformers embeddings, pgvector cosine search, and advisory duplicate suggestions.
- Opt-in selector recovery with contextual DOM fingerprints, approval, independent verification, and versioned rollback.
- Next.js workspace with Argon2id accounts, opaque browser sessions, resource ownership, and administrator-only infrastructure and audit views.
- React Flow workflow editor with immutable graphs, durable manual and scheduled runs, branching, node inspection, cancellation, and CSV and JSON outputs.
- Structured website monitoring using historical observations, optional encrypted notification channels, in-app delivery history, and four workflow templates.

Architecture and security decisions are documented in [Phase 1](docs/architecture/phase-1.md), [Phase 2](docs/architecture/phase-2.md), [Phase 3](docs/architecture/phase-3.md), [Phase 4](docs/architecture/phase-4.md), [Phase 5](docs/architecture/phase-5.md), [Phase 6](docs/architecture/phase-6.md), and [Phase 7](docs/architecture/phase-7.md).

## Workflow automation

In the signed-in workspace, open **Workflows** to build a pipeline or **Templates** to configure a sample for an owned job. **Monitoring** shows observed changes, field history and rules. **Notifications** shows in-app and optional Discord, Telegram, SMTP or HTTPS webhook deliveries. AI stays optional and is used through existing AI or hybrid job versions. [Builder and API inventory](docs/development/workflow-builder.md) · [Local demo](docs/development/workflow-demo.md) · [Security and credential rotation](docs/security/workflow-security.md) · [Benchmarks](docs/benchmarks/phase-7.md)

## Architecture

```mermaid
flowchart LR
  Client --> Web[Next.js on loopback]
  Web --> API[FastAPI and ownership checks]
  API --> Jobs[Job/version service]
  API --> DB[(PostgreSQL + outbox)]
  Outbox[Outbox dispatcher] --> DB
  Outbox --> Valkey[(Valkey)]
  Beat[Celery Beat] --> Valkey
  Valkey --> Workers[Celery workers]
  Workers --> Scrapers[HTTPX / Playwright]
  Scrapers --> Safety[URL + robots + resource policy]
  Workers --> Normalize[Normalization + hashes]
  Workers --> Recovery[Selector recovery]
  Recovery --> DB
  Jobs & Workers & Normalize --> DB
  DB --> Export[Bounded CSV / JSON]
```

The Compose browser entry point is `http://127.0.0.1:3000`. Public registration defaults to disabled. The operator creates the initial administrator, and legacy resources need explicit assignment. [Authentication and HTTPS](docs/security/authentication.md) · [Authorization and legacy ownership](docs/security/authorization.md)

## Technology versions

Direct Python dependencies are pinned in `pyproject.toml`, including Python 3.12, Celery 5.7.0, redis-py 8.2.0, croniter 7.0.0, FastAPI 0.121.3, SQLAlchemy 2.0.58, asyncpg 0.32.0, and Alembic 1.20.1. Compose pins PostgreSQL 17.7 and Valkey 9.2.0 Alpine.

## Windows development

Use Python 3.12, Node 24, and Docker Desktop. Run production worker processes in the Linux Compose containers. A native `--pool=solo --concurrency=1` worker is intended for debugging. [Frontend setup](docs/development/frontend-setup.md)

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
uvicorn crawlmind.main:app --host 127.0.0.1 --port 8000 --reload --no-access-log --no-proxy-headers
```

Open [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs). Liveness remains available during a database outage; readiness returns HTTP 503.

## Docker Compose

Set a non-default password in `.env`, then start the complete automation stack:

```powershell
Copy-Item .env.example .env
docker compose up --build --wait
docker compose exec api python -m crawlmind.auth.cli create-admin --email operator@example.com --name "Local operator"
Invoke-RestMethod http://127.0.0.1:3000/api/health
docker compose up -d --scale worker=3
docker compose logs -f worker
docker compose logs -f beat
docker compose ps
```

The web service binds to `127.0.0.1:3000`, with the API, PostgreSQL, and Valkey inside Compose. A one-shot migration service runs `alembic upgrade head` before the API starts. Sign in through the browser after bootstrapping the operator. PostgreSQL and Valkey use separate persistent volumes. [Verified fixtures and local walkthrough](docs/development/demo-guide.md)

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

Sign in to the local Compose instance before issuing account-scoped API requests. Preserve the returned session and send the CSRF token on writes.

```powershell
$origin = 'http://127.0.0.1:3000'
$credential = Get-Credential -Message 'CrawlMind account'
$login = @{ email = $credential.UserName; password = $credential.GetNetworkCredential().Password } | ConvertTo-Json
Invoke-RestMethod -Method Post "$origin/api/v1/auth/login" -SessionVariable crawlSession `
  -Headers @{ Origin = $origin } -ContentType application/json -Body $login | Out-Null
Remove-Variable login, credential
$writeHeaders = @{ Origin = $origin; 'X-CSRF-Token' = $crawlSession.Cookies.GetCookies([uri]$origin)['crawlmind_csrf'].Value }
```

Create a job.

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
$job = Invoke-RestMethod -Method Post "$origin/api/v1/jobs" -WebSession $crawlSession -Headers $writeHeaders -ContentType application/json -Body $body
$submission = Invoke-RestMethod -Method Post "$origin/api/v1/jobs/$($job.id)/enqueue" -WebSession $crawlSession -Headers ($writeHeaders + @{'Idempotency-Key' = [guid]::NewGuid().ToString()})
Invoke-RestMethod "$origin$($submission.status_url)" -WebSession $crawlSession
Invoke-RestMethod "$origin/api/v1/runs/$($submission.run_id)/records" -WebSession $crawlSession
```

The recommended endpoint is `POST /jobs/{id}/enqueue`, which returns HTTP 202. Reusing an idempotency key with the same immutable version returns the existing run; conflicting reuse returns HTTP 409. `POST /jobs/{id}/run` remains a bounded synchronous compatibility endpoint and uses the same attempt/lease/fencing coordinator.

Create a recurring schedule:

```powershell
$schedule = @{
  job_id = $job.id
  name = "Every six hours"
  cron_expression = "0 */6 * * *"
  timezone = "Asia/Karachi"
  overlap_policy = "skip"
  misfire_policy = "coalesce"
} | ConvertTo-Json
Invoke-RestMethod -Method Post "$origin/api/v1/schedules" -WebSession $crawlSession -Headers $writeHeaders -ContentType application/json -Body $schedule
```

Exports use persisted data:

```powershell
Invoke-WebRequest "$origin/api/v1/records/export?format=csv&job_id=$($job.id)" -WebSession $crawlSession -OutFile records.csv
Invoke-WebRequest "$origin/api/v1/records/export?format=json&job_id=$($job.id)" -WebSession $crawlSession -OutFile records.json
```

`DELETE /api/v1/jobs/{id}` archives and disables a job. It does not delete versions, runs, records, or observations.

## Optional local AI

The default stack starts with deterministic extraction and requires no inference server or model weights. To use a local model, follow the [Windows and Docker setup](docs/development/local-ai-setup.md). The [benchmark report](docs/benchmarks/phase-4.md) distinguishes fixture checks from real inference.

All endpoint paths below are under `/api/v1`.

| Method | Path | Purpose |
|---|---|---|
| GET | `/ai/status`, `/ai/models`, `/ai/metrics` | Local model metadata, availability, and usage |
| POST | `/ai/schema/generate` | Draft field definitions from plain language |
| POST | `/ai/selectors/generate` | Generate and verify selector candidates on a permitted URL |
| POST | `/ai/extract` | Run deterministic, AI, or hybrid extraction on a permitted URL |
| GET | `/ai/operations`, `/ai/operations/{id}` | Paginated history or an individual result |
| POST | `/ai/operations/{id}/cancel` | Request cooperative cancellation |
| GET | `/ai/proposals/{id}` | Read a schema or selector proposal by operation ID |
| POST | `/records/{id}/embedding` | Queue an embedding for selected fields |
| GET | `/records/{id}/similar?fields=title` | Current same-job cosine similarity candidates |

Operation submissions return `202` with an ID and `status_url`. Job configuration uses `extraction_strategy`, `ai_fields`, and `ai_allow_fallback`. Submit AI job versions through `/jobs/{id}/enqueue`. Review proposals and apply them through ordinary job creation or version updates. Keep the API on loopback or a trusted network.

## Selector recovery

Enable recovery for a deterministic job. For repeated records, choose stable identity fields and use `configuration.record_container` to scope field selectors to each record. A successful run records context profiles, and a later eligible extraction failure queues a recovery attempt. The default behavior for an existing job is `disabled`. Select `suggest_only` for review or explicitly opt into `auto_recover` for narrow, well-supported changes.

| Method | Path under `/api/v1` |
|---|---|
| GET, PATCH | `/jobs/{job_id}/recovery-policy` |
| POST | `/runs/{run_id}/recover` |
| GET | `/recovery-attempts`, `/recovery-attempts/{attempt_id}` |
| GET | `/recovery-attempts/{attempt_id}/candidates`, `/recovery-attempts/{attempt_id}/events` |
| POST | `/recovery-attempts/{attempt_id}/approve`, `/recovery-attempts/{attempt_id}/reject` |
| POST | `/recovery-attempts/{attempt_id}/cancel`, `/recovery-attempts/{attempt_id}/retry` |
| POST | `/jobs/{job_id}/versions/{version}/restore` |
| GET | `/recovery/metrics` |

Recovery and approval submissions return HTTP 202 and a persistent status URL. The approval body is `{"candidate_id":"<UUID>"}`. The promoted version is verified by a separate run. Automatic rollback copies the previously profiled configuration into a new version if the promoted version remains current. [Architecture](docs/architecture/phase-5.md) · [Local fixture demo](docs/development/self-healing-demo.md) · [Benchmark](docs/benchmarks/phase-5.md)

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
docker compose --profile test up -d --build --wait postgres-test valkey-test
$env:CRAWLMIND_TEST_DATABASE_URL = "postgresql+asyncpg://crawlmind_test:crawlmind-test-only@127.0.0.1:55432/crawlmind_test"
$env:CRAWLMIND_TEST_BROKER_URL = "redis://127.0.0.1:56379/15"
pytest
docker compose --profile test stop postgres-test valkey-test
```

They exercise upgrade/downgrade, CRUD/version immutability, archive behavior, successful/failed/partial execution, duplicate and changed records, concurrent upserts, provenance, rollback, conflicts, pagination, exports, and readiness. They never use SQLite or public websites.

## Security and limitations

- Job settings can narrow but cannot widen global URL, robots, timeout, rate, page, depth, concurrency, or response-size policies.
- SQL statements use SQLAlchemy-bound values; filter and sort fields are allowlisted.
- CSV formulas are neutralized, export filenames are fixed, and record/byte limits prevent unbounded exports.
- Database credentials are environment-provided and must never be committed or logged.
- Distributed delivery is at least once, not exactly once. PostgreSQL claims, leases, fencing, and idempotent persistence provide correctness under duplicate delivery.
- A PostgreSQL outage stops submission and authoritative execution coordination. A Valkey outage leaves submissions durable in the outbox and distributed rate limiting fails closed until recovery.
- Native Windows prefork workers are unsupported; use the Linux Compose worker. Cancellation of an in-flight bounded network/browser operation is observed at the next safe boundary.
- Identity falls back to canonical source URL when no identity fields are configured. Jobs extracting multiple logical records per page should configure reliable identity fields.
- Application SSRF checks cannot fully eliminate the DNS resolution-to-connect race. Production worker egress controls remain required.

See [PLAN.md](PLAN.md), [PROGRESS.md](PROGRESS.md), and [AGENTS.md](AGENTS.md) for scope and actual verification status.

Licensed under the MIT License.

