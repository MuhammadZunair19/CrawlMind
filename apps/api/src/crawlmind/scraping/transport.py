"""HTTP transport that dials only addresses approved at connection time."""

import asyncio
import ssl
from collections.abc import Iterable

import httpcore
import httpx

from crawlmind.scraping.security import UrlSafetyPolicy


class CheckedNetworkBackend(httpcore.AnyIOBackend):
    def __init__(self, policy: UrlSafetyPolicy) -> None:
        self._policy = policy

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,  # noqa: ASYNC109 - HTTP Core backend protocol
        local_address: str | None = None,
        socket_options: Iterable[httpcore.SOCKET_OPTION] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        try:
            async with asyncio.timeout(timeout):
                addresses = await self._policy.resolve_connection(host, port)
                last_error: httpcore.ConnectError | None = None
                for address in sorted(addresses, key=lambda item: (":" in item, item)):
                    try:
                        return await super().connect_tcp(
                            address, port, timeout, local_address, socket_options
                        )
                    except httpcore.ConnectError as exc:
                        last_error = exc
                raise httpcore.ConnectError("connection to destination failed") from last_error
        except TimeoutError as exc:
            raise httpcore.ConnectTimeout("connection to destination timed out") from exc


class CheckedTransport(httpx.AsyncHTTPTransport):
    def __init__(self, policy: UrlSafetyPolicy) -> None:
        # HTTPX 0.28 provides the streaming and error adapters on this transport.
        # Its constructor has no option for an HTTP Core network backend.
        self._pool = httpcore.AsyncConnectionPool(
            ssl_context=ssl.create_default_context(),
            network_backend=CheckedNetworkBackend(policy),
            max_connections=20,
            max_keepalive_connections=5,
            keepalive_expiry=5,
        )


def checked_http_client(policy: UrlSafetyPolicy) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        follow_redirects=False, trust_env=False, transport=CheckedTransport(policy)
    )
