"""Check host storage and required local services before starting Compose."""

import argparse
import os
import re
import shutil
import socket
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PRODUCTION_VARIABLES = ("CRAWLMIND_PUBLIC_SITE", "CRAWLMIND_AUTH_ALLOWED_ORIGINS")


def docker_command() -> str:
    executable = shutil.which("docker")
    if executable is None and os.name == "nt" and "LOCALAPPDATA" in os.environ:
        candidate = (
            Path(os.environ["LOCALAPPDATA"]) / "Programs/DockerDesktop/resources/bin/docker.exe"
        )
        if candidate.is_file():
            os.environ["PATH"] += os.pathsep + str(candidate.parent)
            executable = str(candidate)
    if executable is None:
        raise RuntimeError("Docker CLI was not found")
    return executable


def read_environment(path: Path | None) -> dict[str, str]:
    values: dict[str, str] = {}
    if path is not None:
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            key, separator, value = line.strip().partition("=")
            if separator and not key.startswith("#"):
                values[key] = value.strip().strip("\"'")
    values.update(os.environ)
    return values


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--minimum-gib", type=float, default=15)
    parser.add_argument("--docker-storage", type=Path)
    parser.add_argument("--port", type=int, action="append", default=[])
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--production", action="store_true")
    args = parser.parse_args()
    if args.minimum_gib < 0 or any(port < 1 or port > 65535 for port in args.port):
        parser.error("provide a nonnegative disk threshold and valid TCP ports")
    passed = True
    roots = [ROOT, args.docker_storage or Path(os.environ.get("SYSTEMDRIVE", "/") + os.sep)]
    for root in dict.fromkeys(path.resolve() for path in roots):
        try:
            free = shutil.disk_usage(root).free / 1024**3
            print(f"{root}: {free:.2f} GiB available (minimum {args.minimum_gib:g} GiB)")
            passed &= free >= args.minimum_gib
        except OSError:
            print(f"{root}: storage is unavailable")
            passed = False
    try:
        docker = docker_command()
        for arguments in (["version", "--format", "{{.Server.Version}}"], ["compose", "version"]):
            command = [docker, *arguments]
            # The executable is found locally and the arguments above are fixed.
            result = subprocess.run(command, check=False, timeout=15)  # noqa: S603
            passed &= result.returncode == 0
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        print(f"Docker check failed ({type(exc).__name__})")
        passed = False
    for port in dict.fromkeys(args.port):
        with socket.socket() as check:
            # Bind wildcard to detect loopback and wildcard listeners on IPv4.
            try:
                check.bind(("", port))
                print(f"TCP {port}: available")
            except OSError:
                print(f"TCP {port}: unavailable")
                passed = False
    if args.production:
        try:
            values = read_environment(args.env_file)
        except OSError:
            print("Production environment file could not be read")
            return 1
        for key in PRODUCTION_VARIABLES:
            if not values.get(key):
                print(f"Required setting missing: {key}")
                passed = False
        for key in ("POSTGRES_PASSWORD", "VALKEY_PASSWORD"):
            if not re.fullmatch(r"[A-Za-z0-9]{32,}", values.get(key, "")):
                print(f"{key} must contain at least 32 URL-safe alphanumeric characters")
                passed = False
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
