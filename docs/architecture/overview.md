# CrawlMind architecture

CrawlMind helps an operator turn changing web pages into repeatable datasets. Next.js hosts the operator workspace. FastAPI handles authenticated admission and queries. PostgreSQL tracks ownership, immutable job and workflow versions, and execution history. Celery workers handle execution outside the request path. The workspace and deterministic extraction work with local AI disabled.

## Deployment and system boundaries

```mermaid
flowchart LR
    Operator --> Caddy
    Caddy --> Web[Next.js]
    Web --> API[FastAPI]
    API --> DB[(PostgreSQL and pgvector)]
    Tick[Celery Beat] --> Broker[(Valkey)]
    Dispatcher[Outbox dispatcher] --> DB
    Dispatcher --> Broker
    Broker --> Workers[Scraping and maintenance workers]
    Workers --> DB
    Workers --> Guard[Checked outbound connections]
    Guard --> Sites[Approved destinations]
    Workers -. optional .-> AI[Local Ollama and MiniLM]
    Prometheus --> API
    Grafana --> Prometheus
```

The production overlay puts Caddy on the public edge and keeps PostgreSQL, Valkey, the API and Ollama on private Compose networks. The observability overlay adds a bearer-protected scrape endpoint and a loopback Grafana port. Browser destinations remain distinct from model and notification origins.

## Scraping, scheduling and transactional publication

```mermaid
sequenceDiagram
    participant A as API or scheduler
    participant P as PostgreSQL
    participant O as Outbox dispatcher
    participant V as Valkey
    participant W as Celery worker
    A->>P: Admit run, pin job version, write outbox in one transaction
    O->>P: Claim due outbox entries
    O->>V: Publish task identifiers
    O->>P: Acknowledge publication
    V->>W: Deliver task
    W->>P: Claim lease and generation
    W->>W: Fetch and extract outside the transaction
    W->>P: Verify fence, persist run and observations
```

Delivery can repeat after a crash between publication and acknowledgement. A new lease generation fences an old worker, and exact record identity and hashes control deduplication. A cancelled or abandoned run remains visible. The scheduler stores occurrence identity and applies its overlap and misfire rules.

## Authentication and ownership

```mermaid
flowchart LR
    Login[Email and Argon2id verification] --> Session[Opaque browser session]
    Session --> Hash[PostgreSQL session hash and expiry]
    Session --> Request[Authenticated API call]
    Request --> Mutation[Origin and CSRF checks on mutations]
    Mutation --> Scope[Owner-scoped resource queries]
    Scope --> Result[Rows or denied access]
    Operator[Admin role] --> System[Infrastructure and account operations]
```

Legacy jobs remain unassigned until the operator explicitly assigns them. Administration and dataset ownership are separate checks.

## Extraction and recovery

```mermaid
flowchart LR
    Page[Bounded HTTP or Chromium fetch] --> CSS[Deterministic selectors]
    Page -. bounded untrusted context .-> Model[Local model]
    Model --> Evidence[Schema and DOM evidence validation]
    CSS --> Records[Typed record observations]
    Evidence --> Records
    CSS --> Drift[Classify structural drift versus missing data]
    Drift --> Candidate[Generate and validate candidates]
    Model -. optional advice .-> Candidate
    Candidate --> Approval[Policy and operator approval]
    Approval --> Version[Append immutable job version]
    Version --> Verify[Independent fenced run]
    Verify -->|Pass| Keep[Mark recovered]
    Verify -->|Fail| Rollback[Rollback if promotion is still current]
```

Deterministic extraction provides the predictable path for known fields. A local model can propose values or selectors. The application verifies proposals against bounded DOM evidence and may abstain. Semantic similarity suggestions do not override exact identity.

## Workflow DAG, change detection and delivery

```mermaid
flowchart LR
    Publish[Validate and publish the graph] --> Resolve[Pin job versions at admission]
    Resolve --> Ready[Queue ready nodes]
    Ready --> Observe[Scrape and persist observations]
    Observe --> Compare[Compare against a successful baseline]
    Compare --> Condition{Branch condition}
    Condition -->|True| Notice[Persist delivery intent]
    Condition -->|False| Skip[Persist skipped branch]
    Observe --> Export[Temporary CSV or JSON artifact]
    Notice --> Delivery[Resolve approved channel and deliver]
    Delivery --> Receipt[Persist outcome and attempt]
```

Typed ports and bounded topology validation prevent arbitrary code execution. Nodes may run concurrently if dependencies permit. Data references and generation fences survive worker restarts. Change detection requires complete scope before emitting removals. External notification uncertainty is recorded explicitly because a remote provider might accept a message before the worker observes a response.

## Engineering tradeoffs

A modular application and independently deployed worker roles share one transactional store, simplifying invariants and migrations. PostgreSQL becomes a capacity and availability dependency. Scaling to larger workloads requires measured connection, storage and queue budgets.

Browser rendering accommodates dynamic layouts at higher memory and latency cost. Fast static extraction remains the ordinary path. The checked Chromium proxy controls the browser's configured connections. Host firewall policy is a separate layer for process-level isolation.

Short-lived workflow artifacts make exports reproducible for their retention window. Immutable definitions and persisted observations preserve provenance afterward.

See the phase design notes for [distributed execution](phase-3.md), [local AI](phase-4.md), [recovery](phase-5.md), [accounts](phase-6.md), [workflows](phase-7.md), and the [production audit](production-readiness-audit.md).
