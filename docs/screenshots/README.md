# CrawlMind browser screenshots

Playwright captured these views from the production frontend and a disposable FastAPI, PostgreSQL, Valkey, and Celery fixture workspace. Job records, activity, and recovery evidence came from actual fixture executions.

| Screen | Capture |
|---|---|
| Workspace overview | [Dashboard](dashboard.png) |
| Visual job creation | [Extraction step](job-creation-wizard.png) |
| Job details | [Immutable version history](job-details.png) |
| Executions | [Execution history](execution-history.png) |
| Data explorer | [Stored catalog records](data-explorer.png) |
| AI playground | [Local inference disabled](ai-playground.png) |
| Recovery center | [Awaiting approval](recovery-center.png) |
| Selector comparison | [Original and proposed selectors](selector-comparison.png) |
| Administration | [Infrastructure and workers](infrastructure.png) |
| Mobile | [375 px dark workspace](mobile-dark.png) |

## Phase 7 workflow captures

Playwright captured the workflow pages during the final passing run on December 3, 2026. FastAPI and Next.js ran in the isolated Docker browser fixture stack.

| Screen | Capture |
|---|---|
| Workflow builder | [Published CSV pipeline](workflow-builder.png) |
| Node configuration | [Record validation settings](workflow-node-configuration.png) |
| Workflow execution graph | [Completed pipeline and artifact](workflow-execution-graph.png) |
| Conditional workflow | [Price drop branch and skipped branch](workflow-conditional.png) |
| Change monitoring | [Persisted price history and change event](workflow-change-monitoring.png) |
| Notification history | [In-app alert and retried fixture delivery](workflow-notification-history.png) |
| Template library | [Four workflow templates](workflow-template-library.png) |

To repeat the captures, follow the [Phase 6 demo](../development/demo-guide.md) or the [Phase 7 workflow demo](../development/workflow-demo.md).

## Phase 8 observability

Playwright captured Grafana from the isolated monitoring stack on December 3, 2026. The browser successfully queried the provisioned Prometheus datasource and rendered real readiness, worker heartbeat and backlog samples.

| Screen | Capture |
|---|---|
| Grafana system overview | [Readiness and worker availability](grafana-system.png) |
| Grafana worker and queue dashboard | [Queue depth, leases and schedule lag](grafana-workers.png) |

## Phase 8 workflow rerun

The Chromium suite captured these screens from the security-updated API and frontend images. Both views use the isolated catalog and persisted workflow outputs.

| Screen | Capture |
|---|---|
| Workflow execution | [Completed run with its persisted node timeline and export](phase8-workflow-execution.png) |
| Catalog change monitoring | [Detected price decrease and historical values](phase8-price-monitoring.png) |
