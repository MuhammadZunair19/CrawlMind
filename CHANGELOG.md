# Changelog

## v1.0.0 candidate

- Added checked DNS-to-socket transport for HTTP and browser scraping.
- Added production Compose configuration with private infrastructure, Valkey authentication, Caddy HTTPS and bounded logs.
- Added bearer-protected Prometheus metrics, provisioned Grafana dashboards and local alert rules.
- Added bounded retention with a dry-run report, host preflight and disposable PostgreSQL backup and restore verification.
- Updated vulnerable dependencies and CI security checks. Removed the unused Scrapy dependency.
- Added operational, benchmark and portfolio documentation.
- Verified real offline MiniLM inference, vector persistence and pgvector search. The labelled fixture exposed one false positive at the default threshold.

This version remains proposed. See the [release assessment](docs/release/v1.0.0-readiness.md) for verified gates and remaining limitations. MiniLM inference remains optional and requires locally installed weights and dependencies.

## Phase 7

Shipped durable workflow DAGs, conditional branching, change monitoring, exports, encrypted notification channels and the browser workspace. [Phase 7 verification](PROGRESS.md#phase-7-verification)
