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

## Short portfolio cut

The narrated cut opens with two problems. Manual checks miss price changes, and a changed page layout can make a scraper return an empty field. CrawlMind compares successful observations and gives operators a reviewable path to repair broken selectors. The demo then shows the 799 → 679 price change, the alert branch, export, and a selector repair. [Video](media/crawlmind-demo.mp4) · [Poster](media/crawlmind-demo-poster.jpg)

### Existing products and where CrawlMind fits

| Product | Documented capabilities | Where CrawlMind fits |
|---|---|---|
| changedetection.io | Self-hosted website monitoring, price history and alerts, including percentage price changes. [Project documentation](https://github.com/dgtlmoon/changedetection.io) | Teams that want typed catalog records, conditional workflows and reviewable selector recovery in one workspace. |
| Browse AI | No-code robots that monitor changes. Fallback selectors handle some layout changes, and retraining is available for larger changes. [Browse AI documentation](https://help.browse.ai/en/articles/12271136-does-browse-ai-support-websites-that-change-frequently) | Operators who want to host the workspace, inspect repair evidence, approve a new configuration version and see a separate verification run. |
| Apify | Programmable Actors with configurable schedules. [Actor development](https://docs.apify.com/actors/development) · [Schedules](https://docs.apify.com/actors/running/schedules) | Teams that want a ready-made workspace for scheduled catalog extraction, price comparisons, conditional alerts and selector review. |
