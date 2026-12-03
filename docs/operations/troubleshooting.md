# Troubleshooting

## Storage and Windows

Run `python scripts/preflight.py --minimum-gib 15 --port 3000` before a build. Add `--docker-storage` with the current Docker data directory if it lives on a different drive. The utility checks the workspace and Docker storage drives, the running engine, the Compose plugin and requested ports. The default threshold is a planning floor. Larger image or model downloads require more headroom.

On Docker Desktop, open **Settings → Resources → Advanced** and use **Disk image location** when available for your engine. Pick a drive with enough free space and follow Docker Desktop's prompts while its workloads are idle. Confirm the new location and verify containers and volumes afterward. Use Docker's supported storage management interface and keep a separate database backup. [Docker Desktop settings](https://docs.docker.com/desktop/settings-and-maintenance/settings/)

Run Compose verification with an explicit project name and distinct loopback ports. Use the same files and project name to stop that run.

```powershell
docker compose -p crawlmind-verification -f docker-compose.yml -f tests/e2e/compose.yml down
```

The fixture PostgreSQL and Valkey services in the browser overlay use disposable temporary storage. Inspect `docker compose ls` and confirm the project before stopping it. Keep persistent production and personal development volumes available for recovery.

## Runtime

| Symptom | Inspect |
|---|---|
| API readiness fails | PostgreSQL readiness, migration exit code, credentials, and pool limits |
| Runs remain queued | Outbox backlog, Valkey queue depth, worker queue and recent database heartbeats |
| Runs repeat after interruption | Lease expiry, retries, execution attempt generation, and existing record observations |
| Browser can load a page but cannot extract | Robots rules, allowed destinations, selector wait, HTTP vs browser mode, or rendered response limits |
| UI login or mutation fails | Exact HTTPS origin, session expiry, cookie security, and CSRF header |
| Metrics scrape fails | Enabled profile, path, bearer file permissions, and the API's metrics network |
| AI unavailable | Optional model enabled flag, configured local Ollama origin, installed model name, and AI worker |
| Notification outcome is unknown | Provider history and the persisted delivery ID. An unconfirmed send can already have reached the receiver. |
