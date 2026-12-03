# Phase 7 workflow architecture

Phase 7 adds a bounded DAG to the existing application. The REST API owns access checks and publication. PostgreSQL owns graphs, schedules, runs, node leases, output references, and notification history. The transactional outbox publishes node IDs and generations. Existing Celery workers execute nodes and Beat advances workflow schedules and waiting nodes through the existing maintenance tasks.

```mermaid
flowchart LR
  Editor[React Flow editor] --> API[Authenticated workflow API]
  API --> DB[(PostgreSQL)]
  Beat[Existing Beat tasks] --> DB
  DB --> Outbox[Shared transactional outbox]
  Outbox --> Worker[Existing scraping worker]
  Worker --> Child[Existing job execution coordinator]
  Child --> DB
  Worker --> DB
  Worker -. optional .-> Provider[Notification adapters]
```

## Decisions

- Publish validated JSON. A canonical hash ignores ordering of node and edge declarations and excludes canvas coordinates. PostgreSQL protects published versions. The editor uses an optimistic revision when saving graph and layout changes.
- A run records the selected workflow version and the exact job version chosen for each scrape node. Child admission uses the established coordinator and attaches the child in the same database transaction. A worker releases its slot while the child runs.
- For a fan-in, every selected predecessor must succeed. A conditional edge is selected by its true or false handle. Unselected paths are skipped. A failed required predecessor skips dependent steps, while independent branches can finish.
- Observation IDs and bounded node payloads carry data. Monitoring compares observations from complete, comparable scopes. Partial and failed scrapes leave the baseline unchanged. Removal detection requires positive evidence of a bounded complete scope.
- Notification channel credentials use authenticated encryption and stay outside broker messages. Manual delivery tests require an explicit account action. A send with an ambiguous outcome is recorded for review.
- Build on owner-scoped Phase 6 APIs, retire temporary artifacts separately from authoritative history, and use disposable fixtures for verification.

## Persistence and execution

Alembic revision `20261202_06` follows `20261202_05`. Workflow definitions, immutable versions, runs, node runs, events, schedule occurrences, and temporary artifacts have dedicated tables. Monitoring has rules, per-workflow-version and per-job-version baseline references, and idempotent change events. Notification channels and deliveries have separate tables. PostgreSQL checks constrain state and outbox targets. Forward migration preserves earlier records. Downgrade removes Phase 7 tables and their outbox messages.

The API acquires the workflow lock and checks account capacity, archive and enable state, optimistic revision on edits, idempotency on submissions, and owned references. A run stores the workflow version and exact job version pins before the first task can publish. Each outbox notification carries only the persistent target ID and generation. The worker claims a node under the workflow run lock, starts a lease and heartbeat, and uses the same lease plus generation to commit a result. Waiting scrape and delivery nodes are reconciled each schedule tick. A retry uses a new generation. Cancellation and deadlines fence outstanding nodes and propagate to unfinished child scrapes linked to the workflow. Active provider delivery may already be in flight.

Processing uses bounded persisted JSON and typed observation references. Every ready node has an explicit predecessor list. A join waits for all inbound predecessor statuses and, after branch resolution, requires every selected predecessor to have succeeded. A failed required predecessor propagates a dependency skip until a join can decide its own fate. The failed status maps to partial success when independent non-trigger work has already succeeded.

## Monitoring semantics

The first successful nonempty observation set establishes a baseline. Recorded fields are compared by persistent record identity, within the same workflow and job versions. Failed, empty and partially successful crawls leave the baseline untouched. Removals require a configured complete, one-page scope, successful coverage, the same URL, and a matching prior complete scope. A single page missing from a multi-page crawl cannot create removal events. Field changes preserve previous and current values, compatible Decimal deltas, and matching monitoring rule IDs. Change events stay in history when temporary execution outputs expire.

The Phase 7 UI and CLI use the existing self-hosted API, worker, Beat and dispatcher topology. The controlled Docker overlay supplies local fixture destinations. See the [builder and API inventory](../development/workflow-builder.md), [fixture demonstrations](../development/workflow-demo.md), and [security model](../security/workflow-security.md).
