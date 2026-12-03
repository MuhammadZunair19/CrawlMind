# Four-minute recording script

Start from the disposable browser fixture stack. Use sample accounts and data throughout. [Reproducible fixture guide](../development/portfolio-demos.md)

| Time | Show | Say |
|---|---|---|
| 0:00–0:35 | Workspace and catalog job | “CrawlMind is a self-hosted scraping workspace. PostgreSQL keeps the current definition and every immutable version.” |
| 0:35–1:15 | Queue, execution and CSV/JSON downloads | “The API records the work and returns. A worker extracts typed catalog records, and the export contains the data from that run.” |
| 1:15–2:00 | Structural failure, selector comparison and approved version | “This fixture renamed the price class. CrawlMind validates a proposed selector using record scope and evidence. Approval creates a version and a fresh run verifies it.” |
| 2:00–3:05 | Workflow baseline, price drop, execution graph and in-app alert | “The catalog price fell from 799 to 679. The graph ran the matching branch, skipped the other one and recorded the notification.” |
| 3:05–3:40 | Worker interruption and reconciled run | “The verification worker stopped before committing. The lease expired, a new attempt took over and the persisted observations remained consistent.” |
| 3:40–4:00 | Grafana and architecture | “The dashboards use real API and database metrics. Local AI is optional. The controlled fixtures show which outcomes were measured.” |
