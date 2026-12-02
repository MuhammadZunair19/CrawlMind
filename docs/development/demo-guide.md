# Reproduce the full-stack demonstration

The browser tests and demo server use real PostgreSQL, Valkey, Celery transport, and HTTP scraping against a loopback catalog. Fixtures switch the HTML from the reference product cards to renamed classes. The fixture server is a test entry point with an injected test-only URL policy. Compose never enables it.

## Start disposable services

From the project root:

```powershell
docker compose --profile test up -d --wait postgres-test valkey-test
$env:CRAWLMIND_TEST_DATABASE_URL = 'postgresql+asyncpg://crawlmind_test:crawlmind-test-only@127.0.0.1:55432/crawlmind_test'
$env:CRAWLMIND_TEST_BROKER_URL = 'redis://127.0.0.1:56379/15'
$env:CRAWLMIND_DATABASE_URL = $env:CRAWLMIND_TEST_DATABASE_URL
.\.venv\Scripts\alembic.exe upgrade head
```

The test database must end in `_test`. The test broker uses database 15. Keep both dedicated to fixtures while the browser suite runs.

## Run Playwright and capture screenshots

```powershell
Set-Location apps/web
npm ci
npm run build
npx playwright install chromium
$env:CRAWLMIND_SCREENSHOT_DIR = (Join-Path (Resolve-Path ../..) 'docs/screenshots')
npm run e2e
```

Playwright starts the fixture API on port 8830 and the production frontend on port 3030. Tests create fresh accounts and actual records, switch the catalog DOM, approve a candidate, and check the linked verification run. A temporary operator account is generated for that test run. The test runner stops the fixture servers when it exits.

## Keep a workspace open for a walkthrough

In a terminal with the disposable variables above, run the fixture API:

```powershell
.\.venv\Scripts\python.exe tests/e2e/server.py
```

In a second terminal, from the root:

```powershell
.\.venv\Scripts\python.exe tests/e2e/demo.py
```

The demo command prompts for a password and creates a fresh account. It runs two catalog jobs, triggers a real scheduled occurrence, disables the schedule, and changes the catalog. It prints the account email and the review URL after candidate analysis. In a third terminal:

```powershell
Set-Location apps/web
$env:CRAWLMIND_INTERNAL_API_URL = 'http://127.0.0.1:8830'
npm ci
npm run build
npm run start -- --port 3030
```

Sign in on port 3030, then approve the candidate. Inspect the separate verification execution and the immutable version comparison. Visit Data explorer to download real bounded CSV and JSON exports. The AI playground shows the disabled provider state for this fixture environment.

Stop the two fixture servers when finished. For fixtures you started, remove the temporary PostgreSQL and Valkey containers with `docker compose --profile test rm --stop --force postgres-test valkey-test`. The fixture data is disposable. Existing development service volumes stay separate.
