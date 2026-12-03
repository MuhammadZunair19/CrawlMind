"""Outbound URL policy for SSRF and DNS-rebinding risk reduction."""

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from urllib.parse import SplitResult, urljoin, urlsplit, urlunsplit

from crawlmind.scraping.errors import UnsafeUrlError

Resolver = Callable[[str, int], Awaitable[Iterable[str]]]

_BLOCKED_HOSTS = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "metadata.google.internal",
        "metadata.azure.internal",
        "instance-data.ec2.internal",
    }
)


async def system_resolver(host: str, port: int) -> set[str]:
    """Resolve all addresses without blocking the event loop."""

    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise UnsafeUrlError("destination hostname could not be resolved") from exc
    return {str(info[4][0]).split("%", maxsplit=1)[0] for info in infos}


def normalize_url(url: str, *, base_url: str | None = None) -> str:
    """Return a fragment-free normalized HTTP(S) URL."""

    try:
        joined = urljoin(base_url, url) if base_url else url
        parsed = urlsplit(joined)
        port = parsed.port
    except ValueError as exc:
        raise UnsafeUrlError("destination URL authority is invalid") from exc
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host:
        raise UnsafeUrlError("URL must contain a hostname")
    try:
        host = host.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise UnsafeUrlError("URL hostname is not valid IDNA") from exc
    default_port = (scheme == "http" and port == 80) or (scheme == "https" and port == 443)
    display_host = f"[{host}]" if ":" in host else host
    netloc = display_host if port is None or default_port else f"{display_host}:{port}"
    path = parsed.path or "/"
    return urlunsplit(SplitResult(scheme, netloc, path, parsed.query, ""))


@dataclass(frozen=True, slots=True)
class ValidatedDestination:
    url: str
    host: str
    port: int
    addresses: frozenset[str]


class UrlSafetyPolicy:
    """Validate URL syntax, allowlists, and every resolved address.

    The test-only constructor is deliberately unavailable through application settings.
    """

    def __init__(
        self,
        *,
        allowed_hosts: frozenset[str] = frozenset(),
        resolver: Resolver = system_resolver,
        _allow_non_global_for_tests: bool = False,
    ) -> None:
        self._allowed_hosts = allowed_hosts
        self._resolver = resolver
        self._allow_non_global_for_tests = _allow_non_global_for_tests

    @classmethod
    def for_tests(cls, *, resolver: Resolver = system_resolver) -> "UrlSafetyPolicy":
        """Create a local-fixture policy; never use in application composition."""

        return cls(resolver=resolver, _allow_non_global_for_tests=True)

    async def validate(self, url: str, *, base_url: str | None = None) -> ValidatedDestination:
        try:
            raw_url = urljoin(base_url, url) if base_url is not None else url
            parsed_original = urlsplit(raw_url)
        except ValueError as exc:
            raise UnsafeUrlError("destination URL authority is invalid") from exc
        if parsed_original.scheme.lower() not in {"http", "https"}:
            raise UnsafeUrlError("only HTTP and HTTPS destinations are allowed")
        if parsed_original.username is not None or parsed_original.password is not None:
            raise UnsafeUrlError("credentials in destination URLs are forbidden")

        normalized = normalize_url(url, base_url=base_url)
        parsed = urlsplit(normalized)
        host = parsed.hostname or ""
        if not self._allow_non_global_for_tests and (
            host in _BLOCKED_HOSTS or host.endswith(".localhost")
        ):
            raise UnsafeUrlError("local and metadata hostnames are forbidden")
        if self._allowed_hosts and not any(
            host == allowed or host.endswith(f".{allowed}") for allowed in self._allowed_hosts
        ):
            raise UnsafeUrlError("destination hostname is not on the configured allowlist")

        if parsed.port == 0:
            raise UnsafeUrlError("destination port must be greater than zero")
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        addresses = await self.resolve_connection(host, port)
        return ValidatedDestination(normalized, host, port, addresses)

    async def resolve_connection(self, host: str, port: int) -> frozenset[str]:
        """Validate the complete address set used for a new socket."""

        try:
            literal = ipaddress.ip_address(host)
            addresses = {str(literal)}
        except ValueError:
            addresses = set(await self._resolver(host, port))
        if not addresses:
            raise UnsafeUrlError("destination hostname resolved to no addresses")
        for address in addresses:
            try:
                ip = ipaddress.ip_address(address)
            except ValueError as exc:
                raise UnsafeUrlError("resolver returned an invalid IP address") from exc
            if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
                ip = ip.ipv4_mapped
            if not self._allow_non_global_for_tests and (
                not ip.is_global or ip.is_multicast or ip.is_reserved
            ):
                raise UnsafeUrlError("destination resolved to a non-public address")
        return frozenset(addresses)
