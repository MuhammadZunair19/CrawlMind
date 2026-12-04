# Engineering interview guide

1. **Why FastAPI?** It combines typed contracts with ASGI request handling and generates an OpenAPI schema used for the TypeScript client. Celery handles long-running or retryable work outside requests.
2. **Why PostgreSQL?** Transactions and constraints enforce ownership, idempotency, version references and observation integrity. JSONB suits typed variable payloads and pgvector supports optional advisory search.
3. **Why Celery and Valkey?** Celery already provides worker routing and acknowledgements. Valkey is a self-hosted Redis-compatible transport. Durable business state lives in PostgreSQL.
4. **Why the transactional outbox?** Admitting a run and recording its message intent in the same transaction avoids a database commit without an eventual publication record.
5. **What happens after publication but before acknowledgement?** The dispatcher may publish again. Lease claiming and the generation fence prevent repeated messages from duplicating a committed effect.
6. **Where does idempotency apply?** Submission keys identify a retried request, constrained occurrences identify scheduled work, and exact normalized record identities prevent duplicate observations from spurious reprocessing.
7. **What is an execution lease?** A time-limited database claim. Renewal indicates progress, and reconciliation makes abandoned work eligible again.
8. **What is a fencing token?** A generation checked at persistence boundaries. A worker with an expired generation cannot overwrite a newer execution.
9. **How are SSRF risks addressed?** Validate scheme, authority, allowlist and every resolved address. Dial approved addresses in the checked HTTP transport and Chromium proxy. Repeat the checks on redirects and new connections.
10. **How is crawl rate limited?** Shared token accounting in Valkey coordinates domain-level pacing in distributed execution. Job settings cap crawl scope, response size, concurrency and retries.
11. **Why immutable configurations?** An admitted run pins selectors and schema. Retrying or auditing that run continues to reference the same definition even if an operator edits the job.
12. **Why hybrid extraction?** Known selectors provide predictable results, and local inference can fill supported gaps where allowed. Fixture accuracy and latency differ according to strategy.
13. **What grounds a model result?** Proposed values must match typed fields and in-scope DOM evidence. Unsupported proposals are dropped.
14. **How does selector recovery avoid promoting the wrong field?** It compares historical structure, scope and field semantics, checks evidence across records and classifies missing values separately.
15. **When can recovery roll back?** After an independent verification failure and only while the promoted version is still current. Rollback appends another configuration version.
16. **How does the scheduler pick DAG nodes?** The workflow engine persists dependency and branch state and queues nodes whose prerequisites are satisfied, subject to a concurrency bound.
17. **What happens to an unselected branch?** Its nodes receive a persisted skipped status so a graphical run explains why the branch produced no output.
18. **How are tenant boundaries enforced?** A valid opaque session identifies an account. SQL queries scope object ownership, including nested data and exports. Admin access governs system functions separately.
19. **Why use both push-style logs and a metrics scrape?** Logs preserve internal identifiers for investigation. Prometheus exposes bounded labels and time-series aggregations, including persisted state shared by distributed workers.
20. **How are ambiguous sends handled?** A timed-out or interrupted send may already have reached the provider. Preserve the ambiguous state instead of automatically repeating the same side effect.
21. **What did the real MiniLM test verify?** CPU inference produced normalized 384-dimensional vectors that persisted in pgvector and matched the similarity API's cosine results. The labelled fixture suggested a different-storage phone, so similarity remains advisory.
22. **What do the benchmark numbers support?** Repeatability on the documented fixtures, hardware and concurrency. The held-out benchmark covers six cases, and the short load test reports observed latency without estimating production saturation.
