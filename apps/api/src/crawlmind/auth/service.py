"""Short account and session transactions shared by REST and local administration."""

from datetime import timedelta
from uuid import UUID

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from crawlmind.auth.schemas import AdminPatch
from crawlmind.auth.security import SecurityError, digest, new_token
from crawlmind.config import Settings
from crawlmind.database.accounts import RequestBucket, SecurityAudit, UserAccount, UserSession
from crawlmind.database.models import utc_now
from crawlmind.jobs.errors import ResourceConflictError, ResourceNotFoundError


def audit(
    session: AsyncSession,
    actor_id: UUID | None,
    action: str,
    resource_type: str,
    resource_id: UUID | None,
    correlation: str | None,
    *,
    denied: bool = False,
) -> None:
    session.add(
        SecurityAudit(
            actor_user_id=actor_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            correlation_id=correlation,
            outcome="denied" if denied else "success",
        )
    )


async def revoke_all(session: AsyncSession, user_id: UUID) -> None:
    await session.execute(
        update(UserSession)
        .where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
        .values(revoked_at=utc_now())
    )


async def issue_session(
    session: AsyncSession, user_id: UUID, settings: Settings, previous_token: str | None = None
) -> str:
    if previous_token:
        await session.execute(
            update(UserSession)
            .where(
                UserSession.token_hash == digest(previous_token), UserSession.revoked_at.is_(None)
            )
            .values(revoked_at=utc_now())
        )
    now = utc_now()
    excess = (
        select(UserSession.id)
        .where(
            UserSession.user_id == user_id,
            UserSession.revoked_at.is_(None),
            UserSession.expires_at > now,
        )
        .order_by(UserSession.created_at.desc(), UserSession.id)
        .offset(14)
    )
    await session.execute(
        update(UserSession).where(UserSession.id.in_(excess)).values(revoked_at=now)
    )
    token = new_token()
    session.add(
        UserSession(
            user_id=user_id,
            token_hash=digest(token),
            expires_at=now + timedelta(hours=settings.auth_session_hours),
        )
    )
    return token


async def lock_account(session: AsyncSession, user_id: UUID) -> UserAccount:
    account = await session.get(UserAccount, user_id, with_for_update=True)
    if account is None:
        raise ResourceNotFoundError("account was not found")
    return account


async def change_account(
    session: AsyncSession, actor_id: UUID, user_id: UUID, patch: AdminPatch, correlation: str | None
) -> UserAccount:
    # Serialize the final-active-admin invariant across account rows.
    await session.execute(text("SELECT pg_advisory_xact_lock(701634883)"))
    actor = await lock_account(session, actor_id)
    if actor.role != "admin" or not actor.is_active:
        raise SecurityError(403, "forbidden", "Administrator access required")
    user = await lock_account(session, user_id)
    role = patch.role or user.role
    active = patch.is_active if patch.is_active is not None else user.is_active
    if user.role == "admin" and user.is_active and (role != "admin" or not active):
        remaining = await session.scalar(
            select(func.count())
            .select_from(UserAccount)
            .where(
                UserAccount.role == "admin",
                UserAccount.is_active.is_(True),
                UserAccount.id != user_id,
            )
        )
        if not remaining:
            raise ResourceConflictError("the final active administrator must remain active")
    if user.role != role:
        audit(session, actor_id, "account.role_changed", "account", user_id, correlation)
    if user.is_active != active:
        action = "account.activated" if active else "account.deactivated"
        audit(session, actor_id, action, "account", user_id, correlation)
    if user.role != role or user.is_active != active:
        user.role, user.is_active, user.updated_at = role, active, utc_now()
        await revoke_all(session, user.id)
    await session.commit()
    return user


async def prune_security_history(session: AsyncSession, settings: Settings) -> None:
    now = utc_now()
    for model, condition in (
        (
            SecurityAudit,
            SecurityAudit.created_at < now - timedelta(days=settings.auth_audit_retention_days),
        ),
        (UserSession, UserSession.expires_at < now - timedelta(days=7)),
    ):
        ids = select(model.id).where(condition).limit(settings.outbox_batch_size)
        await session.execute(delete(model).where(model.id.in_(ids)))
    expired = select(RequestBucket.key).where(RequestBucket.expires_at < now).limit(1000)
    await session.execute(delete(RequestBucket).where(RequestBucket.key.in_(expired)))
    await session.commit()
