# Production-style deployment

Use a supported Linux host with Docker Engine, Compose 2.24.4 or newer, an operator-controlled hostname, and a firewall. Allow inbound TCP 80 and 443 for Caddy's HTTP challenge and TLS. Restrict remote administration and Grafana to a private channel.

Create a host-owned file such as .secrets/production.env. Restrict the directory and the environment file to the operator. Generate independent PostgreSQL and Valkey passwords with `openssl rand -hex 32`. Supply these values in the environment file.

| Variable | Value |
|---|---|
| `CRAWLMIND_PUBLIC_SITE` | Your hostname, without a scheme or trailing slash |
| `CRAWLMIND_AUTH_ALLOWED_ORIGINS` | The exact public origin, for example `https://crawler.example.com` |
| `POSTGRES_PASSWORD` | Independent alphanumeric secret of at least 32 characters |
| `VALKEY_PASSWORD` | Independent alphanumeric secret of at least 32 characters |
| `CRAWLMIND_REGISTRATION_ENABLED` | Opt-in for public registration. It defaults to false |
| `CRAWLMIND_NOTIFICATION_KEYS` | Optional operator-managed Fernet keys for external channels |

```bash
python scripts/preflight.py --production --env-file .secrets/production.env --port 80 --port 443
docker compose -p crawlmind-production --env-file .secrets/production.env -f docker-compose.yml -f compose.production.yml config --quiet
docker compose -p crawlmind-production --env-file .secrets/production.env -f docker-compose.yml -f compose.production.yml up -d --build --wait
docker compose -p crawlmind-production --env-file .secrets/production.env -f docker-compose.yml -f compose.production.yml exec api python -m crawlmind.auth.cli create-admin --email operator@example.com --name Operator
```

Caddy terminates HTTPS and forwards to Next.js. Next.js proxies its versioned API routes over a private bridge. The API ignores arbitrary forwarded client IP headers and uses the workspace origin and session cookies to enforce browser access. Where all traffic appears to come from the frontend proxy, IP-based login limits may be shared across clients. Preserve this behavior until a trusted client IP chain is explicitly configured.

PostgreSQL and Valkey share the internal data network. Workers contact public scraping destinations over the scraper network. The API has its own egress network because the AI playground can fetch public web pages. Ollama, when explicitly enabled, sits on a separate internal model network. Valkey uses password authentication and refuses writes at its memory limit. Inspect outbox backlog under sustained overload. Container logs rotate at three files of up to 10 MB per service.

For an isolated HTTPS smoke test, use `CRAWLMIND_PUBLIC_SITE=localhost`, `CRAWLMIND_TLS_DIRECTIVE=tls internal`, a loopback-only bind, distinct host ports, and an origin containing the selected HTTPS port. Trust the isolated local CA only for that verification client. Caddy uses normal certificate automation when the local TLS override is absent.

Changing the PostgreSQL environment variable does not change credentials in an initialized volume. Rotate the existing PostgreSQL role and update the deployment together. Make a verified backup before changing versions or switching topology.

- [Backup and restore](backup-and-restore.md)
- [Observability](observability.md)
- [Troubleshooting and storage](troubleshooting.md)
- [Caddy release](https://github.com/caddyserver/caddy/releases/tag/v2.11.9)
