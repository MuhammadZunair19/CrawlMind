# CrawlMind

<img src="apps/web/src/app/icon.svg" alt="CrawlMind logo" width="58" height="58">

**Self-hosted web scraping, selector recovery and workflow automation.** Built by Muhammad Zunair.

Sites change even when the data you need stays the same. CrawlMind tracks the selectors and job version behind each observation, lets you review selector repairs against evidence, and runs workflows that export data or respond to meaningful changes.

![CrawlMind workspace overview](docs/screenshots/dashboard.png)

## What it does

- Fetch static and JavaScript-rendered pages using HTTPX or Playwright. Extract typed data with CSS or XPath.
- Queue jobs and cron schedules with Celery and Valkey. Use PostgreSQL for version history, idempotency, worker leases, retries and record provenance.
- Review validated selector repairs, approve an immutable configuration version and verify it with a fresh run. Guarded rollback preserves the configuration history.
- Publish typed workflows with a React Flow editor. Compare observations, branch on changes, export CSV or JSON, and receive in-app or optional external notifications.
- Use account-scoped jobs, runs, exports and workflow data. Inspect infrastructure from an administrator workspace.
- Enable local Ollama only when needed. Optional MiniLM similarity requires a separate offline installation.

| Workflow editor | Selector recovery |
|---|---|
| ![Workflow editor](docs/screenshots/workflow-builder.png) | ![Selector comparison](docs/screenshots/selector-comparison.png) |

## Architecture

```mermaid
flowchart LR
    Browser --> Web[Next.js workspace]
    Web --> API[FastAPI]
    API --> Postgres[(PostgreSQL and pgvector)]
    Postgres --> Dispatcher[Outbox dispatcher]
    Dispatcher --> Valkey[(Valkey)]
    Valkey --> Workers[Celery workers]
    Workers --> Postgres
    Workers --> Guard[Checked HTTPX and Chromium egress]
    Workers -. optional .-> Ollama[Local Ollama]
    Prometheus -. private scrape .-> API
    Grafana --> Prometheus
```

The stack uses Python 3.12, FastAPI, SQLAlchemy, Alembic, PostgreSQL 17 with pgvector, Celery, Valkey, HTTPX, Playwright, Next.js, TypeScript and React Flow. LangGraph coordinates local model extraction. Caddy, Prometheus and Grafana are optional overlays. [Architecture and tradeoffs](docs/architecture/overview.md)

## Quick start

Install Docker Engine or Docker Desktop with Compose. Check the host port and storage before building.

```shell
python scripts/preflight.py --port 3000
docker compose up -d --build --wait
docker compose exec api python -m crawlmind.auth.cli create-admin --email operator@example.com --name Operator
```

Open the workspace at `http://127.0.0.1:3000` and sign in with the operator credentials you set. Registration is disabled by default. Configure it deliberately for a shared deployment.

## Windows development

Run from the repository root in PowerShell. Python 3.12, Node.js 24, Docker Desktop, and an installed Chromium browser support the full development checks.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
python -m playwright install chromium
npm --prefix apps/web ci
docker compose --profile test up -d --wait postgres-test valkey-test
$env:CRAWLMIND_TEST_DATABASE_URL='postgresql+asyncpg://crawlmind_test:crawlmind-test-only@127.0.0.1:55432/crawlmind_test'
$env:CRAWLMIND_TEST_BROKER_URL='redis://127.0.0.1:56379/15'
ruff format --check .
ruff check .
mypy apps/api/src
pytest
```

For the real browser regression use the disposable Compose fixture overlay. The [workflow demo](docs/development/workflow-demo.md) documents the launch, credentials and screenshot options. The [frontend setup](docs/development/frontend-setup.md) covers native development.

## Deployment and operations

- [Production-style HTTPS with Caddy](docs/operations/production.md)
- [Prometheus and Grafana](docs/operations/observability.md)
- [Backup and disposable restore](docs/operations/backup-and-restore.md)
- [Retention and cleanup](docs/operations/retention.md)
- [Windows storage and troubleshooting](docs/operations/troubleshooting.md)

The versioned API is under `/api/v1`. The backend exposes its OpenAPI document at `/openapi.json` and interactive API docs at `/docs` when accessed directly through a private development endpoint. Browser mutations require the authenticated session, matching origin and the CSRF header. Use the [generated TypeScript contracts](apps/web/src/lib/api.generated.ts) for exact payloads.

## Demonstrations

1. Scrape a fixture catalogue asynchronously and inspect its actual CSV and JSON exports.
2. Change a price selector, review evidence, approve the repair and verify the appended job version.
3. Run a price baseline, change 799 to 679, and inspect the chosen branch and in-app receipt.
4. Stop a disposable worker and observe lease recovery and consistent persisted data.

[Four reproducible demos](docs/development/portfolio-demos.md) · [Screenshot gallery](docs/screenshots/README.md)

## Measurements and verification

- The Phase 8 deterministic extraction rerun matched 85.71% of exact records and reached 96.77% field F1 on six fixture cases. An earlier live Ollama run measured 100% hybrid field F1 and 66.67% AI-only field F1 on that same sample. [Extraction benchmark](docs/benchmarks/phase-4.md)
- Deterministic selector recovery improved exact record match from 37.5% to 87.5% on six held-out cases. Earlier live Ollama recovery produced three suggestions across the sampled cases. None passed independent validation. [Recovery benchmark](docs/benchmarks/phase-5.md)
- Five Phase 8 Chromium scenarios passed against a disposable Compose fixture stack. The release report records the backend, frontend, runtime and database checks and the outstanding gates. [v1.0.0 readiness](docs/release/v1.0.0-readiness.md)

## Security and limits

The application checks destination addresses, constrains crawl scope, validates browser origins and scopes application data by owner. PostgreSQL holds credentials only as required by the relevant boundary, including hashes for sessions and encrypted external notification settings. Outbound connections, model inputs and candidate selectors have independent validation.

Deploy network-level egress restrictions if a compromised process must be contained. The benchmark workload is intentionally small. Live MiniLM inference and embedding quality remain unverified without a local installation. The [local AI guide](docs/development/local-ai-setup.md) explains how to configure optional Ollama and offline embeddings. Future work includes larger representative workloads and stronger host-level egress isolation. [Security audit](docs/architecture/production-readiness-audit.md)

## Contributing and license

CrawlMind is maintained by Muhammad Zunair. See [CONTRIBUTING.md](CONTRIBUTING.md), [SECURITY.md](SECURITY.md) and the existing [MIT license](LICENSE).
