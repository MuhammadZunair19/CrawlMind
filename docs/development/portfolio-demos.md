# Reproducible portfolio demonstrations

Use an isolated browser fixture project with the existing Compose test overlay. Its PostgreSQL and Valkey stores are temporary. Use the fixture stack for controlled local scraping and outbound notification checks.

```powershell
$env:CRAWLMIND_WEB_PORT='3030'
$env:CRAWLMIND_E2E_FIXTURE_PORT='8830'
$env:CRAWLMIND_E2E_COMPOSE='1'
docker compose -p crawlmind-demos -f docker-compose.yml -f tests/e2e/compose.yml up -d --build --wait web
npm --prefix apps/web run e2e -- --grep "visual workflow|scheduled price|authenticated catalog"
```

Choose unused ports if another fixture project is running. To capture screenshots from an automated run, set `CRAWLMIND_SCREENSHOT_DIR` to an absolute folder. Use an example address and generated password for any demo account.

| Demo | Steps and evidence |
|---|---|
| Catalog scraping and export | Open the catalog workflow and run its saved scraping version. Inspect the record explorer and compare the downloaded CSV and JSON to the data on screen. The browser scenarios verify actual CSV and JSON artifact contents. |
| Selector recovery | Use the baseline catalog fixture, apply the known selector change, and rerun. Open recovery, inspect the proposed scope and evidence, and approve the candidate. Compare the original and appended job versions and wait for independent verification. |
| Price monitoring | Run the workflow on the baseline catalog. Switch to `price_changed` and run it again. Inspect the persisted 799 → 679 price event, matched branch, skipped branch and in-app receipt. Webhook delivery in the test targets an isolated local fixture. |
| Worker-loss recovery | Run the scheduled-price browser scenario or the worker-loss PostgreSQL workflow tests. The controlled fixture interrupts its disposable worker, observes reconciliation, and checks the persisted attempt and results. Preserve the existing owner's workflow data. |

For a manual recording, follow the [selector recovery guide](self-healing-demo.md), [workflow demo](workflow-demo.md) and [timed script](../portfolio/demo-script.md). Stop the isolated project using the same name and files while keeping unrelated stacks running.
