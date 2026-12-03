# Production readiness and security audit

Scope covers browser and HTTP scraping, authentication and ownership, PostgreSQL and Celery, local AI and recovery, workflow outputs, external delivery, and the Next.js and Compose deployment surfaces. The Phase 7 baseline had 170 backend passes and all five real browser scenarios passing.

| Severity | Finding and impact | Change and evidence |
|---|---|---|
| High | Outbound HTTP validation and socket creation had independent DNS resolution. Chromium redirects also use a different network path from ordinary request routing. | The HTTP backend dials approved numerical addresses and preserves TLS hostname verification. A short-lived loopback proxy revalidates Chromium connections, including HTTPS tunnel destinations. Chromium disables QUIC and non-proxied WebRTC UDP. Browser tests exercise real JavaScript rendering and redirects. |
| High | The production environment did not require authenticated Valkey or strong persistent service credentials. | Production startup now checks credentials and secure cookie settings. The production topology adds authenticated Valkey, SCRAM for fresh PostgreSQL volumes, private networks, bounded logs, and a Caddy HTTPS edge. |
| High | The baseline Python audit reported 28 advisory entries across six packages. The inactive Scrapy dependency brought its own advisories and the vulnerable Twisted dependency. | Removed unused Scrapy and upgraded FastAPI, Starlette, lxml, Pydantic Settings and pytest. A second audit of the resolved project dependency graph reported no known vulnerabilities. |
| High | Trivy found six fixable high Debian entries and 19 high entries for npm's bundled tar in the frontend runtime. The API's Ubuntu package inventory had ten fixable high entries. | The latest container builds apply distribution security updates. The frontend runtime excludes npm and npx. The frontend image scan and the API installed-package inventory scan each reported zero fixable high or critical entries after patching. |
| Medium | Worker summaries issued one active-attempt count per known worker. Queue cache entries could be reused across configured brokers in the same process. | A grouped outer join returns worker and attempt summaries in one query. Exact worker lookup uses its identifier. List results are limited to 500. Queue snapshots are keyed by broker and bounded. |
| Medium | Recurring cleanup did not cover notification message text, AI requests or stale heartbeats. Workflow JSON null could be revisited by repeat cleanup. | Explicit per-category retention and PostgreSQL row locks bound cleanup. A dry-run command reports eligible counts. |
| Medium | HTTP request and distributed task logs had inconsistent process formatting and limited correlation. | HTTP logs use route templates. Celery tasks include task correlation, elapsed time, outcome and internal UUIDs. Container log retention is bounded. |
| Low | The default scraper user agent included a placeholder repository URL. | Removed the placeholder. |

## Existing controls reviewed

- Argon2id protects passwords. Browser session tokens are opaque and stored as hashes. Mutations validate origin and CSRF and resource access uses owner-scoped PostgreSQL queries.
- Job configurations and workflow versions remain immutable. A valid identifier from another account grants no access. The final active admin invariant is serialized in PostgreSQL.
- SQLAlchemy and typed Pydantic contracts carry untrusted input into parameterized queries. The Next.js frontend renders scraped values as text. Export formula defenses remain in place.
- Scraping rejects untrusted schemes and private, reserved, multicast, loopback and metadata destinations. HTTP redirects are manual. Browser egress uses the checked proxy as well as request interception. WebSockets, downloads and service workers are blocked in scraping contexts.
- Notification providers require an approved host and pinned destination. SMTP verifies the configured hostname over TLS. External credentials use operator-managed Fernet keys. Generation fences and ambiguity handling preserve delivery accounting.
- Page content enters bounded model inputs as untrusted data. Strict schemas and DOM evidence constrain proposals. Recovery verification, ownership and publication remain fenced.

## Remaining limitations

The Chromium proxy controls configured browser HTTP(S) traffic. Docker network segmentation reduces exposure, while scraper and API containers still have public network routes. A compromised process could bypass application policy. Deploy host firewall restrictions on networks with sensitive internal services. Strong isolation against browser or container compromise requires a separately enforced egress boundary.

Capacity evidence covers small fixture samples. Add realistic history and workload distributions before tuning PostgreSQL indexes or pool settings. The pgvector lookup remains exact under the project filters. Evaluate an approximate index using real model vectors and representative data.

The full API image archive scan reached its timeout on Docker Desktop. The Ubuntu installed-package scan and the resolved Python dependency scan completed separately. The current-source Gitleaks scan reported no findings. The Git-history scan reported one known fixture bearer value in a test. The test now generates a random disposable token, and Git history was preserved. [Release readiness](../release/v1.0.0-readiness.md)

## Dependency licenses

CrawlMind retains its existing MIT license. PostgreSQL uses the PostgreSQL License and Valkey uses BSD 3-Clause. Caddy uses Apache 2.0. Grafana's core open-source project uses AGPLv3 and runs as a separate optional service. Review the applicable image and component notices when redistributing the stack. [PostgreSQL license](https://www.postgresql.org/about/licence/) [Valkey license](https://github.com/valkey-io/valkey/blob/unstable/COPYING) [Caddy license](https://github.com/caddyserver/caddy/blob/master/LICENSE) [Grafana licensing](https://grafana.com/licensing/)

The Python and npm audit tooling produces CycloneDX inventories for a more detailed dependency review. The standard runtime uses no paid API. Local model weights have their own terms and are installed by operators.
