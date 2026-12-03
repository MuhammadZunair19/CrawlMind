"""Browser session validation and path-level API authorization."""

import re
from dataclasses import dataclass
from datetime import timedelta
from secrets import compare_digest
from typing import Annotated, cast
from uuid import UUID

from fastapi import Depends, Request, Security
from fastapi.security import APIKeyCookie
from sqlalchemy import select, update

from crawlmind.auth.ownership import assert_owner, owned_jobs, owned_runs, owns_operation
from crawlmind.auth.security import SESSION_COOKIE, SecurityError, csrf_token, digest, reserve
from crawlmind.config import Settings
from crawlmind.database import Database
from crawlmind.database.accounts import UserAccount, UserSession
from crawlmind.database.models import (
    AIOperation,
    DeadLetterTask,
    ExtractedRecord,
    RecoveryAttempt,
    Schedule,
    ScrapingJob,
    ScrapingRun,
    utc_now,
)

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
SERVICE_COOKIE = APIKeyCookie(name=SESSION_COOKIE, scheme_name="BrowserSession", auto_error=False)
TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}\Z")


@dataclass(frozen=True, slots=True)
class Actor:
    user: UserAccount
    session_id: UUID


@dataclass(frozen=True, slots=True)
class AuditAction:
    action: str
    resource: str
    path_field: str | None


AUDITED_ROUTES = {
    ("POST", "/api/v1/workflows"): AuditAction("workflow.created", "workflow", None),
    ("PATCH", "/api/v1/workflows/{workflow_id}"): AuditAction(
        "workflow.updated",
        "workflow",
        "workflow_id",
    ),
    ("DELETE", "/api/v1/workflows/{workflow_id}"): AuditAction(
        "workflow.archived",
        "workflow",
        "workflow_id",
    ),
    ("POST", "/api/v1/workflow-runs/{run_id}/cancel"): AuditAction(
        "workflow.cancelled",
        "workflow_run",
        "run_id",
    ),
    ("POST", "/api/v1/notification-channels/{channel_id}/test"): AuditAction(
        "notification.tested",
        "notification_channel",
        "channel_id",
    ),
    ("POST", "/api/v1/notification-channels/{channel_id}/rotate"): AuditAction(
        "notification.key_rotated",
        "notification_channel",
        "channel_id",
    ),
    ("POST", "/api/v1/jobs"): AuditAction("job.created", "job", None),
    ("PATCH", "/api/v1/jobs/{job_id}"): AuditAction("job.updated", "job", "job_id"),
    ("DELETE", "/api/v1/jobs/{job_id}"): AuditAction("job.archived", "job", "job_id"),
    ("PATCH", "/api/v1/jobs/{job_id}/recovery-policy"): AuditAction(
        "recovery.policy", "job", "job_id"
    ),
    ("POST", "/api/v1/jobs/{job_id}/versions/{version}/restore"): AuditAction(
        "job.restored", "job", "job_id"
    ),
    ("POST", "/api/v1/recovery-attempts/{attempt_id}/approve"): AuditAction(
        "recovery.approved", "recovery", "attempt_id"
    ),
    ("POST", "/api/v1/recovery-attempts/{attempt_id}/reject"): AuditAction(
        "recovery.rejected", "recovery", "attempt_id"
    ),
    ("POST", "/api/v1/dead-letters/{dead_letter_id}/replay"): AuditAction(
        "run.replayed", "dead_letter", "dead_letter_id"
    ),
    ("POST", "/api/v1/runs/reconcile-stale"): AuditAction("run.reconciled", "run", None),
}


def settings_for(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


def check_origin(request: Request) -> None:
    if request.headers.get("origin") not in settings_for(request).browser_origins:
        raise SecurityError(403, "invalid_origin", "Request origin is not allowed")


def request_actor(request: Request) -> Actor:
    return cast(Actor, request.state.actor)


def declared_route_path(request: Request) -> str:
    route = request.scope.get("route")
    paths = cast(dict[int, str], request.app.state.declared_route_paths)
    return paths.get(id(route), "unmatched")


async def authenticate(
    request: Request,
    token: Annotated[str | None, Security(SERVICE_COOKIE)],
) -> Actor:
    if not token or TOKEN_PATTERN.fullmatch(token) is None:
        raise SecurityError(401, "authentication_required", "Sign in to continue")
    if request.method not in SAFE_METHODS:
        check_origin(request)
        csrf = request.headers.get("x-csrf-token", "")
        if len(csrf) != 64 or not compare_digest(
            csrf.encode("utf-8"), csrf_token(token).encode("ascii")
        ):
            raise SecurityError(403, "invalid_csrf", "Session verification failed")
    database = cast(Database, request.app.state.database)
    async with database.require_session_factory()() as session:
        now = utc_now()
        account = (
            await session.execute(
                select(UserAccount, UserSession.id, UserSession.last_seen_at)
                .join(UserSession, UserAccount.id == UserSession.user_id)
                .where(
                    UserSession.token_hash == digest(token),
                    UserSession.expires_at > now,
                    UserSession.revoked_at.is_(None),
                    UserAccount.is_active.is_(True),
                )
            )
        ).one_or_none()
        if account is None:
            raise SecurityError(401, "authentication_required", "Sign in to continue")
        user, session_id, last_seen = account
        request.state.actor = actor = Actor(user, session_id)
        if not await reserve(
            session, "api", str(user.id), settings_for(request).auth_requests_per_minute, 60
        ):
            raise SecurityError(429, "rate_limited", "Too many requests. Try again shortly.")
        if last_seen < now - timedelta(minutes=5):
            await session.execute(
                update(UserSession)
                .where(UserSession.id == session_id, UserSession.last_seen_at == last_seen)
                .values(last_seen_at=now)
            )
        await session.commit()
        return actor


CurrentActor = Annotated[Actor, Depends(authenticate)]


async def admin_only(actor: CurrentActor) -> Actor:
    if actor.user.role != "admin":
        raise SecurityError(403, "forbidden", "Administrator access required")
    return actor


Administrator = Annotated[Actor, Depends(admin_only)]


async def audit_resource(request: Request, _actor: CurrentActor) -> None:
    request.state.audit_action = AUDITED_ROUTES.get((request.method, declared_route_path(request)))


async def protect_resource(request: Request, actor: CurrentActor) -> None:
    """Authorize IDs parsed from the declared route, independent of request body values."""
    await audit_resource(request, actor)
    owner = actor.user.id
    jobs = owned_jobs(owner)
    runs = owned_runs(owner)
    queries = {
        "job_id": (ScrapingJob.id, ScrapingJob.owner_id == owner),
        "run_id": (ScrapingRun.id, ScrapingRun.job_id.in_(jobs)),
        "record_id": (ExtractedRecord.id, ExtractedRecord.job_id.in_(jobs)),
        "schedule_id": (Schedule.id, Schedule.job_id.in_(jobs)),
        "attempt_id": (RecoveryAttempt.id, RecoveryAttempt.job_id.in_(jobs)),
        "dead_letter_id": (DeadLetterTask.id, DeadLetterTask.run_id.in_(runs)),
        "operation_id": (AIOperation.id, owns_operation(owner)),
        "proposal_id": (AIOperation.id, owns_operation(owner)),
    }
    if not request.path_params.keys() & queries.keys():
        return
    database = cast(Database, request.app.state.database)
    async with database.require_session_factory()() as session:
        for key, value in request.path_params.items():
            if key not in queries:
                continue
            try:
                resource_id = UUID(str(value))
            except ValueError as exc:
                raise SecurityError(
                    422, "invalid_identifier", "Resource identifier must be a UUID"
                ) from exc
            column, predicate = queries[key]
            await assert_owner(session, select(column).where(column == resource_id, predicate))
