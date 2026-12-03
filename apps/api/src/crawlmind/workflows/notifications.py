"""Optional encrypted-channel notifications over bounded, pinned transports."""

import asyncio
import json
import smtplib
import socket
import ssl
from dataclasses import dataclass
from datetime import timedelta
from email.message import EmailMessage
from typing import Literal, Protocol
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from pydantic import BaseModel, EmailStr, Field, JsonValue, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from crawlmind.auth.ownership import owner_enabled
from crawlmind.auth.security import reserve
from crawlmind.config import Settings
from crawlmind.database.models import TaskOutbox, utc_now
from crawlmind.database.workflows import (
    NotificationChannel,
    NotificationDelivery,
    WorkflowNodeRun,
    WorkflowRun,
)
from crawlmind.jobs.errors import JobConfigurationError, ResourceNotFoundError
from crawlmind.scraping.errors import UnsafeUrlError
from crawlmind.scraping.security import UrlSafetyPolicy

from .processing import WorkflowFailure
from .schemas import ChannelInput, Contract


class WebhookConfig(Contract):
    url: str = Field(min_length=8, max_length=1200)
    bearer: str | None = Field(default=None, pattern=r"^[A-Za-z0-9._~+/=-]{1,500}$")


class DiscordConfig(Contract):
    webhook_url: str = Field(
        pattern=r"^https://discord\.com/api/webhooks/[0-9]{10,30}/[A-Za-z0-9_-]{20,150}$"
    )


class TelegramConfig(Contract):
    token: str = Field(pattern=r"^[0-9]{5,20}:[A-Za-z0-9_-]{20,150}$")
    chat_id: str = Field(pattern=r"^-?[0-9]{1,25}$")


class SmtpConfig(Contract):
    host: str = Field(pattern=r"^[A-Za-z0-9.-]{1,253}$")
    port: Literal[465] = 465
    sender: EmailStr
    recipient: EmailStr
    username: str | None = Field(default=None, max_length=255, pattern=r"^[^\r\n]+$")
    password: str | None = Field(default=None, max_length=500, pattern=r"^[^\r\n]+$")


CONFIGURATIONS: dict[str, type[BaseModel]] = {
    "webhook": WebhookConfig,
    "discord": DiscordConfig,
    "telegram": TelegramConfig,
    "smtp": SmtpConfig,
}
DELIVERY_DONE = frozenset({"delivered", "failed", "cancelled", "outcome_unknown"})


@dataclass(frozen=True, slots=True)
class DeliveryResult:
    status: Literal["delivered", "retrying", "failed", "outcome_unknown"]
    code: str | None = None


class NotificationProvider(Protocol):
    def validate(self, config: BaseModel) -> None: ...

    async def send(self, config: BaseModel, message: str, delivery: UUID) -> DeliveryResult: ...


def cipher(settings: Settings) -> MultiFernet:
    raw = [
        key.strip()
        for key in settings.notification_keys.get_secret_value().split(",")
        if key.strip()
    ]
    if not raw:
        raise JobConfigurationError(
            "configure notification encryption before enabling external channels"
        )
    try:
        return MultiFernet([Fernet(value) for value in raw])
    except ValueError as exc:
        raise JobConfigurationError("notification encryption configuration is invalid") from exc


class PinnedSmtp(smtplib.SMTP_SSL):
    def __init__(self, server_name: str, address: str) -> None:
        self.server_name = server_name
        super().__init__(address, 465, timeout=6, context=ssl.create_default_context())

    def _get_socket(self, host: str, port: int, timeout: float) -> ssl.SSLSocket:
        raw = socket.create_connection((host, port), timeout)
        try:
            return self.context.wrap_socket(raw, server_hostname=self.server_name)
        except BaseException:
            raw.close()
            raise


class ProtectedDelivery:
    def __init__(
        self,
        settings: Settings,
        *,
        policy: UrlSafetyPolicy | None = None,
        fixture_http: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.allowed = frozenset(
            host.strip().lower()
            for host in settings.notification_allowed_hosts.split(",")
            if host.strip()
        )
        self.policy = policy or UrlSafetyPolicy()
        self.fixture_http = fixture_http
        self.transport = transport

    @classmethod
    def for_tests(
        cls, settings: Settings, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> "ProtectedDelivery":
        return cls(
            settings, policy=UrlSafetyPolicy.for_tests(), fixture_http=True, transport=transport
        )

    def validate(self, config: BaseModel) -> None:
        if isinstance(config, WebhookConfig):
            try:
                address = urlsplit(config.url)
                schemes = {"https", "http"} if self.fixture_http else {"https"}
                if (
                    address.scheme not in schemes
                    or address.hostname not in self.allowed
                    or address.username is not None
                    or address.fragment
                    or (not self.fixture_http and address.port not in {None, 443})
                ):
                    raise ValueError
            except ValueError as exc:
                raise JobConfigurationError("webhook destination is not approved") from exc
        if isinstance(config, SmtpConfig) and (
            config.host.lower() not in self.allowed
            or bool(config.username) != bool(config.password)
        ):
            raise JobConfigurationError("SMTP host or credential pairing is not approved")

    async def send(self, config: BaseModel, message: str, delivery: UUID) -> DeliveryResult:
        try:
            self.validate(config)
            if isinstance(config, SmtpConfig):
                async with asyncio.timeout(25):
                    destination = await self.policy.validate(f"https://{config.host}:465/")
                    await asyncio.to_thread(
                        self._smtp, config, sorted(destination.addresses)[0], message, delivery
                    )
                return DeliveryResult("delivered")
            headers = {"Idempotency-Key": str(delivery)}
            payload: dict[str, JsonValue] = {"message": message}
            if isinstance(config, WebhookConfig):
                url = config.url
                if config.bearer:
                    headers["Authorization"] = f"Bearer {config.bearer}"
            elif isinstance(config, DiscordConfig):
                url = config.webhook_url
                payload = {"content": message, "allowed_mentions": {"parse": []}}
            elif isinstance(config, TelegramConfig):
                url = f"https://api.telegram.org/bot{config.token}/sendMessage"
                payload = {
                    "chat_id": config.chat_id,
                    "text": message,
                    "link_preview_options": {"is_disabled": True},
                }
            else:
                return DeliveryResult("failed", "unsupported_provider")
            async with asyncio.timeout(10):
                target = await self.policy.validate(url)
                parsed = urlsplit(target.url)
                address = sorted(target.addresses)[0]
                ip = f"[{address}]" if ":" in address else address
                pinned = parsed._replace(netloc=f"{ip}:{target.port}").geturl()
                headers["Host"] = parsed.netloc
                async with (
                    httpx.AsyncClient(
                        timeout=httpx.Timeout(6, connect=4),
                        trust_env=False,
                        follow_redirects=False,
                        transport=self.transport,
                    ) as client,
                    client.stream(
                        "POST",
                        pinned,
                        headers=headers,
                        json=payload,
                        extensions={"sni_hostname": target.host},
                    ) as response,
                ):
                    status = response.status_code
                    if status in {408, 429, 502, 503, 504}:
                        return DeliveryResult("retrying", "provider_temporary_rejection")
                    if not response.is_success:
                        return DeliveryResult("failed", "provider_rejected")
                    if isinstance(config, TelegramConfig):
                        body = bytearray()
                        async for chunk in response.aiter_bytes(chunk_size=4096):
                            body.extend(chunk)
                            if len(body) > 16384:
                                return DeliveryResult("outcome_unknown", "provider_response_limit")
                        received = json.loads(body)
                        if not isinstance(received, dict) or received.get("ok") is not True:
                            return DeliveryResult("failed", "provider_rejected")
                    return DeliveryResult("delivered")
        except (UnsafeUrlError, JobConfigurationError, ssl.SSLCertVerificationError):
            return DeliveryResult("failed", "destination_blocked")
        except (httpx.ConnectError, httpx.ConnectTimeout, smtplib.SMTPConnectError):
            return DeliveryResult("retrying", "provider_connection_failed")
        except smtplib.SMTPResponseException as exc:
            return DeliveryResult(
                "retrying" if 400 <= exc.smtp_code < 500 else "failed", "provider_rejected"
            )
        except (OSError, TimeoutError, httpx.TransportError, smtplib.SMTPException, ValueError):
            return DeliveryResult("outcome_unknown", "provider_outcome_unknown")

    @staticmethod
    def _smtp(config: SmtpConfig, address: str, message: str, delivery: UUID) -> None:
        email = EmailMessage()
        email["From"], email["To"] = config.sender, config.recipient
        email["Subject"] = "CrawlMind workflow notification"
        email["Message-ID"] = f"<{delivery}@{config.host}>"
        email.set_content(message)
        with PinnedSmtp(config.host, address) as client:
            if config.username and config.password:
                client.login(config.username, config.password)
            client.send_message(email, from_addr=config.sender, to_addrs=[config.recipient])


async def get_channel(
    session: AsyncSession,
    owner: UUID,
    channel_id: UUID,
    *,
    lock: bool = False,
) -> NotificationChannel:
    query = select(NotificationChannel).where(
        NotificationChannel.id == channel_id,
        NotificationChannel.owner_id == owner,
        NotificationChannel.archived_at.is_(None),
    )
    channel = await session.scalar(query.with_for_update() if lock else query)
    if channel is None:
        raise ResourceNotFoundError("notification channel was not found")
    return channel


def update_channel(settings: Settings, channel: NotificationChannel, payload: ChannelInput) -> None:
    if channel.channel_type and channel.channel_type != payload.channel_type:
        raise JobConfigurationError("channel provider cannot be replaced")
    configuration = payload.configuration
    if payload.channel_type == "in_app":
        if configuration:
            raise JobConfigurationError("in-app notifications use no configuration")
    elif configuration is not None:
        try:
            typed = CONFIGURATIONS[payload.channel_type].model_validate(configuration)
        except ValidationError as exc:
            raise JobConfigurationError("invalid notification provider configuration") from exc
        ProtectedDelivery(settings).validate(typed)
        channel.encrypted_configuration = (
            cipher(settings).encrypt(json.dumps(configuration, ensure_ascii=True).encode()).decode()
        )
    elif not channel.encrypted_configuration:
        raise JobConfigurationError("external channels require encrypted configuration")
    channel.name, channel.enabled, channel.channel_type = (
        payload.name,
        payload.enabled,
        payload.channel_type,
    )


def enqueue_delivery(session: AsyncSession, delivery: NotificationDelivery) -> None:
    delivery.generation += 1
    session.add(
        TaskOutbox(
            notification_delivery_id=delivery.id,
            event_key=f"delivery:{delivery.id}:{delivery.generation}",
            event_type="deliver_notification",
            status="pending",
            available_at=delivery.available_at,
            payload={"delivery_id": str(delivery.id), "generation": delivery.generation},
        )
    )


async def make_delivery(
    session: AsyncSession,
    settings: Settings,
    owner: UUID,
    channel_id: UUID | None,
    message: str,
    *,
    node_id: UUID | None = None,
    job_id: UUID | None = None,
) -> NotificationDelivery:
    channel = await get_channel(session, owner, channel_id) if channel_id else None
    if channel and not channel.enabled:
        raise WorkflowFailure("notification_channel_disabled")
    if not await reserve(
        session, "workflow:delivery", str(owner), settings.notification_max_per_minute, 60
    ):
        raise WorkflowFailure("notification_rate_limit", retryable=True)
    provider = channel.channel_type if channel else "in_app"
    in_app = provider == "in_app"
    stored = NotificationDelivery(
        owner_id=owner,
        channel_id=channel_id,
        node_run_id=node_id,
        job_id=job_id,
        provider=provider,
        message=message[:1800],
        status="delivered" if in_app else "pending",
        delivered_at=utc_now() if in_app else None,
        attempt_count=1 if in_app else 0,
    )
    session.add(stored)
    await session.flush()
    if not in_app:
        enqueue_delivery(session, stored)
    return stored


class DeliveryService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        settings: Settings,
        provider: NotificationProvider | None = None,
    ) -> None:
        self.sessions, self.settings = sessions, settings
        self.provider = provider or ProtectedDelivery(settings)

    async def execute(self, delivery_id: UUID, generation: int) -> None:
        async with self.sessions() as session, session.begin():
            item = await session.get(NotificationDelivery, delivery_id, with_for_update=True)
            if (
                item is None
                or item.generation != generation
                or item.status not in {"pending", "retrying"}
                or item.available_at > utc_now()
            ):
                return
            channel = (
                await session.get(NotificationChannel, item.channel_id) if item.channel_id else None
            )
            node = (
                await session.get(WorkflowNodeRun, item.node_run_id) if item.node_run_id else None
            )
            run = await session.get(WorkflowRun, node.workflow_run_id) if node else None
            if run is not None and run.cancellation_requested_at is not None:
                item.status = "cancelled"
                return
            if (
                channel is None
                or channel.owner_id != item.owner_id
                or not channel.enabled
                or channel.archived_at
                or channel.channel_type != item.provider
                or not await owner_enabled(session, item.owner_id)
            ):
                item.status, item.error_code = "failed", "channel_unavailable"
                return
            if not await reserve(
                session,
                "workflow:send",
                str(item.owner_id),
                self.settings.notification_max_per_minute,
                60,
            ):
                item.status, item.error_code = "failed", "notification_rate_limit"
                return
            try:
                data = json.loads(
                    cipher(self.settings).decrypt((channel.encrypted_configuration or "").encode())
                )
                config = CONFIGURATIONS[channel.channel_type].model_validate(data)
            except (InvalidToken, ValidationError, ValueError, JobConfigurationError):
                item.status, item.error_code = "failed", "encrypted_configuration_unavailable"
                return
            item.status = "sending"
            item.attempt_count += 1
            item.lease_expires_at = utc_now() + timedelta(seconds=45)
            message = item.message
        try:
            async with asyncio.timeout(30):
                outcome = await self.provider.send(config, message, delivery_id)
        except Exception:
            outcome = DeliveryResult("outcome_unknown", "provider_outcome_unknown")
        async with self.sessions() as session, session.begin():
            item = await session.get(NotificationDelivery, delivery_id, with_for_update=True)
            if (
                item is None
                or item.generation != generation
                or item.status != "sending"
                or item.lease_expires_at is None
                or item.lease_expires_at <= utc_now()
            ):
                return
            item.status, item.error_code = outcome.status, outcome.code
            item.lease_expires_at = None
            if outcome.status == "delivered":
                item.delivered_at = utc_now()
            if outcome.status == "retrying":
                if item.attempt_count >= self.settings.workflow_max_attempts:
                    item.status = "failed"
                else:
                    item.available_at = utc_now() + timedelta(
                        seconds=min(60, 2**item.attempt_count)
                    )
                    enqueue_delivery(session, item)

    async def reconcile(self) -> None:
        async with self.sessions() as session, session.begin():
            now = utc_now()
            items = await session.scalars(
                select(NotificationDelivery)
                .where(
                    (
                        (NotificationDelivery.status == "sending")
                        & (NotificationDelivery.lease_expires_at <= now)
                    )
                    | (
                        NotificationDelivery.status.in_(("pending", "retrying"))
                        & (
                            NotificationDelivery.available_at
                            <= now
                            - timedelta(seconds=self.settings.broker_visibility_timeout_seconds)
                        )
                    )
                )
                .limit(self.settings.outbox_batch_size)
                .with_for_update(skip_locked=True)
            )
            for item in items:
                if item.status == "sending":
                    item.status, item.error_code = "outcome_unknown", "delivery_lease_expired"
                else:
                    item.status, item.error_code = "failed", "delivery_publication_timeout"
