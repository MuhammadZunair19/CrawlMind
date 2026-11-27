"""Operator-only Ollama destination and model policy."""

import ipaddress
import re
from urllib.parse import urlsplit

APPROVED_HOSTS = frozenset({"ollama", "host.docker.internal"})


def internal_address(value: str) -> bool:
    ip = ipaddress.ip_address(value)
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped:
            return internal_address(str(ip.ipv4_mapped))
        return ip.is_loopback or ip in ipaddress.ip_network("fc00::/7")
    return ip.is_loopback or any(
        ip in ipaddress.ip_network(block)
        for block in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
    )


def validate_origin(value: str) -> str:
    parsed = urlsplit(value)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
        or parsed.port == 0
        or any(character in value for character in "\\%\r\n\t ")
    ):
        raise ValueError("Ollama endpoint must be an approved local HTTP origin")
    if parsed.hostname not in APPROVED_HOSTS:
        try:
            loopback = ipaddress.ip_address(parsed.hostname).is_loopback
        except ValueError:
            loopback = False
        if not loopback:
            raise ValueError("Ollama endpoint host is not approved")
    return value.rstrip("/")


def validate_model_name(value: str) -> str:
    if not re.fullmatch(r"[a-zA-Z0-9_-]+(?:/[a-zA-Z0-9_-]+)?(?::[a-zA-Z0-9_.-]+)?", value):
        raise ValueError("use a local Ollama model name and optional tag")
    if len(value) > 120 or "cloud" in value.lower() or "remote" in value.lower():
        raise ValueError("remote Ollama models are forbidden")
    return value
