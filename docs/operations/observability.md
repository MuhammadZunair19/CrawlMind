# Observability

Use the observability Compose overlay on either the standard stack or the production stack. Generate independent secrets for Grafana and metrics with `openssl rand -hex 32`. The default secret paths are `.secrets/grafana-password` and `.secrets/metrics-token`. On Linux, restrict the parent directory to the operator and ensure the Compose-mounted files are readable by the different container users. Grafana's initial password is applied when its volume is initialized. Rotate an existing Grafana administrator via Grafana.

```bash
docker compose -f docker-compose.yml -f compose.observability.yml --profile observability up -d --wait
docker compose -f docker-compose.yml -f compose.observability.yml --profile observability exec -T prometheus promtool check config /etc/prometheus/prometheus.yml
```

Grafana binds to loopback port 3090 by default. Sign in as `operator` unless you configured a different username. From a remote workstation, use a private tunnel. The API's `/internal/metrics` is disabled by default and requires the configured bearer token when enabled. The frontend and public reverse proxy do not route the endpoint.

| Source | Semantics |
|---|---|
| API counter and latency histogram | Count and duration from the one API process exposed to Prometheus. Duration measures time to response headers. A streaming export can continue afterward. |
| PostgreSQL snapshot | The exporter reads persisted execution and current lease state once per scrape, with a 10-second cache and a three-second collection budget. Multiple task processes do not multiply execution totals. |
| Execution series with `_last_hour` | Sliding-window gauges. Use them as counts in the stated window. A decrease as rows age out is normal. |
| Valkey snapshot | Three known queues. Backlog counts ready items. Active leases are tracked separately in PostgreSQL. |
| Model and token metrics | Model availability appears only when AI is enabled. Token series appear only when a provider reported them. |

If you run several API replicas, sum the per-replica HTTP counters and histograms. Query persisted state from one exporter target per database. A shared database metric from each replica represents the same state.

Prometheus scrapes every 20 seconds and evaluates rules every 30 seconds. Retention is seven days or 768 MB of retained blocks. Allow space for the active head block and write-ahead log as well. The included rules report sustained API or database failure, missing workers, delayed outbox or schedules, expired leases, and repeated scraping, AI, or delivery failure. Scraping failure ratios require at least ten terminal runs in the observed window. Alert rules are local. The topology includes no external receiver. Use the host preflight for Docker storage because container filesystem metrics cannot reliably report Windows Docker virtual disk headroom.

Use `docker compose logs --since 15m api worker maintenance-worker beat outbox-dispatcher` to correlate durations, statuses and internal IDs. Delivery outcomes that are ambiguous should be investigated before retrying.

- [Prometheus version](https://github.com/prometheus/prometheus/releases/tag/v3.16.0)
- [Grafana Docker installation](https://grafana.com/docs/grafana/latest/setup-grafana/installation/docker/)
