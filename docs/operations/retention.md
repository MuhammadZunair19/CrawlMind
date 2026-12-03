# Retention

The maintenance worker applies bounded cleanup in batches. The operator command reports one eligible batch per category by default.

```shell
docker compose exec api python -m crawlmind.monitoring.retention
docker compose exec api python -m crawlmind.monitoring.retention --apply
```

| Data | Default retention |
|---|---|
| Workflow CSV and JSON artifacts and temporary node output | 7 days, through `CRAWLMIND_WORKFLOW_OUTPUT_RETENTION_DAYS` |
| Expired sessions and request-rate buckets | Sessions are eligible seven days after expiration. Buckets are eligible as soon as their window expires. |
| Security audit events | 90 days, through `CRAWLMIND_AUTH_AUDIT_RETENTION_DAYS` |
| Terminal notification message text | 90 days, through `CRAWLMIND_NOTIFICATION_DETAIL_RETENTION_DAYS`. Provider, status, attempt count, timing and error code remain. |
| Completed AI request payloads | 30 days, through `CRAWLMIND_AI_REQUEST_RETENTION_DAYS`. The result, validation summary, usage and provenance remain. |
| Worker heartbeat metadata | 30 days, through `CRAWLMIND_WORKER_METADATA_RETENTION_DAYS` |
| Container stdout and stderr | Three rotating files up to 10 MB per container |

Each command reports up to `CRAWLMIND_RETENTION_BATCH_SIZE` rows per category, currently 250. Dry runs report eligible rows without locking them. Concurrent maintenance may change the next result. Apply uses row locks and skips locked rows. The authority for jobs, immutable configurations, extracted records and historical observations, workflow definitions, recovery history and notification receipts remains PostgreSQL.
