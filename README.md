# CrawlMind

<img src="apps/web/src/app/icon.svg" alt="CrawlMind logo" width="54" height="54">

CrawlMind is a self-hosted platform for web scraping, selector recovery, and workflow automation. It extracts typed records from static and JavaScript-rendered pages, tracks changes, and exports data as CSV or JSON.

## Start locally with Docker

Install Docker Desktop on Windows, or Docker Engine with the Compose plugin on Linux. Start Docker and open a terminal in the repository root. On Windows, this checkout is at `E:\CrawlMind`.

If Python is installed on the host, run `python scripts/preflight.py --port 3000` to check Docker, disk space, and the local web port. Docker builds and runs the application, database, broker, and workers.

```sh
docker compose config --quiet
docker compose up -d --build --wait
docker compose ps
```

On the first run, create an administrator. The command prompts for a password twice.

```sh
docker compose exec api python -m crawlmind.auth.cli create-admin --email operator@example.com --name "Local operator"
```

Open [CrawlMind](http://127.0.0.1:3000/login) and sign in with the email and password you chose. Registration, Ollama, and MiniLM are off by default.

### Run your first scrape

1. Open **Scraping jobs → New job**. Enter a public URL you’re authorized to scrape and choose an extraction mode.
2. Add a field with a CSS selector or XPath, preview the extraction, and save the job.
3. Queue a run and open **Executions** to see its status. Inspect and export the records in **Data explorer**.

Use the [controlled workflow demo](docs/development/workflow-demo.md) to try price monitoring, branching, and notifications against a local fixture.

### Logs, restart, and stop

| Task | Command |
|---|---|
| See container status | `docker compose ps` |
| Follow API and worker logs | `docker compose logs --tail 100 -f api web worker` |
| Restart stopped services | `docker compose up -d --wait` |
| Rebuild after source changes | `docker compose up -d --build --wait` |
| Stop the stack and retain named volumes | `docker compose down` |

The frontend health endpoint is `/api/health`. The backend readiness endpoint is `/api/v1/health/ready`. Both are available on the workspace origin.

For local overrides, create a `.env` from [`.env.example`](.env.example) if you need one. Keep your existing `.env` when upgrading. These settings move the local workspace to port 3001.

```dotenv
CRAWLMIND_WEB_PORT=3001
CRAWLMIND_AUTH_ALLOWED_ORIGINS=http://127.0.0.1:3001
```

The local Compose defaults are intended for a loopback workspace. Use the [HTTPS deployment guide](docs/operations/production.md) to run a shared instance.

## Windows development

Use Python 3.12 and Node.js 24. If you already have a project virtual environment, reuse it and run the install commands inside it.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m playwright install chromium
npm.cmd --prefix apps/web ci
```

Run backend tests with disposable PostgreSQL and Valkey. These commands assume loopback ports 55432 and 56379 are free.

```powershell
docker compose -p crawlmind-tests --profile test up -d --wait postgres-test valkey-test
$env:CRAWLMIND_TEST_DATABASE_URL='postgresql+asyncpg://crawlmind_test:crawlmind-test-only@127.0.0.1:55432/crawlmind_test'
$env:CRAWLMIND_TEST_BROKER_URL='redis://127.0.0.1:56379/15'
.\.venv\Scripts\python.exe -m pytest
docker compose -p crawlmind-tests --profile test down
```

For native API and frontend startup, see [frontend development](docs/development/frontend-setup.md#native-development). For the browser integration tests, use the [disposable workflow stack](docs/development/workflow-demo.md).

## Optional AI and deployment

- [Local Ollama and offline MiniLM setup](docs/development/local-ai-setup.md). MiniLM provides advisory similarity suggestions. The offline CPU and pgvector tests passed, and the labelled fixture exposed a false positive at the default threshold. [MiniLM benchmark](docs/benchmarks/phase-4.md#real-offline-minilm-on-december-4-2026)
- [Production-style HTTPS deployment](docs/operations/production.md)
- [Prometheus and Grafana](docs/operations/observability.md)
- [PostgreSQL backup and restore](docs/operations/backup-and-restore.md)
- [Storage and troubleshooting](docs/operations/troubleshooting.md)

## Authenticated API example

The API is under `/api/v1` on the workspace origin. This PowerShell example signs in and retains the CSRF header for subsequent write requests.

```powershell
$origin = 'http://127.0.0.1:3000'
$credential = Get-Credential -UserName 'operator@example.com' -Message 'CrawlMind login'
$loginBody = @{
    email = $credential.UserName
    password = $credential.GetNetworkCredential().Password
} | ConvertTo-Json

Invoke-RestMethod "$origin/api/v1/auth/login" -Method Post -ContentType 'application/json' `
    -Headers @{ Origin = $origin } -Body $loginBody -SessionVariable crawlSession | Out-Null

$csrf = $crawlSession.Cookies.GetCookies([uri]$origin)['crawlmind_csrf'].Value
$writeHeaders = @{ Origin = $origin; 'X-CSRF-Token' = $csrf }

Invoke-RestMethod "$origin/api/v1/jobs" -WebSession $crawlSession
```

When running the API directly, Swagger and OpenAPI are available on its private development port at `/docs` and `/openapi.json`. The Compose frontend forwards versioned API routes.

## Project resources

[Architecture](docs/architecture/overview.md) · [Demos](docs/development/portfolio-demos.md) · [Screenshots](docs/screenshots/README.md) · [Benchmarks](docs/benchmarks/phase-8.md) · [Release readiness](docs/release/v1.0.0-readiness.md)

Built by Muhammad Zunair. [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [MIT license](LICENSE)
