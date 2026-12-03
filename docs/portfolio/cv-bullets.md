# CV bullets

- Built a self-hosted scraping and workflow platform with FastAPI, Next.js, PostgreSQL and Celery, covering versioned extraction, authenticated data exports and visual price monitoring.
- Designed a transactional outbox with execution leases and generation fencing. Verified worker-loss recovery, duplicate-delivery handling and persisted outputs with disposable PostgreSQL and Valkey integration tests.
- Implemented evidence-checked selector recovery. On six held-out cases, deterministic recovery increased exact record match from 37.5% to 87.5% and correctly recovered both labelled recoverable cases.
- Verified five real Chromium workflow scenarios covering export artifacts, conditional price monitoring, recovery, account isolation and infrastructure visibility.
