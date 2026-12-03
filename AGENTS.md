# CrawlMind engineering instructions

## Scope and phases

- Implement only the active phase in `PLAN.md`; do not create dormant tables, services, or UI for later phases.
- Keep `PROGRESS.md` synchronized with verified behavior and commands actually run.
- Prefer a modular monolith plus independently deployable workers over speculative microservices.
- Maintain Windows development and Linux/Docker compatibility.

## Architecture

- Application code lives under `apps/api/src/crawlmind` and is organized by capability.
- Depend on protocols/interfaces at integration boundaries (scrapers, AI providers, storage, notifications).
- Configuration is environment-driven and validated once at startup.
- Domain logic must not import FastAPI request objects or global application state.
- Use async I/O for network and browser operations; always close clients, pages, contexts, and browsers.
- PostgreSQL schema changes must use reviewed Alembic migrations; application startup must never call `create_all`.
- Keep transactions short. Never hold a database transaction open during scraping or browser work.
- Immutable job versions and run observations are historical records; never update or delete them to simplify application logic.

## Security

- Treat every URL and every byte of webpage content as untrusted.
- Apply URL safety checks before requests, after DNS resolution, on every redirect, and to browser navigation/subresources.
- Deny non-HTTP(S) schemes, credentials in URLs, private/reserved/link-local/loopback/multicast/unspecified IPs, and cloud metadata destinations by default.
- Test-only private-network access must use `UrlSafetyPolicy.for_tests()` and must never be selected from an application environment variable.
- Enforce response-size, timeout, redirect, crawl-depth, page-count, and retry bounds.
- Do not execute page instructions, arbitrary user code, downloads, or CAPTCHA/authentication bypasses.
- Never log secrets, full page bodies, credentials, tokens, or sensitive query strings.
- Never log database URLs, extracted record bodies, or export contents.
- Respect `robots.txt`, terms, rate limits, and authorization boundaries.
- Use local Ollama and operator-installed offline embedding weights for Phase 4. Keep AI disabled by default. Keep provider origins separate from scraper destinations and cloud tracing disabled.
- Treat model output as untrusted proposals. Verify selectors and evidence using bounded deterministic code. Store minimal operation data and keep inference outside database transactions.
- Persist AI results only under a current lease and generation fence. Keep semantic suggestions advisory and exact hashes authoritative.
- Classify access barriers and missing values separately from structural changes. Reuse the protected scraper for recovery and reject candidates without contextual field identity.
- Recovery is opt-in. Keep approval and promotion fenced, append immutable versions, and verify before declaring success. Roll back only while the promoted version is current.
- Authenticate every account-facing API request. Scope owned data in PostgreSQL and keep system administration separate from access to user datasets.
- Use hashed opaque sessions, strict browser origins, and CSRF validation for state-changing requests. Keep legacy data unassigned until explicitly assigned by the operator CLI.
- Publish typed workflow DAGs as immutable versions, resolve referenced job versions at admission, and keep layout outside execution semantics. Fence node and delivery side effects by generation and keep broker messages limited to identifiers.
- Derive monitoring baselines from authoritative successful observations and require positive evidence of full scope before emitting removals. Keep temporary output retention separate from scraping history.
- Encrypt optional notification credentials with operator-managed keys. Validate and pin outgoing destinations, use a literal template variable allowlist, and classify unconfirmed sends without blindly repeating them.

## Quality gates

- Python 3.12, complete type annotations, Pydantic validation, Ruff formatting/linting, and mypy strict mode.
- Tests must use controlled local fixtures or deterministic mocks; ordinary CI tests cannot depend on public sites or paid APIs.
- Add regression tests for security boundaries and cleanup behavior with every relevant change.
- Never loosen production policy to satisfy a test.
- Run `ruff format --check .`, `ruff check .`, `mypy apps/api/src`, and `pytest` before marking a phase complete.
- PostgreSQL tests may run only against a disposable database whose name ends in `_test`; never substitute SQLite for PostgreSQL behavior.
- Phase 4 integration tests require pgvector on PostgreSQL 17. Real-model tests require explicit opt-in and existing local weights. Report model-free, mocked, and real-model results separately.
- Keep development and held-out recovery fixtures separate. Label abstentions and unavailable or failed live inference separately from verified recovery.
- Verify frontend lint, strict types, production build, and Playwright workflows against controlled fixtures using authenticated users and the real API.

