# Contributing

Read [AGENTS.md](AGENTS.md) and the active phase in [PLAN.md](PLAN.md). Keep changes within the owning module and use documented protocols at storage, scraping, AI and notification boundaries. Add focused regressions for affected security and cleanup behavior. Update [PROGRESS.md](PROGRESS.md) with the commands and results you actually observed.

Run Ruff formatting and linting, strict mypy, and pytest. Run integration suites against a disposable PostgreSQL database ending with `_test` and an isolated Valkey service. Run frontend lint, type checks, unit tests and the production build. Use the real Playwright fixture overlay for browser-visible behavior. Keep test-only private network access in explicit test fixtures.

Use version-pinned local fixtures for scraping benchmarks and label optional live model tests separately. Preserve immutable history and ownership semantics. Keep credentials, data dumps, and private site data out of issue reports, commits and screenshots.

[CrawlMind development setup](README.md#windows-development)
