# Workflow security

## Authorization and persistence

Every workflow endpoint uses Phase 6 authenticated sessions and browser CSRF verification. Every definition, version lookup, run, artifact, change event, rule, channel and delivery is scoped to the authenticated owner. An administrator has the same ownership restrictions on these endpoints. Workers derive ownership from PostgreSQL and recheck referenced resources at admission and execution.

Workflow graphs accept a fixed registry of declarative operations. They cannot run user code, import executors, invoke a shell or write arbitrary filesystem paths. Node, depth, edge, active-run, result-size, record-count, deadline and retry limits are configured at startup. CSV cells pass through existing formula-injection protection. Artifacts use a server-generated filename and expire independently of authoritative scraping history.

## Credentials and outbound requests

The built-in in-app provider needs no credentials. Configure at least one Fernet key to store Discord, Telegram, SMTP or HTTPS webhook credentials. Keep these keys outside PostgreSQL and frontend environments. Generate a key locally without posting it to a shared terminal or chat.

```powershell
.venv/Scripts/python.exe -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Set `CRAWLMIND_NOTIFICATION_KEYS` to a comma-separated list with the active key first. To rotate keys, restart the API and workers with the new key prepended to the old key list. Re-encrypt channels using `POST /api/v1/notification-channels/{id}/rotate` or replace the stored provider configuration. Remove the retired key after every channel that uses it has been re-encrypted.

Generic webhooks use HTTPS POST on port 443 and require an exact operator-approved host. SMTP uses implicit TLS on port 465 with an approved host and one recipient. DNS answers are checked with the protected URL policy, and the selected IP is pinned while preserving the original hostname for TLS validation. Discord accepts only the expected Discord webhook path. Telegram uses the fixed bot API endpoint. Redirect responses are terminal and never followed. Do not add an internal service as an approved destination.

The template renderer substitutes an allowlisted set of literal scalar values from the current workflow, owned job and first current result. It never evaluates expressions. HTTP client request logging is suppressed because provider credentials and sensitive query strings can appear in request URLs. Discord automatic mentions and Telegram link previews are disabled.

## Delivery semantics

PostgreSQL persists a delivery before publishing its opaque identifier and generation. A delivery worker claims the current generation and records the result. Stale claims cannot change the outcome. Documented transient failures can retry with bounded backoff and the same delivery identifier. Turn off a channel or archive it to block unclaimed deliveries. In-flight deliveries can finish while a workflow is being cancelled.

A timeout after transmission or a lost worker response can leave the outcome unknown. CrawlMind records `outcome_unknown` and does not automatically retry ambiguous sends. Receivers can use the HTTP `Idempotency-Key` to deduplicate. Exactly-once delivery requires receiver support and cannot be guaranteed by CrawlMind alone. Automated tests use a controlled receiver with an explicit code-level test policy.
