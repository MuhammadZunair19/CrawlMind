# Phase 5 selector recovery

Recovery is opt-in per job. A successful deterministic extraction can record bounded structural profiles under the immutable execution version. A failed extraction is eligible only when an ordinary successful page response and historical evidence support structural change. Transport errors, access interstitials, invalid configuration and genuine missing values are tracked separately.

```mermaid
flowchart LR
    Scraper[Protected scraper] --> Inspection[Bounded DOM inspection]
    Inspection --> Profiles[(Versioned structural profiles)]
    Inspection --> Attempts[(Recovery attempts and outbox)]
    Attempts --> Worker[Recovery task]
    Worker --> Candidates[Deterministic candidate validation]
    Candidates -. optional .-> Ollama[Local Ollama over the AI queue]
    Candidates --> Approval[Manual approval or strict policy]
    Approval --> Version[Append immutable version]
    Version --> Verify[Independent verification run]
    Verify --> Outcome[Recovered or guarded rollback]
```

PostgreSQL owns lifecycle state and generation leases. The outbox carries operation IDs and generations. Network and model work occurs outside database transactions. Proposal promotion revalidates the approved plan, locks the job and recovery attempt, and rechecks the source version and lease before appending a version. The verification run is linked in the same transaction. Its outcome closes recovery or appends a rollback only while the promoted version is still current.

Historical profiles describe extraction context and field cardinality. Record values are not used as historical ground truth. A field candidate must return typed values inside the selected record scope and agree with semantic labels or stable historical attributes. Look-alike roles such as shipping and original prices are rejected. Ambiguous valid plans require manual review. Multiple records require stable identity fields.

## Lifecycle

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> analyzing
    analyzing --> ai_queued: optional local assistance
    ai_queued --> analyzing
    analyzing --> awaiting_approval: grounded plan
    awaiting_approval --> approval_queued: select a candidate ID
    approval_queued --> analyzing: fresh verification of plan
    analyzing --> verifying: append and enqueue atomically
    verifying --> recovered: independently confirmed
    verifying --> rolled_back: copied previous version
    verifying --> failed: unsuccessful or superseded
    analyzing --> failed: invalid or exhausted
    awaiting_approval --> rejected
    awaiting_approval --> cancelled
    failed --> queued: bounded retry
```

`recovery_attempts` links the original run, source configuration, selected candidate, promoted version, verification run, and rollback version. A partial unique index permits one active attempt per job. The original run unique constraint makes repeat submission idempotent. `recovery_candidates` stores full selector plans and evidence summaries. `recovery_events` stores lifecycle events. `selector_profiles` stores the latest structural evidence per version and hashed page key. The same run lease and transaction protect profile storage and automatic submission. Triggered verification runs exclude further recovery.

Celery dispatches deterministic work on the scraping queue and an optional model pass on the AI queue. Each outbox event carries one target and a monotonically increasing generation. Workers claim and renew a PostgreSQL lease, and maintenance republishes expired leases within the retry budget. Task delivery may be repeated. Promotion rechecks the live source version, recovery policy, active-run constraint, and lease under lock. Manual approval initiates a new fetch before promotion. Schedules and standalone submissions wait until verification finishes. A concurrent user version supersedes the in-flight recovery for promotion or rollback purposes.

## Failure classification and profiles

- Failed selectors are inspected on successful, permitted, bounded HTML. A historically anchored alternative must return typed values, or there must be proof of a replacement record scope. A disappeared container alone is insufficient.
- Missing product data, empty inventory, malformed selectors, transport errors, redirects rejected by policy, robots denial, HTTP errors, and visible authentication/CAPTCHA interstitials are ineligible. Optional absent fields alone are allowed. Normal price and title updates do not trigger recovery.
- Profiles record stable attributes, tag paths, semantic tokens, completeness, match counts, and separate structural/content hashes. They omit full documents and field values. Maintenance retires expired profiles after 30 days by default. The worker reads up to eight recent page profiles.
- The DOM cap is 200 KB and 1,600 elements per document, with up to 24 record scopes. Recovery fetches up to four pages by default, within the original job bounds. It ignores scripts and hidden nodes as selector evidence. Use browser mode for a site whose usable content requires rendering.

## Scoring and policy

Selectors must first pass the bounded CSS, element XPath, or metadata grammar. The engine verifies type, per-record cardinality, required fields, independent record identity, and contextual meaning. A candidate reading a different record or a shared field node fails. Equivalent selectors with the same match identities are deduplicated. The score is a weighted review signal rather than a calibrated probability.

| Component | Weight |
|---|---:|
| Required-field completeness | 20% |
| Verified type and cardinality | 15% |
| Semantic field alignment | 30% |
| Historical structural agreement | 10% |
| Stable attribute evidence | 10% |
| Independent page agreement | 15% |

`disabled` is the existing-job default. An opt-in policy defaults to `suggest_only`, with a 0.85 minimum score. `auto_recover` requires at least 0.95, agreement across at least two previously profiled pages, the configured minimum number of records, and a single non-identity field change. It excludes container changes and AI-originated plans. Distinct plans with less than 0.10 separation require review. No usable historical profile means structural eligibility cannot be proven. Explicit approval still requires a second live validation pass and a separate verification run.

The local model receives a bounded, untrusted evidence excerpt and structured field context. It may suggest selectors only. The same validators and ranking rules apply, with preference for equivalent deterministic candidates. Model availability or output quality cannot weaken a gate. `allow_ai` requires an online AI worker, local Ollama and the existing inference slot. A model error retains current deterministic results where available.

The metrics endpoint counts persisted validated plans, model calls at the attempt level, promotions, and verified recoveries by the selected plan's origin. Terminal success rate uses recovered, failed, rejected, cancelled, and rolled-back attempts as its denominator. A model call and a promoted configuration are intermediate events. `recovered` requires a passing verification run. Failure counts include runs that have a recovery diagnostic, and latency fields report seconds from submission for terminal attempts and milliseconds for model stages.

## Persistence and rollback

Alembic revision `20261128_04` extends `20261125_03`, including the four recovery tables, policy/provenance/diagnostic columns, and one additional outbox target. The profile and proposed version carry no raw HTML. Promotion edits only validated selectors and the optional record boundary. Destinations, budgets, and schedules stay under existing configuration and policy checks. The protected transport applies the intersection of current global and job host allowlists.

After promotion, the independent run checks source context and scope again. Failed or cancelled verification can append a rollback copy of the previously profiled source configuration. That copy preserves intent and history, and may still fail against the changed site. Restore copies any selected historical version after checking current URL policy and the expected current version. An Alembic downgrade drops recovery-only audit data while retaining job versions, runs, and observations. Before deploying Phase 4 code, restore a version without Phase 5 `record_container` settings for any job that uses them.

This release deliberately keeps recovery on deterministic job versions. Page-specific rendered semantics, unusual field labels and large DOMs can require operator adjustment. Literal structural evidence can still be misleading, and the sample benchmark is not a safety guarantee for arbitrary sites. Use the [demonstration](../development/self-healing-demo.md) and [benchmark](../benchmarks/phase-5.md) to review measured behavior.
