# Roles, resource ownership, and legacy data

Standard accounts can manage their own jobs, API operations, and data. Administrators have the same ownership rules for datasets. Administration additionally grants account management, the audit trail, global infrastructure metrics, and stale-run reconciliation. The final active administrator is protected by a serialized database check.

| API surface | Policy |
|---|---|
| Health and authentication options | Public minimal readiness, liveness, and registration settings |
| Login and registration | Explicit browser Origin, bounded admission and password work |
| Profile and sessions | Current active account |
| Jobs, versions, policy, enqueue, restore | Job owner |
| Runs, attempt history, observations, replay | Inherit from the parent job. Standard users receive no worker or task identifier in execution attempts. |
| Records, exports, embeddings, similarity | Inherit from the parent job. Observations also verify the linked run. Similarity stays within the same job. |
| Schedules and occurrences | Inherit from the parent job, including job selection on creation |
| AI operations and proposals | Standalone operations have direct owners. Job-linked operations inherit from their job. Provider status is available to authenticated users. Queue metrics are admin-only. |
| Recovery attempts, candidate lists, events, approval and metrics | Inherit from the parent job. The current generation and version are revalidated at promotion. |
| Dead letters and resolution | Inherit from the original run and job. Replays preserve ownership. |
| Worker and queue monitoring, account and audit administration | Administrator only |
| Dashboard collections, totals, and trends | Actor-scoped queries for both roles |

API paths with inaccessible resource UUIDs return 404. Account collections apply ownership predicates in PostgreSQL before pagination and export. Resource ownership is immutable once assigned. Operators with direct database access have their database role’s privileges.

## Migration and assignment

Alembic `20261202_05` extends `20261128_04`. It adds `users`, `user_sessions`, `security_audit_logs` and `auth_request_buckets`. Nullable owner foreign keys and indexes are added to jobs and AI operations. Earlier rows retain their IDs and history. Existing job versions, run observations, recovery state, schedules, and dead letters remain linked through their original parents.

```powershell
docker compose exec api python -m crawlmind.auth.cli list-legacy
docker compose exec api python -m crawlmind.auth.cli assign --user "<ACCOUNT_UUID>" --resource job --id "<JOB_UUID>"
docker compose exec api python -m crawlmind.auth.cli assign --user "<ACCOUNT_UUID>" --resource operation --id "<STANDALONE_OPERATION_UUID>"
```

Legacy rows are hidden from every account until explicitly assigned. Assigning a job makes its existing resources visible to the selected owner. Standalone AI operations must be assigned individually. Accounts are never given an implicit claim on legacy data. A downgrade removes assignments, accounts, sessions, and security audit metadata. Extracted records and execution history survive, and Phase 5 returns to its trusted-local access model. Back up the database before a rollback and keep older application versions private.

## Internal execution

Workers use database ownership and leases, with task IDs and generations carried through the outbox. Cookie tokens are absent from broker messages. Deactivation blocks session use and new work admission. Pending runs and standalone AI operations are cancelled when a worker tries to claim them. Existing active leases may finish, and scheduled occurrences blocked by account limits are recorded as skipped. Already-unassigned legacy jobs remain eligible for trusted internal execution where existing rules allow it. The owner’s active-run quota covers submissions, schedules, replay, and recovery verification. Per-account job and schedule quotas are serialized with account row locks. Global rate limits and distributed destination reservations still apply.
