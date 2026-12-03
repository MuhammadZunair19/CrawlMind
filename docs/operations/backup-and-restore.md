# PostgreSQL backup and restoration

CrawlMind stores users, jobs, immutable versions, outputs with provenance, execution history, recovery and workflow records, and notification configuration in PostgreSQL. A custom-format logical backup includes these tables, along with their constraints and indexes. Valkey is the delivery transport. Pause admission during a restore and start with a clean broker for the restored environment. Reconcile in-flight leases and notification outcomes before reopening access.

Create a backup in a protected location. The utility creates a new file and verifies its table of contents using `pg_restore --list`. It sends the archive as binary data on both Windows and Linux.

```shell
python scripts/backup_restore.py backup --project crawlmind-production --database crawlmind --archive .secrets/crawlmind-backup.dump
```

For a production overlay add its two Compose files with repeated `-f` options and pass the same `--env-file`. The user option defaults to `crawlmind`. PostgreSQL peer/local container access must permit the configured role to run these commands.

Restore a copy into a disposable PostgreSQL instance. Keep the primary instance and current volumes untouched. The target database must be new, distinct from the source, and end in `_test`. Confirm the expected revision with `alembic heads` in the matching release.

```shell
python scripts/backup_restore.py restore-test --project crawlmind-drill --database crawlmind --archive .secrets/crawlmind-backup.dump --target crawlmind_restore_test --revision 20261203_07
```

The `smoke` operation also requires a disposable source ending in `_test`. It compares the restored revision and counts of source tables covering accounts, jobs, versions, extracted records, observations, attempts, workflows, change events, recovery and notifications. Stop submitting work to the source during a smoke comparison so both reads describe the same data. Verify representative record values and relationships separately before relying on a new backup policy.

Keep an encrypted copy of `CRAWLMIND_NOTIFICATION_KEYS` separately from the database backup. Preserve key order for rotation and retain older decryption keys until ciphertext is re-encrypted. Protect the database backup as sensitive because it contains account, session, and scraping history. Ollama and MiniLM files are operator-managed assets outside these dumps. Coordinate application migration and data restoration with the database owner. Use a new instance for a real cutover and retain the original database until verification is complete.
