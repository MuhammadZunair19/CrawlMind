# Authentication and deployment

```mermaid
sequenceDiagram
    Browser->>Web: POST /api/v1/auth/login with browser Origin
    Web->>API: Same-origin relay with allowlisted headers
    API->>DB: Reserve rate limits, load account credentials
    API->>API: Verify Argon2id away from the database transaction
    API->>DB: Recheck the current hash and actor, revoke old token, store new hash
    API-->>Browser: Session cookie, CSRF cookie, and account metadata
    Browser->>API: Mutation via relay with cookie, exact Origin, and CSRF header
    API->>DB: Verify expiration, revocation, and active account
```

## Sessions and passwords

- Browser sessions use 256-bit opaque random tokens. PostgreSQL stores SHA-256 hashes. Session cookies are host-only, HttpOnly, SameSite Strict, and have a fixed lifetime of 12 hours by default.
- The browser sends a separate derived CSRF token in `X-CSRF-Token`. The backend recomputes it from the session cookie and compares it in constant time. All unsafe methods require an exact allowlisted Origin. Public login and registration also require the Origin. Credentialed cross-origin requests are unsupported.
- Login replaces any session supplied by that browser. Password changes revoke all sessions and issue a fresh one for the current browser. Account deactivation and role changes revoke the affected account’s sessions. Session listing, revocation, and sign-out are scoped to the caller.
- Argon2id uses 64 MiB, three passes, and parallelism two. A process bounds concurrent password work to two threads. Registration, login by peer and account, password changes, and authenticated request rates use atomic PostgreSQL counters. The TCP peer limit is shared by clients reaching the API through the same relay. Failed and unknown-account logins return the same error.
- Login, profile, and job payloads exclude role and ownership controls from their user-facing input contracts. Audit rows store identifiers, outcomes, action names, and bounded correlation IDs. Maintenance prunes expired counters, old sessions, and audit rows in batches.
- Account transitions write their audit rows in the same transaction. Existing job and recovery endpoints audit their response outcomes in a separate short transaction. A storage error on that follow-up write leaves a sanitized warning in application logs.

## Bootstrap and password recovery

Run these commands as a local operator with the configured application database connection. The CLI prompts for passwords without echo.

```powershell
docker compose exec api python -m crawlmind.auth.cli create-admin --email operator@example.com --name "Local operator"
docker compose exec api python -m crawlmind.auth.cli create-user --email account@example.com --name "Workspace member"
docker compose exec api python -m crawlmind.auth.cli reset-password --user "<ACCOUNT_UUID>"
```

The database connection grants local operator access. Keep it outside browser clients. Email password recovery and personal API keys are deferred. Public registration defaults to disabled. When enabled, it creates only standard accounts.

## Shared HTTPS deployment

The default Compose stack publishes the web service on loopback. Terminate HTTPS at an operator-managed reverse proxy and route requests to that web service. Set `CRAWLMIND_ENV=production`, `CRAWLMIND_AUTH_SECURE_COOKIES=true`, and `CRAWLMIND_AUTH_ALLOWED_ORIGINS` to the exact HTTPS origin. Keep the API, PostgreSQL, Valkey, and Ollama on internal networks. Apply an HTTPS-only redirect and HSTS at the external proxy.

Loopback HTTP is available in development with Secure cookies disabled. The frontend emits a per-request script nonce, frame denial, and no-store headers. Scraped data is rendered as escaped React text or JSON. External record links accept only HTTP(S) without embedded credentials. Treat access to an operator database account, arbitrary reverse-proxy configuration, and first-party code execution as privileged capabilities.
