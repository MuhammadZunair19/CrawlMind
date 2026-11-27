# Phase 3 distributed execution and scheduling

## Scope and guarantees

Phase 3 adds Valkey-backed Celery delivery while keeping PostgreSQL authoritative for runs,
execution attempts, schedules, dead letters, worker liveness, and the transactional outbox. Broker
delivery is **at least once**. CrawlMind does not claim exactly-once execution: deterministic task
identifiers, row locks, uniqueness constraints, leases, and fencing make duplicate delivery safe.

The API remains unauthenticated and is suitable only for loopback or a trusted development
network. It sends only run identifiers through the broker; immutable job configuration and
extracted data remain in PostgreSQL.

```mermaid
flowchart LR
  Client --> API[FastAPI]
  API -->|run + event, one transaction| DB[(PostgreSQL)]
  Outbox[Outbox dispatcher] --> DB
  Outbox -->|JSON task| Valkey[(Valkey)]
  Beat[Celery Beat] -->|maintenance ticks| Valkey
  Valkey --> Worker[Celery workers]
  Worker -->|lease, attempts, results| DB
  Worker --> Target[approved public targets]
  Worker -->|atomic rate slots| Valkey
```

## Database design

```mermaid
erDiagram
  scraping_jobs ||--o{ scraping_job_versions : versions
  scraping_jobs ||--o{ scraping_runs : executes
  scraping_runs ||--o{ execution_attempts : attempts
  scraping_runs ||--o{ task_outbox : publishes
  scraping_jobs ||--o{ schedules : automates
  schedules ||--o{ schedule_occurrences : records
  scraping_runs ||--o| dead_letter_tasks : dead_letters
  worker_heartbeats ||--o{ execution_attempts : owns
```

`scraping_runs.execution_generation` is the monotonic fencing source. An attempt claim increments
it and copies the value into `execution_attempts.fencing_token`. Record writes and finalization
must lock the run and verify both the active attempt and token. An expired owner can therefore
finish local work but cannot commit it after a newer owner has claimed the run.

## Submission and outbox

```mermaid
sequenceDiagram
  participant C as Client
  participant A as API
  participant D as PostgreSQL
  participant O as Outbox dispatcher
  participant V as Valkey
  C->>A: POST /jobs/{id}/enqueue + Idempotency-Key
  A->>D: INSERT pending run + outbox event (atomic)
  A-->>C: 202 + run/status URL
  O->>D: claim available events SKIP LOCKED
  O->>V: publish deterministic task id
  O->>D: mark published; pending -> queued if still pending
  V->>V: redelivery is permitted
```

If publication succeeds and the dispatcher dies before recording success, the event may be
published again. Worker claim idempotency handles that case. A late publisher update never
overwrites a running or terminal status.

## Run and worker lifecycle

```mermaid
stateDiagram-v2
  [*] --> pending
  pending --> queued
  pending --> running
  pending --> failed
  pending --> cancelled
  queued --> running
  queued --> failed
  queued --> cancelled
  running --> retrying
  running --> succeeded
  running --> partially_succeeded
  running --> failed
  running --> cancelled
  retrying --> queued
  retrying --> running
  retrying --> failed
  retrying --> cancelled
```

Workers create their async engine only inside the task process and use one `asyncio.run` boundary
per Celery task. No asyncpg connection, event loop, HTTP client, or browser is shared across a
fork. Late acknowledgements, rejected worker-loss tasks, a prefetch multiplier of one, JSON-only
serialization, and separate `scraping` and `maintenance` queues are configured. Linux containers
are the supported production worker runtime; Windows development uses Docker Compose. A Celery
solo pool is debugging-only and has no parallelism or reliable hard time-limit isolation.

## Retries, cancellation, and dead letters

Application-level retries are authoritative. Celery automatic retries are not used. Retryable
errors receive exponential backoff with bounded jitter and a persisted `available_at` outbox
event. Access denial, invalid configuration, SSRF/robots rejection, and validation failures are
permanent. Phase 1 per-request retries remain bounded by each immutable job configuration.

Cancellation is a PostgreSQL signal. Pending, queued, and retrying runs can become cancelled
immediately; running workers poll between bounded crawl/persistence stages and finalize cancelled.
An in-flight network or browser operation can delay cancellation until its configured timeout.
Celery revoke is not required for correctness.

Exhausted permanent failures create a sanitized PostgreSQL dead-letter record. Replay creates a
new run against the original immutable configuration version and a new outbox event; it never
reopens or mutates the failed run.

## Scheduling

Beat publishes one database-dispatch tick rather than one static entry per schedule. The
dispatcher locks due schedules with `FOR UPDATE SKIP LOCKED`, inserts the unique
`(schedule_id, scheduled_for)` occurrence, applies `skip` overlap and `skip`/`coalesce` misfire
policy, creates the run and outbox atomically, and calculates the next UTC fire time from an IANA
timezone. Cron evaluation occurs in local wall time; ambiguous fall-back times map deterministically
to UTC instants and nonexistent spring-forward times advance to the next valid cron instant.
Backlogs are bounded to one coalesced occurrence.

## Distributed rate limiting

Workers and manual executions use a Valkey Lua script keyed by normalized destination host. It
atomically reserves the next request slot with a TTL. Distributed mode fails closed when Valkey is
unavailable; it never falls back to an unrestricted local limiter. URL validation, redirect checks,
robots enforcement, and crawl limits remain in the Phase 1 transport path. This application-level
control cannot eliminate DNS validation-to-connect races; production deployment still needs
container egress filtering.

## Recovery and monitoring

Bounded maintenance ticks recover expired outbox claims, expired execution leases, stale workers,
retry events, incomplete cancellation, and due schedules. Valid leases and terminal states are
never replaced. Worker heartbeats are persisted; queue depth is cached from Valkey and reported as
unavailable rather than invented when the broker cannot be inspected.

PostgreSQL unavailable: submission and execution coordination fail without publishing work.
Valkey unavailable: submissions remain durable in the outbox; distributed scraping and shared
rate limiting stop safely until it returns. Remaining failure modes include prolonged database
outages, hostile destinations that exhaust bounded resources, and host/network failures outside
Compose. Resource limits, backups, authentication, and full metrics infrastructure remain later
deployment work.

## API and deployment quick reference

New endpoint groups are:

- Execution: `POST /jobs/{id}/enqueue`, `POST /runs/{id}/cancel`, and
  `GET /runs/{id}/attempts`.
- Schedules: CRUD plus enable, disable, trigger, and occurrence history under `/schedules`.
- Dead letters: list, get, replay, and resolve under `/dead-letters`.
- Operations: `/workers`, `/queues`, and `/system/automation`.

```powershell
docker compose up --build --wait
docker compose up -d --scale worker=3
docker compose logs -f worker
docker compose logs -f beat
docker compose ps
```

`POST /api/v1/jobs/{job_id}/enqueue` returns HTTP 202 with `run_id`, immutable configuration
version, current status, and `status_url`. `Idempotency-Key` accepts 1–200 visible ASCII
characters. A repeated equivalent request returns the original run; conflicting reuse returns
HTTP 409.

Troubleshooting order:

1. Check `/health/ready` for PostgreSQL connectivity.
2. Check `/system/automation` for outbox age, worker freshness, and explicit queue availability.
3. Check `docker compose ps`, then dispatcher, worker, and Beat logs.
4. If Valkey was unavailable, leave the run intact; the dispatcher retries its durable outbox
   event. Do not manually publish a second task.
5. Use `POST /runs/reconcile-stale` only as a bounded operator action; it respects valid leases.

