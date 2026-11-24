# CrawlMind progress

## Current phase

Phase 2 — complete and verified on Windows with Python 3.12.2, PostgreSQL 17.7, and Docker Engine 29.7.2. Work stops here pending explicit approval for Phase 3.

## Phase 2 delivered

- Pinned SQLAlchemy 2.0.58, asyncpg 0.32.0, and Alembic 1.20.1.
- Added pooled async engine lifecycle, async session factory, request sessions, bounded readiness checks, transaction handling, and graceful engine disposal.
- Added the five authorized PostgreSQL tables with JSONB, UTC timestamps, foreign keys, checks, unique constraints, partial conflict index, and query indexes.
- Added Alembic upgrade/downgrade with immutable job-version and run-transition database triggers. No `create_all` path exists.
- Added job CRUD, archival deletion, validated resource/security limits, and atomic immutable versions.
- Added bounded request-scoped manual execution with pre-network run persistence, no transaction during scraping, per-job conflict prevention, process-wide concurrency, timeout/cancellation handling, terminal failures, and stale-run reconciliation.
- Extended the Phase 1 crawler with bounded concurrent requests while preserving page/depth/domain limits.
- Added deterministic Unicode/whitespace/null/boolean/numeric/money/date/datetime/URL normalization and stable JSON serialization.
- Added separate SHA-256 record identity and content hashes, atomic PostgreSQL upserts, exact deduplication, and historical run observations containing data, evidence, source, hash, timestamp, and schema version.
- Added paginated/filterable/sortable jobs, runs, and records plus bounded CSV/JSON exports with fixed filenames and spreadsheet-formula protection.
- Added consistent safe API errors, UUID validation, allowlisted sorts, resource 404s, conflict responses, and database-independent liveness.
- Added PostgreSQL integration tests and CI PostgreSQL service. Tests refuse database names not ending in `_test` and never substitute SQLite.
- Extended Compose with persistent development PostgreSQL, disposable test PostgreSQL, health/dependency handling, automatic forward migration, loopback API exposure, and no host database port.
- Updated repository guidance, roadmap, environment template, README, and Phase 2 architecture documentation.

## Database decisions and deviations

- `scraping_jobs.current_version` is numeric rather than a circular foreign key. The job row and version row update atomically; `(job_id, version_number)` is unique.
- Job versions are immutable in PostgreSQL. API deletion archives the job and retains all history.
- `run_record_observations` adds `extraction_evidence` and `schema_version` to the requested minimum so historical run responses remain accurate after later content/schema changes.
- The current record entity is unique on `(job_id, record_key)` and stores the latest normalized content; observations preserve every run-specific state.
- Identity falls back to canonical source URL when no reliable identity fields are configured. Configured identity fields must be required and single-valued.

## Verification results

Executed on 2026-11-24 (Asia/Karachi):

| Command/check | Actual result |
|---|---|
| Phase 1 baseline: Ruff, mypy, `pytest` | Passed; original 32 tests passed before changes |
| `python -m pip install -e ".[dev]"` | Passed; Phase 2 dependencies resolved |
| `ruff format --check .` | Passed; 57 files formatted |
| `ruff check .` | Passed |
| `mypy apps/api/src` | Passed; no issues in 36 source files |
| `pytest` with `CRAWLMIND_TEST_DATABASE_URL` | Passed; 67 tests in 7.31 seconds |
| `pytest -m postgres -vv` | Passed; 7 PostgreSQL tests in 2.99 seconds |
| `python -m pip check` | Passed; no broken requirements |
| `python -m compileall -q apps/api/src` | Passed |
| `docker compose config --quiet` | Passed |
| `alembic upgrade head --sql` | Passed; PostgreSQL upgrade SQL generated |
| `alembic downgrade 20261124_01:base --sql` | Passed; downgrade SQL generated |
| Live `alembic upgrade head` | Passed against PostgreSQL 17.7 |
| `alembic check` | Passed; no new upgrade operations detected |
| `alembic current` | `20261124_01 (head)` |
| `docker compose build api` | Passed; `crawlmind-api:latest` built |
| `docker compose up -d --wait postgres api` | Passed; both services healthy |
| Live API smoke | Passed after a versioned selector correction; see below |

## Live API and deduplication demonstration

A containerized API job targeting the safe public example domain was created at version 1. Its assumed `h1` selector did not match, and two failed runs were correctly persisted. The job was patched through the API to immutable version 2 using the document-title metadata selector.

Version 2 results:

- Version count: 2.
- First run: `succeeded`, `records_inserted=1`.
- Second run: `succeeded`, `duplicates_skipped=1`.
- Stored logical records: 1, title `Example Domain`.
- CSV export: HTTP 200, 450 bytes.
- JSON export: HTTP 200, 528 bytes.

This verifies failed-run persistence, immutable configuration history, execution, exact deduplication, record retrieval, and both export formats through actual container API requests.

The disposable test/development containers, network, and smoke-test volume created for verification were removed afterward. The smoke data was intentionally disposable and is not recoverable; it contained no pre-existing user data. The built API image remains cached locally.

## Known limitations

- The API remains unauthenticated and must stay on loopback or a trusted local network until Phase 6.
- Manual execution is tied to the API process and cannot survive a process crash. Stale reconciliation records interrupted runs; durable workers belong to Phase 3.
- A process interruption in the narrow interval after committing a pending run but before returning its ID relies on stale reconciliation.
- Record identity fallback by source URL cannot separate multiple logical entities extracted from one page; those jobs must define identity fields.
- Browser body limits are enforced after DOM serialization; container memory/CPU and network egress controls remain necessary for untrusted deployment.
- Application SSRF validation cannot fully eliminate the DNS resolution-to-connect race in third-party transports; production workers require egress filtering.
- There is no scheduling, distributed queue, worker coordination, AI, recovery, authentication, frontend, workflow engine, notification system, or Prometheus/Grafana stack yet.

## Phase 3 readiness

Ready. Job versions, run lifecycle, conflict constraints, normalization, record upserts, provenance, and the scraper context boundary can be reused by Celery workers. Phase 3 should move execution ownership to durable tasks, add Valkey/Redis, retries, cancellation coordination, dead-letter handling, idempotency keys, schedules, overlap policy, and worker/queue health without changing Phase 2 history semantics.

