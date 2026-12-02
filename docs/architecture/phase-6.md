# Phase 6 full-stack architecture

The browser talks to one Next.js origin. The App Router relays versioned API requests to an operator-configured internal FastAPI origin. Dynamic pages validate the session server-side, and the API independently authenticates and authorizes every dataset request. The same database and outbox continue to coordinate Celery, Beat, scraping, AI, and recovery.

```mermaid
flowchart LR
  Browser --> Web[Next.js dashboard and same-origin API relay]
  Web --> API[FastAPI session and ownership checks]
  API --> DB[(PostgreSQL jobs, sessions, audit and outbox)]
  DB --> Dispatch[Outbox dispatcher]
  Dispatch --> Broker[(Valkey)]
  Beat --> Broker
  Broker --> Worker[Scraping and maintenance workers]
  Broker -. optional .-> AI[Local AI worker]
  Worker --> DB
  AI --> DB
```

## Workspace structure

| Location | Responsibility |
|---|---|
| `apps/api/src/crawlmind/auth` | Session and password primitives, ownership predicates, authorization quotas, operator CLI |
| `apps/api/src/crawlmind/api` | Account, admin, dashboard, and owned REST resources |
| `apps/api/src/crawlmind/database/accounts.py` | Account, session, audit, and request-counter mappings |
| `apps/web/src/app` | Server route protection, layouts, and same-origin relay |
| `apps/web/src/features` | Workflow-specific dashboard screens and forms |
| `apps/web/src/components` | Responsive shell, accessibility, Radix/shadcn-style primitives, TanStack tables and queries |
| `apps/web/src/lib` | Fetch transport, server session checks, generated OpenAPI types |
| `apps/web/tests`, `tests/e2e` | Component tests, browser workflows, and disposable fixture server |

## API additions

| Method | Path under `/api/v1` |
|---|---|
| GET, POST | `GET /auth/options`, `POST /auth/register`, `POST /auth/login` |
| GET, PATCH | `/auth/me` |
| POST | `/auth/logout`, `/auth/logout-all`, `/auth/change-password` |
| GET, DELETE | `GET /auth/sessions`, `DELETE /auth/sessions/{session_id}` |
| GET, PATCH | `GET /admin/users`, `PATCH /admin/users/{user_id}`, `GET /admin/audit` |
| GET | `/dashboard/overview`, `/dashboard/activity`, `/dashboard/execution-trends` |
| POST | `/schedules/preview` |
| GET | `/records/{record_id}/observations` |

Collections preserve their existing page conventions. Recovery uses offset and limit. Job and run responses include current summary details, and records and exports share the same ownership and search predicates. Dashboard counts come from persisted rows. Recovery rate is null when there are no terminal attempts. Trends group by submission date in UTC and use observed run statuses. Account preferences control general timestamp display.

## Dashboard pages

| Area | Routes and workflows |
|---|---|
| Account | `/login`, `/register`, `/settings/profile`, `/settings/security`, `/settings/preferences` |
| Overview | `/dashboard` with trends, job and run counts, activity, recoveries, schedules |
| Jobs | `/jobs`, `/jobs/new`, `/jobs/[id]`, `/jobs/[id]/edit`. The detail page includes configuration, version diffs and restore, associated executions, records, schedules, recovery. |
| Executions | `/executions`, `/executions/[id]`. Active run details poll with bounded retries and pause in background tabs. |
| Schedules | `/schedules`, `/schedules/new`, `/schedules/[id]` with server-side previews and occurrence history |
| Data | `/data`, `/data/[record_id]` with bounded filtered exports, historical evidence, and optional semantic suggestions |
| AI | `/ai` with schema, selector and extraction operations from the local queue |
| Recovery | `/recovery`, `/recovery/[attempt_id]` with selector comparison, review and verification history |
| Dead letters | `/dead-letters`, `/dead-letters/[id]` |
| Administration | `/infrastructure`, `/settings/admin/users`, `/settings/admin/audit` |

Mutations invalidate TanStack Query state. Asynchronous actions link to persisted run or operation IDs returned by FastAPI. Logout clears the cache and navigates through a fresh document. Loading, error, disabled, empty and zero states have distinct meanings. The recovery comparison shows independent validation counts and scores. Raw extracted candidate samples are outside the stored evidence, and original and verified records are available via their run links.

Phase 7 can attach new account-owned workflow resources to the same authorization and outbox boundaries. Current versions, selector plans, and observed records remain historical inputs.

See [authentication](../security/authentication.md), [authorization](../security/authorization.md), [frontend setup](../development/frontend-setup.md), and [verified results](../../PROGRESS.md).
