# CrawlMind development plan

## Architectural direction

CrawlMind starts as a modular Python application with an API process and reusable scraping package. Later phases add PostgreSQL persistence and independently deployable Celery workers without changing scraper contracts. The frontend arrives only after durable job/execution APIs exist.

```mermaid
flowchart LR
  UI[Next.js dashboard\nPhase 6] --> API[FastAPI API]
  API --> Core[Application services]
  Core --> HTTP[HTTP scraper]
  Core --> Browser[Playwright scraper]
  HTTP & Browser --> Safe[URL safety + robots + limits]
  Core -. Phase 2 .-> DB[(PostgreSQL)]
  Core -. Phase 3 .-> Queue[(Valkey/Celery)]
  Core -. Phase 4 .-> Ollama[Local Ollama]
  Core --> Recovery[Phase 5 selector recovery]
  Recovery --> DB
  Recovery --> Queue
  Recovery -. Optional advice .-> Ollama
```

## Phase 1 — foundation and core scraping engine (complete)

Deliverables:

- Python 3.12 project, FastAPI factory, versioned health endpoints, settings, JSON logs, correlation IDs.
- Common scraper protocol plus HTTP, Playwright, and automatic selection implementations.
- CSS/XPath/metadata extraction with typed schema validation and explicit missing-field errors.
- Secure HTTP(S) URL validation, hostname resolution checks, redirect validation, browser request interception, robots checks, response-size/time/retry bounds.
- Same-domain pagination/crawling, URL normalization, content hashes, domain rate limiting, and deterministic fixtures.
- Docker development image/Compose configuration, documentation, and automated quality gates.

Acceptance criteria:

1. `/api/v1/health`, `/live`, and `/ready` return documented JSON and a correlation ID.
2. HTTP fixtures prove CSS, XPath, metadata, pagination, normalization, hashing, retry, timeout, rate-limit, missing-field, and schema behavior.
3. Security tests reject credentials, invalid schemes, private/reserved targets, unsafe DNS answers, and unsafe redirects; production defaults remain deny-by-default for non-public networks.
4. Browser tests prove rendered extraction, request policy routing, download denial, and resource cleanup. A missing local browser is reported as an environment blocker, not hidden.
5. Ruff, mypy, unit/integration tests, and an application smoke test pass from documented commands.

Dependencies: Python 3.12; Chromium is required only for browser-backed execution. Docker can provide the reproducible browser runtime.

## Phase 2 — persistence and job management (complete)

Implemented and verified PostgreSQL, async SQLAlchemy 2, Alembic, scraping-job CRUD/archival, immutable versions, bounded manual execution, run history, deterministic normalization, atomic exact deduplication, run observations, CSV/JSON exports, database readiness, and PostgreSQL integration tests.

## Phase 3 — distributed execution and scheduling (complete)

Implemented and verified Celery 5.7 with Valkey 9.2, a transactional outbox, asynchronous/idempotent submission, PostgreSQL leases and fencing, persistent retries and dead letters, cooperative cancellation, database-driven Beat schedules, overlap/misfire policies, shared rate limiting, worker/queue monitoring, failure recovery, and the complete Compose topology.

## Phase 4 — local AI extraction (implemented, local embeddings pending)

Implemented optional Ollama schema and selector proposals, evidence-grounded AI and hybrid extraction, bounded LangGraph execution, durable AI operations, offline Sentence Transformers embeddings, and advisory pgvector similarity. Live Qwen generation passed. Actual MiniLM inference, vector persistence from the model, and similarity search require the offline weights and optional dependencies. See the [local AI setup](docs/development/local-ai-setup.md).

## Phase 5 — selector recovery (implemented)

Added structural failure classification, historical DOM profiles, bounded deterministic recovery, optional local Ollama advice, scoped multi-record validation, auditable approval, and immutable promotion, verification, and rollback. Recovery remains disabled on existing jobs until enabled, and automatic promotion requires explicit opt-in. Live advisory inference returned three candidates across three cases. Deterministic validation rejected each, so the benchmark observed no live AI-assisted recovery. See the [architecture](docs/architecture/phase-5.md), [benchmark](docs/benchmarks/phase-5.md), and [demonstrations](docs/development/self-healing-demo.md).

## Phase 6 — authentication and dashboard (implemented and verified)

1. Migrate users, opaque sessions, quotas, audit history, and explicit resource ownership. Verify downgrade and re-upgrade on disposable PostgreSQL and preserve legacy rows without assigning them to new registrations.
2. Enforce ownership and role checks on REST requests, including exports, nested records, local AI, recovery, and replay. Verify denied requests with valid resource IDs from a second account and confirm internal workers still operate.
3. Build the Next.js dashboard on the versioned API. Verify job creation, asynchronous execution, scheduling, export, recovery approval, session management, and administrative access in a real browser.
4. Pin dependencies, validate the production build and Compose services, capture the verified UI, and record model opt-ins and observed limitations in `PROGRESS.md`.

The backend, frontend, and isolated Compose checks passed. Live MiniLM verification remains a separate model opt-in. See the [verification log](PROGRESS.md#phase-6-verification).

## Phase 7 — workflow automation (complete)

1. Publish immutable, owner-scoped DAG versions with typed configuration and bounded graph validation. Keep canvas layout outside the execution hash.
2. Dispatch ready nodes through the transactional outbox, reuse job execution for scraping, and resume waiting nodes from persisted child results. Verify scheduling, retries, cancellation, and stale-worker fencing.
3. Compare complete historical observations, persist bounded outputs, and record in-app and optional encrypted-channel deliveries. Verify guarded outbound requests and ambiguous delivery accounting.
4. Build the React Flow editor, execution graph, monitoring and notification views. Verify authenticated workflows through the browser and capture actual screens.

The full backend and workflow integration suites passed, and all five browser scenarios passed against the isolated Docker stack. The migration round trip preserved Phase 6 data. Optional MiniLM verification remains deferred until the local runtime and pinned weights are available. See the [verification log](PROGRESS.md#phase-7-verification).

## Phase 8 — production and portfolio readiness (release candidate)

1. Audit production security, database access patterns, runtime limits, and the verified Phase 7 baseline.
2. Harden outbound connections and deployment configuration. Add private observability, bounded logs, and safe database operations.
3. Reproduce the controlled benchmarks and four demos. Record supply-chain, regression, browser, deployment, and restoration results.
4. Prepare the portfolio and v1.0.0 release documentation. Use the [readiness report](docs/release/v1.0.0-readiness.md) for the verified gates and remaining release limitations.

