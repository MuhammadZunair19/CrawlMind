# Workflow builder

Open **Workflows**, then **New workflow**. The initial manual trigger can be replaced by a schedule trigger. Select or drag a node from the library, then connect its output handle to the next node’s input. Select a node to configure it in the inspector. Choose an existing scraping job from your account and leave its version blank to resolve the job’s current version at admission.

Use **Validate** to check the graph and resource references before saving. **Save workflow** publishes the graph. Graph changes create immutable versions. Layout and workflow metadata changes advance the edit revision. If another browser saved first, the editor preserves your local draft and shows a conflict. The version history can restore a previous graph as a new version. Save or discard edits before opening another page.

Enable **Allow execution** in Workflow settings. For a scheduled graph, also enable its trigger and set a valid five-field cron expression and IANA timezone. Scheduled templates open disabled so that you can inspect them first. **Execute** queues the current published graph on demand. Run detail uses persisted node statuses and events. Select a step to inspect its input references, attempts, output summary, linked scraping run, and any recovery or delivery. CSV and JSON downloads are available on successful output nodes until they expire.

## Node inventory

| Node | Inputs | Behavior |
| --- | --- | --- |
| Manual trigger | None | Begins an authenticated, on-demand run. |
| Schedule trigger | None | Schedules a run using cron, timezone, and misfire settings. |
| Scrape job | Trigger | Resolves an owned job version and runs it through CrawlMind’s distributed scraper. Supports pinned versions and optional partial results. |
| Filter rows | Records or changes | Compares a field using equality, ordering, contains, or null checks. |
| Transform records | Records | Selects, drops, renames, trims, converts, normalizes and formats fields. Supports add, subtract, multiply and divide. |
| Validate records | Records | Checks required fields, types, numeric ranges, allowed values and optional stored extraction evidence. |
| Deduplicate | Records | Uses canonical content fingerprints over complete rows or configured identity fields. |
| Aggregate | Records | Computes count, sum, average, minimum or maximum, with optional grouping. |
| Condition | Records or changes | Tests record count or whether any row matches a predicate. Returns a true or false handle with the input data. |
| Detect changes | Records from one scrape | Reuses stored observations. Emits added, modified and explicitly verified removed records. |
| Notify | Trigger, records, or changes | Renders a literal template and records one delivery when applicable. The first input row supplies template values. |
| CSV output | Records or changes | Stores a bounded CSV with spreadsheet formula protection. |
| JSON output | Records or changes | Stores a bounded JSON document with a record count and records. |

The API supplies node configuration schemas and limits. Nested settings such as predicates and field checks accept JSON in the inspector. Preview a notification from its node inspector. **Notifications** manages optional channels, explicit test sends, and delivery history. A configured external provider is unnecessary for built-in in-app history.

## API inventory

All paths below use `/api/v1` and an authenticated account. Browser writes require the existing origin and CSRF checks. List endpoints that take `offset` and `limit` apply a stable order.

| Resource | Methods and paths |
| --- | --- |
| Workflow registry | `GET /workflow-node-types`, `POST /workflows/validate` |
| Workflow definitions | `POST, GET /workflows`, `GET, PATCH, DELETE /workflows/{id}` |
| Versions | `GET /workflows/{id}/versions`, `GET /workflows/{id}/versions/{version}`, `POST /workflows/{id}/versions/{version}/restore` |
| Run submission and history | `POST /workflows/{id}/execute`, `GET /workflows/{id}/runs`, `GET /workflows/{id}/occurrences` |
| Run details and cancel | `GET /workflow-runs/{id}`, `GET /workflow-runs/{id}/nodes`, `GET /workflow-runs/{id}/events`, `POST /workflow-runs/{id}/cancel` |
| Outputs | `GET /workflow-runs/{id}/artifacts/{artifact_id}` |
| Templates and dashboard | `GET /workflow-templates`, `GET /workflow-templates/{id}`, `POST /workflow-templates/{id}/instantiate`, `GET /workflow-overview` |
| Monitoring | `POST, GET /monitoring-rules`, `PATCH, DELETE /monitoring-rules/{id}`, `GET /change-events`, `GET /monitored-jobs`, `GET /monitored-jobs/{id}/observations` |
| Channels | `POST, GET /notification-channels`, `PATCH, DELETE /notification-channels/{id}`, `POST /notification-channels/{id}/test`, `POST /notification-channels/{id}/rotate` |
| Delivery and preview | `POST /notification-preview`, `GET /notifications`, `GET /notification-deliveries` |

Run submission returns `202`. Supply `Idempotency-Key` to retry the same published-version submission safely. A mismatched reuse, disabled workflow, active overlap or exceeded quota returns `409`. Invalid inputs or graph connections return `422`. A foreign or unavailable resource returns `404`.
