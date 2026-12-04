# CrawlMind progress

## Current phase

Phase 8 produced a locally verified v1.0.0 release candidate with documented limitations. Phase 7 workflow automation is complete and verified. The [readiness report](docs/release/v1.0.0-readiness.md) records the split container audit coverage and remaining limits.

## Phase 8 delivered

- The API now exposes optional bearer-protected Prometheus metrics, including bounded database aggregates and real API latency histograms. Alembic revision `20261203_07` records HTTP and browser engine counts on newly completed scraping runs.
- Added the Caddy production overlay, authenticated Valkey, private infrastructure networks, log rotation, Docker storage preflight, and bounded data retention.
- Added a checked HTTP transport and a loopback Chromium proxy, preserving URL validation through connection creation and redirects. Dependent package upgrades were verified against ownership and structured audit regressions.
- Added eight Grafana dashboards, nine Prometheus rules, disposable backup and restore tooling, security scanning in CI, and release, benchmark, operations and portfolio documentation.

## Phase 8 verification

Executed December 3, 2026 on Windows with Docker Desktop. Initial free storage was approximately 36 GiB on C: and 155 GiB on E:. Previous Phase 7 services and data were preserved. Phase 8 used separate Compose projects, fixtures and disposable test databases.

| Check | Observed |
|---|---|
| Phase 7 baseline | 170 passed, 3 model opt-ins skipped with dedicated PostgreSQL and Valkey. |
| Phase 8 regression | The ASGI upgrade initially exposed two checks that failed. After correcting route matching and applying `20261203_07`, 178 passed and 3 model opt-ins skipped in 317.25 s. The separate workflow suite passed all 6 cases in 148.04 s. |
| Frontend | ESLint, TypeScript, API contract synchronization, 8 unit tests and Next.js production build passed. |
| Chromium | 5 of 5 real browser tests passed in 1.4 min on fresh, security-updated images. Confirmed actual CSV and JSON data, 799 → 679 monitoring, conditional branches, local notifications, lease recovery and authorization. Chromium inside the non-root Docker API also rendered and extracted a controlled catalog field. |
| Standard and production topology | The isolated standard and Caddy stacks started. HTTPS readiness responded, public metrics routing returned 404, and unauthenticated Valkey access was denied. |
| Observability | Prometheus collected database and worker metrics. Nine rules passed `promtool`. The system and worker Grafana panels issued nine successful datasource queries after adjusting the Grafana process cap. |
| Database | A 161,409-byte populated Phase 8 archive restored to a new database at `20261203_07` with all 15 table counts matching. On a separate copy, the downgrade and upgrade preserved all preexisting fields across 15 table digests. The retention dry run and apply cleared 12 expired buckets and two old delivery bodies while preserving delivery rows and the active bucket. |
| Security | The resolved Python graph and npm production audit reported zero known advisories. Bandit reported zero medium or high findings. Gitleaks found no current-source leaks. Its history scan flagged a confirmed fake test value. The patched frontend and Ubuntu API package scans reported zero fixable high or critical findings. The full API archive scan timed out. |
| Optional inference | The original verification host reported an empty Ollama model list. The December 4 MiniLM follow-up passed both real offline CPU tests. |

[Benchmarks](docs/benchmarks/phase-8.md) · [Security audit](docs/architecture/production-readiness-audit.md) · [Backup](docs/operations/backup-and-restore.md) · [Grafana screenshots](docs/screenshots/README.md#phase-8-observability)

### MiniLM verification follow-up

On December 4, 2026 (Asia/Karachi), `pytest -q -s -m embeddings --tb=short` passed both opted-in tests in 51.56 seconds. The run used CPU PyTorch 2.12.0, Sentence Transformers 5.5.1 and the pinned local safetensors snapshot with offline flags enabled. It verified authenticated submission and successful execution, three normalized 384-dimensional vectors persisted in disposable PostgreSQL, and cosine results from the pgvector search and similarity API. The disposable database migrated to `20261203_07` and downgraded to base during fixture teardown.

The separate real-model benchmark measured 50% precision, 100% recall and 66.67% F1 at the default 0.90 threshold. Both the true duplicate and the different-storage phone were suggested. The different-storage phone scored higher than the true duplicate in both raw-title and stored-record comparisons. The result covers one positive and one negative pair. [Measured MiniLM results](docs/benchmarks/phase-4.md#real-offline-minilm-on-december-4-2026)

## Phase 7 delivered

- The authenticated API publishes immutable DAG versions, validates typed connections, and resolves each owned scraping job’s exact configuration version before execution. A separate edit revision protects graph and canvas updates.
- Revision `20261202_06` adds workflow runs, node attempts, events, schedule occurrences, artifacts, change monitoring, and delivery history. The existing outbox and maintenance tasks coordinate cron admission, dependency waits, retries, leases, generation fences, and cooperative cancellation.
- The React Flow editor supports typed node configuration, save and validation, version restoration, branching, and a persisted execution timeline. The workspace includes templates, change monitoring with numeric history, and optional notification channel administration.
- Structured changes reuse Phase 2 observations. Partial and failed scrapes preserve the baseline. An integration test observed one removal with explicit full-page scope and none without it. A real 799-to-679 fixture change selected the true branch and recorded an in-app alert.
- External channels encrypt credentials with operator-managed Fernet keys. A controlled receiver returned 503 and then 204 for the same delivery identity. Cross-account tests covered administrator accounts, foreign references, cancellation, artifact downloads, and channel access.

[Architecture](docs/architecture/phase-7.md) · [Builder and API inventory](docs/development/workflow-builder.md) · [Docker and Windows fixture demo](docs/development/workflow-demo.md) · [Security](docs/security/workflow-security.md) · [Benchmarks](docs/benchmarks/phase-7.md) · [Seven browser captures](docs/screenshots/README.md#phase-7-workflow-captures)

## Phase 7 verification

Executed December 3, 2026 (Asia/Karachi) against disposable PostgreSQL 17.7 with pgvector 0.8.2, Valkey 9.2, Celery, and Chromium. The verification started with 48.0 GiB free on `C:` and 155.5 GiB on `E:`. Docker Engine 29.10.1 responded through the per-user Docker Desktop installation.

| Check | Actual result |
|---|---|
| Phase 6 baseline with PostgreSQL and Valkey | 153 passed, 3 opt-in model tests skipped in 133.87 s. |
| Full backend regression with disposable PostgreSQL and Valkey | `pytest -q --tb=short` passed 170 tests with 3 opt-in model tests skipped in 229.93 s. |
| Workflow integration and benchmarks on a separate disposable database | `pytest -q -s tests/postgres/test_phase7_workflows.py --tb=short` passed all 6 tests in 103.23 s. The leased-worker interruption recovered with a higher generation and one child scrape. |
| Ruff format, Ruff lint, strict mypy, pip check and compileall | Passed. Ruff checked 151 files and mypy checked 108 source files. |
| Alembic upgrade, downgrade and re-upgrade | Verified checksums for six seeded Phase 6 rows across `20261202_05 → 20261202_06 → 20261202_05 → 20261202_06`. The account, job, version, run, extracted record, and observation were identical at every step. `alembic current` returned `20261202_06 (head)` and `alembic check` found no drift. |
| Frontend API type check, lint, TypeScript, unit tests and production build | Passed. The final `npm run test` passed all 8 tests in 5.84 s. The local `npm run build` and the Compose frontend builds succeeded. |
| Standard Docker Compose build and startup | `docker compose -p crawlmind-phase7-verify-runtime up -d --build --wait` passed. All required services were healthy. The migration exited successfully, readiness returned 200, and anonymous workflow access returned 401. |
| Docker-backed Chromium | `npm --prefix apps/web run e2e` with `CRAWLMIND_E2E_COMPOSE=1` passed all 5 scenarios in 1.1 minutes. The seven workflow screenshots came from this run. |
| Read-only PostgreSQL check after Chromium | Four successful workflow runs and one expected `ai_disabled` failure. Two CSV artifacts and one JSON artifact persisted. The 799-to-679 change, successful schedule occurrence, skipped branch, recovered attempt, in-app delivery, and webhook delivery after two attempts all persisted. |

The rerun confirmed the corrected price selector and downloaded the no-change JSON report from the scheduled baseline. It exposed a test setup error when creating a hybrid job while AI was disabled. The final scenario checks that the ordinary API rejects creation and uses an authenticated fixture to seed a previously configured hybrid job. The normal worker then persists `ai_disabled`. The fixture used a local webhook receiver for both delivery attempts.

Screenshot review exposed a blank workflow minimap. The graph now retains node measurements for the minimap. The final browser run verified four minimap markers in both the editor and the execution graph.

The Phase 7 run deferred MiniLM inference because the runtime dependencies and pinned snapshot were absent. The December 4 follow-up verified it. [MiniLM follow-up](#minilm-verification-follow-up)

## Phase 6 delivered

- Revision `20261202_05` adds Argon2id-backed accounts, opaque hashed sessions, security audit, atomic request counters, and nullable owner references. Assigned ownership is immutable. The operator CLI creates accounts, resets passwords, inventories legacy resources, and assigns individual resources.
- REST access is scoped to authenticated owners, including nested resources, exports, jobs, schedules, AI operations, recovery, and dead letters. Administrators see system health, aggregate infrastructure and account/audit records. Administration does not confer access to other accounts’ datasets.
- The App Router workspace consumes actual FastAPI endpoints via one browser origin. Pages cover job creation and editing, execution polling, records and exports, schedules, local AI, recovery review, role-scoped infrastructure, and settings.
- Compose adds a non-root frontend with its own readiness check. CI builds the full stack and runs backend tests, lockfile checks, frontend tests, and Playwright against controlled fixtures.
- The pre-change backend baseline was 145 passed and 3 opt-in tests skipped in 106.25 seconds. MiniLM and PyTorch packages and the documented local snapshot directories were absent on this machine. No weights were downloaded.

See the [full-stack architecture](docs/architecture/phase-6.md), [session deployment settings](docs/security/authentication.md), [ownership rules](docs/security/authorization.md), [frontend setup](docs/development/frontend-setup.md), and [controlled demo](docs/development/demo-guide.md).

## Phase 6 verification

Executed on 2026-12-02 (Asia/Karachi) with Python 3.12, Node 24, Docker Desktop, and installed Chromium.

| Command or exercise | Measured result |
|---|---|
| Final backend `pytest -q --tb=short` | 153 passed and 3 model opt-ins skipped in 103.73 s against disposable PostgreSQL 17 with pgvector and Valkey. |
| `ruff format --check .`, `ruff check .`, `mypy apps/api/src`, `python -m pip check`, `compileall` | Passed. Ruff covered 131 files and strict mypy covered 93 source files. |
| OpenAPI and `npm run api:check` | 83 operations across 75 paths. The security inventory checked the 77 protected operations. Generated TypeScript matched. |
| `npm ci`, `npm run lint`, `npm run typecheck`, `npm run test`, `npm run build` | Passed. Six frontend tests and a standalone Next.js production build. |
| Final `npm run e2e` | 3 passed in 36.1 s. Ten Playwright screenshots captured. |
| Live Alembic round trip | Downgrade to `20261128_04` and upgrade to `20261202_05` preserved 2 jobs, 3 versions, 4 runs, 2 records, 6 observations, 1 schedule, and 1 recovery in the browser fixture database. Re-upgrade left both jobs unassigned. `alembic check` detected no schema drift. |
| Offline Alembic upgrade and downgrade SQL | Generated successfully. |
| Model-free held-out recovery benchmark | 2 of 2 recoverable cases, with no regressions. |
| Compose configuration | Default, `ai`, and `ai-host` profiles passed. |
| Isolated Compose build and runtime | All required services healthy and migration exited 0. Web readiness passed. The same-origin smoke test verified registration and login, authenticated dashboard access, missing-CSRF denial, standard-user admin denial, profile update, CSP nonce, logout, and disabled AI. |
| Disposable demo setup | The demo function created a fresh account and two jobs, ran both jobs, triggered and disabled a schedule, and returned an actual recovery awaiting approval. |

Chromium exercised registration and login, wizard-driven job creation, real asynchronous worker execution, CSV and JSON downloads, a schedule occurrence, and recovery approval followed by independent verification of both product prices. Separate browser cases checked foreign resource rejection, administrative denial, logout and revocation, and the operator views. The viewport checks covered 375, 768, 1440, and 1920 pixels. [Screenshot gallery](docs/screenshots/README.md)

Early checks caught fixture assumptions around raw versus stored schema snapshots, objects accessed after a closed transaction, and an already persisted dead letter. The browser check exposed ambiguous select labels, which now use explicit accessible names. The final backend and browser runs include regressions for these behaviors.

The Phase 6 browser and container checks used AI disabled. Prior live Qwen measurements are recorded below. Offline MiniLM was verified in the December 4 follow-up. [MiniLM follow-up](#minilm-verification-follow-up)

Verification cleanup removed the isolated smoke project, its two labelled volumes, and the tmpfs-backed test containers. Existing user volumes and unrelated services were preserved.

The Phase 7 boundary is the account-scoped job, execution, and outbox APIs. Personal API keys and email password reset are deferred. The local operator recovery command revokes an account’s sessions when it resets its password.

## Phase 5 delivered

- Version-scoped profiles and failure diagnostics distinguish selector drift from normal value changes, explicit missing data, and blocked or failed requests. PostgreSQL stores bounded structural evidence and separate content hashes.
- Deterministic recovery validates selector syntax, typed cardinality, contextual field roles, stable identities, and repeated record boundaries. An optional Ollama pass runs on the existing AI queue and uses the same independent validation.
- Recovery starts disabled. Review mode needs manual approval. Explicit automatic mode requires strong evidence across two historically profiled pages and restricts promotion to one non-identity field. Promotion appends a validated candidate as a new immutable version and queues a separate verification run. If that run fails, rollback can append a copy of the prior version while the promoted version is still current.
- Revision `20261128_04` adds `selector_profiles`, `recovery_attempts`, `recovery_candidates`, `recovery_events`, and recovery targets and provenance alongside existing tables. Existing job, run, and observation history are preserved.
- PostgreSQL owns attempt generation, lease, retry state, and audit history. The existing transactional outbox and Celery queues handle retry, delivery, cancellation, and verification. The API exposes policy, status, candidates, events, approval, rejection, cancellation, retry, restore, and metrics.
- Local fixtures exercise class renames, scoped multi-record recovery, semantic look-alikes, ambiguity, missing data, dynamic content, worker interruption, and prompt injection. CI runs the model-free benchmark alongside the existing PostgreSQL and Valkey tests.

See the [architecture and limits](docs/architecture/phase-5.md), [authenticated API setup](README.md#authenticated-api-example), [Windows and Docker demonstrations](docs/development/self-healing-demo.md), and [fixture benchmark](docs/benchmarks/phase-5.md).

## Phase 5 verification

Executed on 2026-11-28 (Asia/Karachi) with Python 3.12, local Playwright Chromium, and disposable PostgreSQL 17.7 with pgvector and Valkey 9.2.

| Command or exercise | Measured result |
|---|---|
| Pre-change `pytest -q` | 109 passed, 2 model opt-ins skipped in 51.19 s |
| Final `pytest -q` with PostgreSQL and Valkey | 145 passed, 3 model opt-ins skipped in 94.02 s |
| `pytest -q tests/postgres/test_phase5_postgres.py` | 9 passed in 85.97 s, including typed metrics and the timeout regression |
| `pytest -m ollama -q` with installed Qwen | 2 passed in 29.60 s |
| `ruff format --check .`, `ruff check .`, `mypy apps/api/src` | Passed on 116 formatted files and 83 source files |
| `python -m pip check`, `python -m compileall -q apps/api/src`, `git diff --check` | Passed |
| `alembic upgrade head --sql`, `alembic downgrade 20261128_04:20261125_03 --sql` | Generated successfully |
| Live `alembic upgrade head`, `downgrade 20261125_03`, `upgrade head`, `current`, `check` | Passed. Head `20261128_04`, no schema drift. |
| `docker compose config --quiet` | Default, `ai-host`, and `ai` profiles passed |
| `docker compose -p crawlmind-phase5-smoke up -d --build --wait` | Migration exited 0. All required services healthy. Readiness returned `ready`, typed recovery metrics were served, and local AI was `disabled`. |
| Development and held-out fixture evaluations | Correct deterministic recovery on 5/5 and 2/2 labelled recoverable cases. The development ambiguity was correctly held for review. |
| Live Ollama advice on held-out cases | Two calls, 6.22 s mean wall time, two suggestions, zero independently validated. Deterministic recovery matched both cases. |
| Live Ollama advice on the ambiguous development case | One call in 16.48 s. The suggestion failed validation and the case stayed unresolved. |

The manual demonstration recovered both catalog records after class and container changes, created version 2, and preserved the original failed run. The automatic demonstration used two profiled pages. Its verification failure variant created version 3 from the prior configuration. Dispatch through real Celery and Valkey, duplicate task receipt, stale approval rejection, and requeue after terminating a leased process were exercised against PostgreSQL. A model outage and a stalled model both preserved ambiguous deterministic candidates for review.

Early integration runs caught a PostgreSQL JSON aggregation error in metrics and an incomplete worker heartbeat fixture. Both were corrected before the passing regression run.

Verification cleanup removed the `crawlmind-phase5-smoke` project and its two disposable volumes, and removed the two tmpfs-backed test containers. Existing user volumes and unrelated services were preserved.

The typed API and version/audit links can support the Phase 6 dashboard. Shared deployments still require authentication and ownership controls. Recovery currently supports deterministic job versions, and its automatic gate excludes container and multi-field repairs.

## Phase 4 live model follow-up

On 2026-11-28 (Asia/Karachi), Ollama 0.23.2 served the installed `qwen3:4b` snapshot. Two opt-in tests passed, covering structured schema generation, executed selector proposals, evidence-grounded extraction, and rejection of unsupported values. The six-case live evaluation measured field F1 of 96.77% for deterministic, 66.67% for AI-only, and 100% for hybrid extraction. Hybrid mean case wall time was 5,360.55 ms. The real-model run left all negative cases empty.

MiniLM weights and optional Python dependencies were unavailable during that run, so the database tests used supplied vectors. The December 4 follow-up used real model-generated vectors. [Measured evaluation](docs/benchmarks/phase-4.md#real-offline-minilm-on-december-4-2026)

## Phase 4 delivered

- `crawlmind/ai` contains the local Ollama boundary, prompt registry, DOM and evidence verification, extraction graph, durable operation service, offline embeddings, and evaluation runner.
- `crawlmind/api/ai.py` exposes status, model metadata, metrics, schema and selector proposals, extraction, operation history and cancellation, embeddings, and similarity. See the endpoint inventory in [README.md](README.md).
- `crawlmind/tasks/ai_tasks.py` and the extended outbox and run coordinator route AI work to the optional `ai` queue. PostgreSQL bounds admission and inference concurrency. Releases preserve existing job versions and fence record and operation writes.
- `20261125_03` creates `ai_operations` and `record_embeddings`, enables pgvector, and extends the outbox with one operation or run target. Compose preserves the PostgreSQL 17.7 Alpine base and existing volume mount.
- Provider prompts are tool-free and versioned. AI-produced values require literal, normalized evidence. Similarity results remain advisory and use current, same-job vectors with matching comparison fields and model revision.
- The integration corrected expired run lease acceptance, aligned lock ordering between recovery and persistence, and prevented crawler normalization from stripping URL credentials before rejection.

## Phase 4 verification

Executed on 2026-11-25 (Asia/Karachi).

| Check | Result |
|---|---|
| Original Phase 3 `pytest` baseline | 81 passed in 10.59 seconds |
| Final `pytest -q` with disposable PostgreSQL/pgvector and Valkey | 109 passed, 2 opt-in model tests skipped in 27.95 seconds |
| `ruff format --check .` and `ruff check .` | Passed on 102 files |
| `mypy apps/api/src` | Passed on 72 source files |
| `python -m pip check` and `python -m compileall -q apps/api/src` | Passed |
| Offline Alembic upgrade and `20261125_03:20261124_02` downgrade SQL | Generated successfully |
| Live Alembic upgrade, downgrade to `20261124_02`, and re-upgrade | Passed against PostgreSQL 17.7 with pgvector. Head is `20261125_03`. `alembic check` found no drift. |
| Docker Compose config | Default, `ai`, and `ai-host` validated |
| Default isolated Compose build and startup | All required services healthy, migration exited successfully, `/health/ready` returned `ready`, `/ai/status` returned `disabled` |
| Optional `ai-host` Compose build and startup | AI worker healthy and registered. Core API ready. The worker accepted a schema request via HTTP 202 and persisted `ai_model_unavailable` with prompt version `1`. Queue depth returned to 0. |
| PostgreSQL, Celery, and Valkey integration | API-to-outbox-to-worker delivery, worker-loss recovery and stale-result rejection, cancellation, vector dimensions, concurrent vector upserts and stale exclusion passed |
| Fixture benchmark | 6 cases, 7 records, deterministic field precision 1.0000, recall 0.9375, F1 0.9677, mean per case 239.201 ms |

During the original Phase 4 verification, Ollama 0.23.2 reported an empty model list, and no MiniLM snapshot was present. The original schema, selector, hybrid, and injection demonstrations used scripted model responses. Similarity persistence used supplied test vectors. The private `ai` profile passed Compose configuration validation. See the [benchmark and demonstrations](docs/benchmarks/phase-4.md), [architecture and threat model](docs/architecture/phase-4.md), and [Windows and Docker setup](docs/development/local-ai-setup.md).

Verification cleanup removed the isolated smoke project's PostgreSQL and Valkey volumes and the two tmpfs-backed test containers. Those disposable results are no longer recoverable. Existing user volumes and unrelated services were preserved.

## Phase 3 delivered

- Added an atomic run/outbox submission path, `202 Accepted` enqueue API, stable event/task identities, safe concurrent `SKIP LOCKED` dispatch, bounded publication backoff, and at-least-once delivery documentation.
- Added PostgreSQL execution attempts, monotonic fencing, leases, heartbeats, stale-owner rejection, bounded persistent retries, cooperative cancellation, dead-letter registration/resolution/replay, and worker-loss recovery.
- Preserved one shared scraping/normalization/record path for manual and Celery execution. Async engines, event loops, HTTP clients, and browser resources are created and closed inside each worker task process.
- Added five-field cron schedules with IANA timezones, dynamic database polling from Beat, unique occurrences, skip overlap policy, skip/coalesce misfires, enable/disable/archive/manual trigger, and bounded dispatcher batches.
- Replaced process-only HTTP/browser rate limiting with an optional Valkey Lua reservation shared by API and worker processes. Distributed mode fails closed when Valkey is unavailable.
- Added worker heartbeats, active-attempt counts, queue state with explicit unavailable semantics, run/dead-letter/outbox counts, and automation health endpoints.
- Added the Phase 3 Alembic migration without changing Phase 2 history, JSON-only Celery serialization, late acknowledgements, worker-loss rejection, separate scraping/maintenance queues, and disabled result storage.
- Added the API, PostgreSQL, Valkey, two worker roles, Beat, migration, and outbox-dispatcher Compose services with internal databases/broker, health ordering, graceful shutdown, non-root application images, and scalable scraping workers.
- Added unit, real PostgreSQL, real Valkey, and real non-eager Celery worker tests; CI now provisions both PostgreSQL and Valkey.

## Phase 3 runtime demonstrations

- Two `202` submissions ran simultaneously on distinct worker identities and each persisted one `Example Domain` record.
- A timezone-aware `Asia/Karachi` schedule created one deduplicated occurrence and a successful scheduled run.
- With Valkey stopped, submission remained durably `pending`; after Valkey restarted—without restarting workers or the dispatcher—the run succeeded.
- A controlled HTTP 503 produced three persisted retryable attempts, two bounded retries, and one dead-letter record.
- A running delayed request accepted a cancellation signal and terminated as `cancelled` at the next safe boundary.
- Terminating the owning worker produced a `lost` attempt with fencing token 1; the other worker claimed token 2 and completed successfully without corrupting the existing record.

## Phase 3 database decisions and deviations

- Added `submission_fingerprint`, `claimed_at`, retry reason/time, and schedule misfire grace fields needed for conflict detection and bounded recovery.
- `active_attempt_id` is a deferred foreign key because runs and attempts reference each other. `execution_generation` is the authoritative monotonically increasing fence.
- The downgrade retains run/result rows but maps Phase 3-only queued/retrying states to pending and trigger types to manual because the Phase 2 schema cannot represent them. Downgrades remain explicit operator actions.
- A dedicated maintenance worker was added beyond the minimum service list so schedule and recovery ticks cannot be starved by long scraping tasks.

## Phase 3 verification results

Executed on 2026-11-24 (Asia/Karachi):

| Command/check | Actual result |
|---|---|
| Phase 2 baseline `pytest` before Phase 3 changes | Passed; 67 tests in 8.61 seconds |
| Full `pytest` with disposable PostgreSQL and Valkey | Passed; 81 tests in 20.78 seconds |
| Real non-eager Celery transport test | Passed with an actual worker and Valkey broker |
| Real Valkey multi-client rate-limit test | Passed with two independent clients |
| `ruff format --check .` | Passed; 83 files already formatted |
| `ruff check .` | Passed |
| `mypy apps/api/src` | Passed; no issues in 57 source files |
| `python -m pip check` | Passed; no broken requirements |
| `python -m compileall -q apps/api/src` | Passed |
| `git diff --check` | Passed |
| `docker compose config --quiet` | Passed |
| `alembic upgrade head --sql` | Passed; both Phase 2 and Phase 3 PostgreSQL upgrade SQL generated |
| `alembic downgrade 20261124_02:20261124_01 --sql` | Passed; Phase 3 downgrade SQL generated |
| Live migration downgrade/upgrade test | Passed against disposable PostgreSQL 17.7 |
| Live `alembic current` | `20261124_02 (head)` |
| Live `alembic check` | Passed; no new upgrade operations detected |
| Full `docker compose ... up -d --build --wait` | Passed; PostgreSQL, Valkey, API, scraping worker, maintenance worker, Beat, and outbox dispatcher healthy; migration completed |
| Live automation monitoring | API ready; two idle scraping workers self-registered with distinct node identities; maintenance worker online; queue state known; scraping and maintenance depths 0; outbox backlog 0 |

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

## Phase 2 verification results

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
- Record identity fallback by source URL cannot separate multiple logical entities extracted from one page; those jobs must define identity fields.
- Browser body limits are enforced after DOM serialization; container memory/CPU and network egress controls remain necessary for untrusted deployment.
- Application SSRF validation cannot fully eliminate the DNS resolution-to-connect race in third-party transports; production workers require egress filtering.
- Queue metrics are intentionally operational snapshots rather than durable accounting; PostgreSQL run/outbox/attempt state remains authoritative.
- Cancellation is cooperative and takes effect at scraper safety boundaries rather than by forcibly terminating a worker process.
- There is no AI extraction, selector recovery, authentication, frontend, workflow engine, notification system, or Prometheus/Grafana stack yet; those remain later phases.

## Phase 4 readiness

Ready. Durable execution now preserves immutable job versions and run provenance across retries, dead-letter replay, schedules, cancellation, broker outages, and worker loss. Phase 4 can add local AI extraction behind the existing execution and validation boundaries without changing Phase 2 history or Phase 3 ownership semantics.

