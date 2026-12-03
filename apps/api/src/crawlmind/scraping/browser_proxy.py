"""Per-browser loopback proxy that validates the addresses used by Chromium."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from urllib.parse import urlsplit

import h11
import httpx

from crawlmind.scraping.errors import UnsafeUrlError
from crawlmind.scraping.security import UrlSafetyPolicy
from crawlmind.scraping.transport import checked_http_client

_HOP_HEADERS = {
    b"connection",
    b"proxy-connection",
    b"proxy-authenticate",
    b"proxy-authorization",
    b"keep-alive",
    b"te",
    b"trailer",
    b"transfer-encoding",
    b"upgrade",
}


def _forward_headers(headers: list[tuple[bytes, bytes]]) -> list[tuple[bytes, bytes]]:
    named = {
        item.strip().lower()
        for name, value in headers
        if name.lower() == b"connection"
        for item in value.split(b",")
    }
    return [(name, value) for name, value in headers if name.lower() not in _HOP_HEADERS | named]


class BrowserProxy:
    def __init__(self, policy: UrlSafetyPolicy, *, timeout: float, max_bytes: int) -> None:
        self._policy = policy
        self._timeout = timeout
        self._max_bytes = max_bytes
        self._server: asyncio.Server | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        self._client = checked_http_client(policy)

    async def start(self) -> str:
        self._server = await asyncio.start_server(
            self._accept, host="127.0.0.1", port=0, limit=32768, backlog=32
        )
        return f"http://127.0.0.1:{self._server.sockets[0].getsockname()[1]}"

    async def aclose(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
        tasks = tuple(self._tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await self._client.aclose()

    def _accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if len(self._tasks) >= 64:
            writer.close()
            return
        task = asyncio.create_task(self._handle(reader, writer))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        started = False
        protocol = h11.Connection(h11.SERVER)
        try:
            async with asyncio.timeout(self._timeout):
                protocol.receive_data(await reader.readuntil(b"\r\n\r\n"))
                event = protocol.next_event()
                if not isinstance(event, h11.Request):
                    return
                target = event.target.decode("ascii")
                if event.method == b"CONNECT":
                    if any(character in target for character in "/?#@%"):
                        raise UnsafeUrlError("invalid proxy authority")
                    destination = await self._policy.validate(f"https://{target}/")
                    upstream, outbound = await _open_target(destination.addresses, destination.port)
                    try:
                        started = True
                        writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                        await writer.drain()
                        await _relay(reader, writer, upstream, outbound)
                    finally:
                        outbound.close()
                elif event.method in (b"GET", b"HEAD") and isinstance(
                    protocol.next_event(), h11.EndOfMessage
                ):
                    if urlsplit(target).scheme != "http":
                        raise UnsafeUrlError("proxy requires an HTTP destination")
                    destination = await self._policy.validate(target)
                    headers = [
                        (name, value)
                        for name, value in _forward_headers(list(event.headers))
                        if name.lower() not in {b"host", b"content-length"}
                    ]
                    async with self._forward(
                        event.method.decode("ascii"),
                        destination.url,
                        headers=headers,
                    ) as response:
                        started = True
                        response_headers = _forward_headers(list(response.headers.raw))
                        response_headers.append((b"connection", b"close"))
                        writer.write(
                            protocol.send(
                                h11.Response(
                                    status_code=response.status_code, headers=response_headers
                                )
                            )
                            or b""
                        )
                        sent = 0
                        async for chunk in response.aiter_raw():
                            sent += len(chunk)
                            if sent > self._max_bytes:
                                return
                            writer.write(protocol.send(h11.Data(data=chunk)) or b"")
                            await writer.drain()
                        writer.write(protocol.send(h11.EndOfMessage()) or b"")
                        await writer.drain()
                else:
                    raise UnsafeUrlError("proxy method or request body is not allowed")
        except (
            ValueError,
            h11.ProtocolError,
            UnsafeUrlError,
            httpx.HTTPError,
            OSError,
            TimeoutError,
            EOFError,
            asyncio.LimitOverrunError,
        ):
            if not started:
                with suppress(OSError):
                    writer.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
        finally:
            writer.close()

    @asynccontextmanager
    async def _forward(
        self, method: str, url: str, *, headers: list[tuple[bytes, bytes]]
    ) -> AsyncIterator[httpx.Response]:
        # Requests initiated by Chromium carry the cookies its own policy approved.
        # An explicit Request prevents httpx from merging cookies from its client jar.
        request = httpx.Request(method, url, headers=headers)
        request.extensions["timeout"] = httpx.Timeout(self._timeout).as_dict()
        response = await self._client.send(request, stream=True)
        try:
            yield response
        finally:
            await response.aclose()


async def _open_target(
    addresses: frozenset[str], port: int
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    for address in sorted(addresses, key=lambda item: (":" in item, item)):
        try:
            return await asyncio.open_connection(address, port)
        except OSError:
            continue
    raise OSError("approved destination was unreachable")


async def _pump(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    while chunk := await reader.read(65536):
        writer.write(chunk)
        await writer.drain()


async def _relay(
    browser: asyncio.StreamReader,
    to_browser: asyncio.StreamWriter,
    upstream: asyncio.StreamReader,
    to_upstream: asyncio.StreamWriter,
) -> None:
    tasks = (
        asyncio.create_task(_pump(browser, to_upstream)),
        asyncio.create_task(_pump(upstream, to_browser)),
    )
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
