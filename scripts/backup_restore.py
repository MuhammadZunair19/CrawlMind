"""Create a custom-format PostgreSQL backup and verify a disposable restore."""

import argparse
import re
import subprocess
from pathlib import Path

from preflight import docker_command

TABLES = (
    "users",
    "scraping_jobs",
    "scraping_job_versions",
    "scraping_runs",
    "extracted_records",
    "run_record_observations",
    "execution_attempts",
    "workflows",
    "workflow_versions",
    "workflow_runs",
    "workflow_node_runs",
    "recovery_attempts",
    "change_events",
    "notification_channels",
    "notification_deliveries",
)


def execute(
    prefix: list[str], args: list[str], **kwargs: int | object
) -> subprocess.CompletedProcess[bytes]:
    # All arguments are passed directly to the Docker CLI. No shell is used.
    return subprocess.run([*prefix, *args], check=True, timeout=1800, **kwargs)  # noqa: S603


def backup(prefix: list[str], database: str, user: str, destination: Path) -> None:
    with destination.open("xb") as stream:
        execute(
            prefix,
            ["pg_dump", "--no-password", "-U", user, "-Fc", "-d", database],
            stdout=stream,
        )
    with destination.open("rb") as stream:
        execute(prefix, ["pg_restore", "--list"], stdin=stream, stdout=subprocess.DEVNULL)
    print(f"Verified PostgreSQL archive table of contents ({destination.stat().st_size} bytes)")


def restore(prefix: list[str], database: str, user: str, source: Path) -> None:
    with source.open("rb") as stream:
        execute(prefix, ["pg_restore", "--list"], stdin=stream, stdout=subprocess.DEVNULL)
    # createdb fails if the target already exists. Never drop or reuse it.
    execute(prefix, ["createdb", "--no-password", "-U", user, database])
    with source.open("rb") as stream:
        execute(
            prefix,
            [
                "pg_restore",
                "--no-password",
                "-U",
                user,
                "--exit-on-error",
                "--single-transaction",
                "--no-owner",
                "--no-privileges",
                "-d",
                database,
            ],
            stdin=stream,
        )


def integrity(prefix: list[str], database: str, user: str, revision: str) -> bytes:
    queries = ["SELECT 'alembic_version', version_num FROM alembic_version"]
    # Table names come exclusively from the fixed tuple above.
    queries.extend(
        f"SELECT '{table}', count(*)::text FROM {table}"  # noqa: S608
        for table in TABLES
    )
    sql = " UNION ALL ".join(queries) + " ORDER BY 1"
    report = execute(
        prefix,
        [
            "psql",
            "--no-password",
            "-XAt",
            "-v",
            "ON_ERROR_STOP=1",
            "-U",
            user,
            "-d",
            database,
            "-c",
            sql,
        ],
        stdout=subprocess.PIPE,
    ).stdout
    revisions = [line for line in report.splitlines() if line.startswith(b"alembic_version|")]
    if revisions != [f"alembic_version|{revision}".encode()]:
        raise RuntimeError("database does not have the expected single Alembic revision")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("backup", "restore-test", "smoke"))
    parser.add_argument("--project", required=True)
    parser.add_argument("-f", "--compose-file", action="append", type=Path, default=[])
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--service", default="postgres")
    parser.add_argument("--database", required=True, help="Source database for backup or smoke")
    parser.add_argument("--user", default="crawlmind")
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--target", help="Fresh database ending with _test")
    parser.add_argument("--revision", help="Expected Alembic revision for either restore mode")
    args = parser.parse_args()
    for value in (args.service, args.database, args.user, args.target or "unused"):
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,62}", value):
            parser.error("provide valid service and database identifiers")
    if args.operation in {"smoke", "restore-test"} and (
        not args.target
        or not args.target.endswith("_test")
        or args.target == args.database
        or not args.revision
    ):
        parser.error("restore requires a distinct, new *_test target and an expected revision")
    if args.operation == "smoke" and not args.database.endswith("_test"):
        parser.error("smoke requires a disposable *_test source")
    prefix = [docker_command(), "compose", "-p", args.project]
    for path in args.compose_file:
        prefix.extend(("-f", str(path)))
    if args.env_file:
        prefix.extend(("--env-file", str(args.env_file)))
    prefix.extend(("exec", "-T", args.service))
    try:
        expected = None
        if args.operation == "smoke":
            expected = integrity(prefix, args.database, args.user, args.revision)
        if args.operation in {"backup", "smoke"}:
            backup(prefix, args.database, args.user, args.archive)
        if args.operation in {"restore-test", "smoke"}:
            restore(prefix, args.target, args.user, args.archive)
            report = integrity(prefix, args.target, args.user, args.revision)
            if expected is not None and expected != report:
                raise RuntimeError("source and restored table counts differ")
            print(report.decode().strip())
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"Backup or verification failed: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
