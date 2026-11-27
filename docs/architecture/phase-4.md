# Phase 4 local AI architecture

Deterministic jobs use the existing scraper and workers by default. AI requests and AI-enabled job versions use a dedicated Celery queue. PostgreSQL owns operation status, leases, cancellation, evidence and publication. Broker messages carry identifiers only. Model calls happen outside database transactions.

```mermaid
flowchart LR
  API --> DB[(PostgreSQL and pgvector)]
  DB --> Outbox --> Valkey --> AIWorker[AI worker]
  AIWorker --> Scraper[Existing protected scraper]
  AIWorker --> Graph[Bounded LangGraph]
  Graph --> Ollama[Local Ollama]
  Graph --> Validation[Deterministic evidence verification]
  Validation --> DB
  AIWorker --> Embeddings[Offline Sentence Transformers]
  Embeddings --> DB
```

## Execution decisions

- Store durable operation inputs and structured results on `ai_operations`. Schema and selector proposals use these same IDs. Discard operation inputs at termination. Keep provider usage separate from measured application elapsed time.
- Reuse the Phase 3 outbox. Standalone operations have their own leases and generation fence. Configured jobs keep existing execution attempts, immutable versions and fenced observation writes.
- Separate scraping, maintenance and AI consumers. PostgreSQL advisory slots bound inference across replicas. The guard holds a dedicated connection during compute with no open transaction. Operation recovery uses bounded attempts and deterministic event keys.
- Fetch through existing URL, robots, timeout, redirect and rate controls. Prepare a bounded, sanitized DOM snapshot with server-assigned element IDs. Put webpage evidence only in untrusted message data.
- Use fixed prompt contracts and a bounded graph with explicit deterministic, inference and verification branches. Treat the model as a candidate generator. Validate every accepted value against exact source evidence using existing conversion and normalization. Fallback must be requested and must retain required-field validity.
- Restrict model transport to an operator-approved local origin and a locally installed model. Use no external model tools or cloud routing. Load embedding weights from an operator-managed local snapshot.
- Store fingerprinted record vectors with their model revision and field set. Compare current vectors within a job using exact cosine search. Keep exact identity and content hashes authoritative.

## Phase boundary

Selector proposals are read-only and require an explicit job create or update request. Phase 5 can consume validated candidates through this boundary.

## Provider, prompts, and workflow

The provider accepts a prompt and JSON Schema, inspects the local model with `/api/tags` and `/api/show`, and performs non-streaming `/api/chat`. The adapter disables HTTP proxy inheritance and redirects. Aliases resolve to approved private addresses and connect to the verified IP. Model names and metadata indicating cloud routing are rejected. Operators set `OLLAMA_NO_CLOUD=1` on the daemon. `qwen3:4b` is a configurable default. Completion metadata is only an availability signal. Each response is checked against the requested Pydantic model.

The registry versions schema generation, selector generation, extraction, and extraction correction. Instructions, structured contracts, input bytes, and output limits are declared centrally. User data and website evidence use the user-message payload. The graph has no tools or checkpoint storage and disables LangSmith tracing. Schema proposals use a single typed provider call. Selector proposals additionally run bounded CSS and XPath candidates through the existing extractor against the fetched DOM snapshot.

```mermaid
stateDiagram-v2
  [*] --> Plan: Fetch and prepare DOM
  Plan --> Finish: deterministic or fields already present
  Plan --> Infer: eligible missing fields
  Infer --> Ground
  Ground --> Finish: validated or exhausted
  Ground --> Correct: required field missing and budget remains
  Correct --> Infer: one correction
  Finish --> [*]
```

DOM preprocessing drops comments, scripts, styles, forms, and inline hidden content. It retains selected attributes and element hierarchy. Evidence IDs are scoped to a snapshot and isolated across record containers. Byte and DOM limits apply before prompting. The node count, inference request count, operation deadline, and provider retry budget bound work. Provider timings and token counts are nullable. `model_calls` counts logical requests, while `usage.calls` counts attempted chat requests and `usage.completed_calls` counts completed responses.

Grounding matches exact visible text or an allowlisted attribute after whitespace and field normalization. Dates use supported ISO forms, money requires a single unambiguous amount, and relative links resolve against the validated final URL. Missing required fields fail validation. Confidence is an objective acceptance indicator, not a calibrated probability. A model can still associate verbatim evidence with the wrong field, and a page can display deceptive claims. Static snapshots cannot determine every CSS visibility rule. An extracted URL is an output value and never initiates a fetch.

## State and storage

An AI operation starts queued with its outbox event, receives a generation and lease on claim, and finishes in one fenced transaction. Maintenance republishes expired claims within the attempt limit. Cancellation is polled during work and checked under the row lock before committing. Terminal updates clear submission data. Schema and selector proposal payloads use the existing operation ID, avoiding a second lifecycle table. Job-associated extraction audit rows share the transaction that finalizes their run. AI-enabled versions route to `ai`, while ordinary runs and maintenance use their original queues.

The AI deadline covers queue-slot wait, fetch for standalone requests, and compute. During a job, phase-wide execution limits also apply. Provider retries share a per-operation budget. Run attempts still handle worker loss. Native embedding compute may continue until a cooperative return or Celery's hard limit. Admission checks cap queued/running AI work, and session-level PostgreSQL advisory locks bound inference across replicas using consistent configuration.

`20261125_03` installs pgvector, creates `ai_operations` and `record_embeddings`, and gives each outbox event one run or operation target. Embeddings store the record content hash, field-set hash, dimension, and immutable model identifier/revision tuple. The unique key prevents concurrent duplicate vector rows. Stale content hashes are ignored and cannot overwrite newer record content. Exact same-job cosine search uses no approximate index. Operators choose a threshold and review false positives. Bind parameters stay redacted in SQL errors.

The downgrade deletes Phase 4 operations, vectors, and operation outbox rows, while retaining existing run/history data and the shared extension. Keep the PostgreSQL volume and review the downgrade before running it.
