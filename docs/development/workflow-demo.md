# Controlled Phase 7 workflow demonstrations

## Windows and Docker

From the repository root, use a dedicated Compose project, an available pair of loopback ports, and the Node version in the frontend package. The test overlay expects ports 3030 and 8830. It uses tmpfs volumes, a PostgreSQL database ending in `_test`, Valkey index 15, and a controlled catalog and webhook receiver. Run these commands in PowerShell.

```powershell
$env:CRAWLMIND_WEB_PORT = "3030"
$env:CRAWLMIND_E2E_ADMIN_EMAIL = "workflow-operator@example.com"
$env:CRAWLMIND_E2E_ADMIN_PASSWORD = [guid]::NewGuid().ToString("N")
docker compose -f docker-compose.yml -f tests/e2e/compose.yml -p crawlmind-workflow-demo up -d --build --wait web
npm --prefix apps/web ci
npm --prefix apps/web exec -- playwright install chromium
$env:CRAWLMIND_E2E_COMPOSE = "1"
npm --prefix apps/web run e2e
```

Open `http://127.0.0.1:3030` to reproduce the scenarios interactively. The fixture catalog is `http://127.0.0.1:8830/__fixture/catalog`. Use HTTP rendering with `.product` as the container, `.product-name` as required `title` and the identity field, and `.product-price` as numeric `price` normalized with the money format.

1. Instantiate the **Structured data pipeline** template or build Manual start → Scrape job → Validate records → CSV output. Execute it and download the CSV from its output node. The fixture contains Laptop A and Laptop B.
2. Instantiate **E-commerce price monitor** for the same job, enable the workflow, and save. To make a controlled occurrence immediately due, send a fixture-only POST to `/__fixture/workflows/{id}/due` on port 8830. The first successful check sets the baseline and takes the false branch. Trigger a new check after changing to the fixture scene with `Invoke-RestMethod -Method Post http://127.0.0.1:8830/__fixture/scene/price_changed`. The decrease from 799 to 679 takes the true branch and records one in-app delivery. Open **Monitoring** for the persisted previous and current values, then select the field to show this record’s history.
3. **Job listing monitor** uses new record identities with titles. Bind it to an authorized listing job, establish a baseline, then introduce a new record on the controlled page. The monitoring step compares authoritative stored identities, even with a normalization step upstream.
4. **AI-enhanced extraction** requires an existing hybrid job with evidence configured. The Docker browser fixture disables Ollama. A hybrid job without deterministic fallback reports `ai_disabled`; the deterministic CSV flow remains available. Enable a local provider only when you intend to exercise real inference.
5. The browser webhook test explicitly sends to the isolated receiver. The first HTTP attempt gets `503`; the second gets `204` with the same delivery identity. The API response contains channel and delivery metadata with no credential.
6. The PostgreSQL interruption test pauses a disposable Celery process after a node claim, kills that process, and waits for the lease to expire. A new worker picks up the higher generation. A late write from the old generation is ignored.

To write browser captures into a directory, set `CRAWLMIND_SCREENSHOT_DIR` before running Playwright. Captures from the workflow run and the original Phase 6 application are indexed in the [screenshot gallery](../screenshots/README.md).

When finished with the named fixture project, remove only that project.

```powershell
docker compose -f docker-compose.yml -f tests/e2e/compose.yml -p crawlmind-workflow-demo down --volumes
```

The ordinary Compose workflow uses the production URL-safety policy. The browser fixture server supplies its own local-only test policy in test code and is excluded from ordinary application startup.
