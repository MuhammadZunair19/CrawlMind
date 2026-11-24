# Phase 2 persistence and job execution

## Scope

Phase 2 adds PostgreSQL-backed jobs, immutable configurations, bounded synchronous manual execution, durable run history, normalized record entities, run observations, filtering, pagination, and bounded CSV/JSON exports. It does not add queues, schedules, authentication, AI, recovery, notifications, workflows, or a frontend.

## Database architecture

```mermaid
erDiagram
  scraping_jobs ||--o{ scraping_job_versions : versions
  scraping_jobs ||--o{ scraping_runs : executes
  scraping_job_versions ||--o{ scraping_runs : exact_configuration
  scraping_jobs ||--o{ extracted_records : owns
  scraping_runs ||--o{ extracted_records : first_seen
  scraping_runs ||--o{ extracted_records : last_seen
  scraping_runs ||--o{ run_record_observations : observes
  extracted_records ||--o{ run_record_observations : history

  scraping_jobs {
    uuid id PK
    text target_url
    int current_version
    timestamptz archived_at
  }
  scraping_job_versions {
    uuid id PK
    uuid job_id FK
    int version_number UK
    jsonb configuration
    jsonb extraction_schema
    char configuration_hash
  }
  scraping_runs {
    uuid id PK
    uuid job_id FK
    uuid job_version_id FK
    text status
    int duration_ms
  }
  extracted_records {
    uuid id PK
    uuid job_id FK
    char record_key UK
    char content_hash
    jsonb data
  }
  run_record_observations {
    uuid id PK
    uuid run_id FK
    uuid record_id FK
    char content_hash
    jsonb observed_data
    jsonb extraction_evidence
    int schema_version
  }
```

`scraping_jobs.current_version` is an integer rather than a circular foreign key. The job row and new version are committed atomically by `JobService`; the unique `(job_id, version_number)` constraint prevents races. Job versions have a PostgreSQL trigger that rejects updates and deletes. Jobs are archived, never deleted through the API.

`run_record_observations` includes `extraction_evidence` and `schema_version` beyond the original minimum proposal. These fields are necessary for run-specific provenance after the current record changes.

## Execution sequence

```mermaid
sequenceDiagram
  participant API
  participant DB as PostgreSQL
  participant Engine as Phase 1 scraper
  API->>DB: Validate job/version; INSERT pending run; COMMIT
  API->>DB: pending → running; COMMIT
  API->>Engine: Scrape/crawl outside DB transaction
  Engine-->>API: Pages, evidence, bounded errors
  API->>API: Normalize; identity hash; content hash
  API->>DB: Atomic record upserts + observations; COMMIT
  API->>DB: running → terminal status; COMMIT
  API-->>API: Return persisted run
```

Only one pending/running execution per job is permitted by a partial unique index. A process-wide semaphore bounds total manual executions. Request cancellation records `cancelled` where possible. A process crash cannot be made durable without Phase 3; `POST /api/v1/runs/reconcile-stale` safely marks old pending/running rows failed.

## Transactions and status lifecycle

- Job creation/version updates are single transactions.
- Runs are committed before network access and transitioned in short row-locked transactions.
- Scraping never holds a database connection or transaction.
- Record entity upserts and run observations commit together.
- Failures are recorded in a separate transaction with bounded, non-sensitive messages.

```mermaid
stateDiagram-v2
  [*] --> pending
  pending --> running
  pending --> failed
  pending --> cancelled
  running --> succeeded
  running --> partially_succeeded
  running --> failed
  running --> cancelled
```

Application validation and a PostgreSQL trigger both reject invalid terminal-state transitions.

## Normalization and deduplication

- Strings use Unicode NFC and collapsed whitespace.
- Booleans/nulls remain typed. Integral floats normalize to integers; non-finite values are rejected.
- `money` fields use canonical decimal strings, avoiding binary monetary rounding.
- Configured `date` and `datetime` fields use ISO 8601; datetimes normalize to UTC.
- Configured URLs use Phase 1 canonicalization.
- JSON hashes use sorted keys, UTF-8, compact separators, and SHA-256.

The record identity hash uses configured required, single-valued identity fields. Without them, canonical source URL is the explicit fallback; multiple logical records from one page therefore require identity fields. The content hash covers all normalized data. `(job_id, record_key)` plus PostgreSQL `ON CONFLICT DO UPDATE` prevents concurrent duplicate entities. Every run keeps one observation per record, including historical data, evidence, hash, source URL, timestamp, and schema version.

## API

All endpoints are under `/api/v1`:

- Jobs: `POST/GET /jobs`, `GET/PATCH/DELETE /jobs/{id}`
- Versions: `GET /jobs/{id}/versions`, `GET /jobs/{id}/versions/{number}`
- Execution: `POST /jobs/{id}/run`
- Runs: `GET /jobs/{id}/runs`, `GET /runs`, `GET /runs/{id}`
- Recovery after crashes: `POST /runs/reconcile-stale`
- Records: `GET /records`, `GET /records/{id}`, `GET /jobs/{id}/records`, `GET /runs/{id}/records`
- Export: `GET /records/export?format=csv|json`

`DELETE /jobs/{id}` archives and disables the job; history remains readable. Static `/records/export` is registered before `/records/{record_id}`. Page size is capped at 200. Sort fields are allowlisted. Exports are capped by record count and bytes, use fixed filenames, and never write user-selected paths.

## Migrations

```powershell
$env:CRAWLMIND_DATABASE_URL = "postgresql+asyncpg://crawlmind:password@127.0.0.1:5432/crawlmind"
.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\alembic.exe current
```

Review generated SQL before a production migration with `alembic upgrade head --sql`. Downgrades are explicit only: `alembic downgrade -1`. The application and tests never call `create_all`.

PostgreSQL integration tests require `CRAWLMIND_TEST_DATABASE_URL` and refuse any database whose name does not end in `_test`.

## Security and limitations

- This is an unauthenticated trusted-local API. Bind to loopback only.
- Job limits can narrow but never widen global destination, timeout, rate, page, depth, concurrency, response-size, or robots policies.
- SQLAlchemy statements use typed expressions and bound parameters; sort fields are allowlisted.
- Exports neutralize spreadsheet formulas and enforce count/byte limits.
- Manual runs do not survive process failure. The stale-run reconciliation endpoint is an operator action, not a queue.
- Crawl concurrency is bounded in-process. Cross-process coordination belongs to Phase 3.
- PostgreSQL and Docker runtime tests remain unverified on hosts without a running database engine.

## Phase 3 boundary

Future workers can call the same `ManualExecutionService` persistence and scraping paths. Phase 3 replaces request ownership with durable Celery task ownership, adds cancellation coordination, retry/dead-letter semantics, schedules, and worker/queue health without changing job versions, run transitions, normalization, or record upserts.

