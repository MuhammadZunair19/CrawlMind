# Frontend development

Use Python 3.12, Node 24, npm, Docker Desktop on Windows, and Chromium for browser tests. The frontend lockfile pins the Next.js, React, Tailwind, Radix, TanStack, and test stack. No provider credentials are required.

## Start with Docker Compose

```powershell
Copy-Item .env.example .env
docker compose up -d --build --wait
docker compose exec api python -m crawlmind.auth.cli create-admin --email operator@example.com --name "Local operator"
Invoke-RestMethod http://127.0.0.1:3000/api/health
```

Sign in at [CrawlMind](http://127.0.0.1:3000/login). Backend API requests use the same browser origin under `/api/v1`. The API’s container port stays inside Compose. Keep an existing `.env` if you are upgrading a workspace and apply the new authentication settings individually. Taking down regular development services preserves their named volumes.

## Native development

Use a migrated PostgreSQL 17 instance with pgvector. Use Linux workers or the existing Compose workers for distributed execution. Set the native API process's PostgreSQL and Valkey URLs to deliberately exposed development services as needed.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m playwright install chromium
# Configure CRAWLMIND_DATABASE_URL and CRAWLMIND_BROKER_URL for your development database and broker.
.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\python.exe -m crawlmind.auth.cli create-admin --email operator@example.com --name "Local operator"
.\.venv\Scripts\uvicorn.exe crawlmind.main:app --host 127.0.0.1 --port 8000 --no-access-log --no-proxy-headers
```

In a second terminal:

```powershell
Set-Location apps/web
npm ci
Copy-Item .env.example .env.local
npm run dev
```

Only server code reads `CRAWLMIND_INTERNAL_API_URL`. Configure the exact browser origin on the API if the frontend port differs from 3000. The backend’s native OpenAPI and Swagger endpoints are on the native port. The Compose frontend relays only versioned API routes.

## Verify or regenerate API types

```powershell
npm run api:generate
npm run api:check
npm run lint
npm run typecheck
npm run test
npm run build
```

The generator reads FastAPI’s OpenAPI document from the project virtual environment on Windows. On Linux it uses `python`. Set `CRAWLMIND_PYTHON` to an absolute Python executable path to override either.

See the [disposable browser workflows](demo-guide.md), [shared HTTPS settings](../security/authentication.md), and [verification results](../../PROGRESS.md).
