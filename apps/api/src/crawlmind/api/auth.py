"""Local account, opaque session, and administrative REST routes."""

from typing import Annotated, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from crawlmind.api.access import Administrator, CurrentActor, check_origin, settings_for
from crawlmind.api.dependencies import get_session
from crawlmind.auth.schemas import (
    AdminPatch,
    AuditPage,
    AuditView,
    AuthenticationOptions,
    Login,
    PasswordChange,
    ProfilePatch,
    Registration,
    SessionView,
    UserPage,
    UserView,
)
from crawlmind.auth.security import (
    CSRF_COOKIE,
    SESSION_COOKIE,
    Passwords,
    SecurityError,
    csrf_token,
    normalized_email,
    reserve,
    validate_password,
)
from crawlmind.auth.service import audit, change_account, issue_session, lock_account, revoke_all
from crawlmind.database.accounts import SecurityAudit, UserAccount, UserSession
from crawlmind.database.models import utc_now
from crawlmind.jobs.errors import ResourceConflictError, ResourceNotFoundError
from crawlmind.logging import correlation_id

router = APIRouter(prefix="/auth", tags=["authentication"])
admin_router = APIRouter(prefix="/admin", tags=["administration"])
Session = Annotated[AsyncSession, Depends(get_session)]


def credentials(request: Request) -> Passwords:
    return cast(Passwords, request.app.state.passwords)


def set_session_cookies(request: Request, response: Response, token: str) -> None:
    settings = settings_for(request)
    for key, value, http_only in (
        (SESSION_COOKIE, token, True),
        (CSRF_COOKIE, csrf_token(token), False),
    ):
        response.set_cookie(
            key,
            value,
            path="/",
            max_age=settings.auth_session_hours * 3600,
            secure=settings.auth_secure_cookies,
            httponly=http_only,
            samesite="strict",
        )


def clear_session_cookies(request: Request, response: Response) -> None:
    response.delete_cookie(
        SESSION_COOKIE,
        path="/",
        secure=settings_for(request).auth_secure_cookies,
        httponly=True,
        samesite="strict",
    )
    response.delete_cookie(
        CSRF_COOKIE, path="/", secure=settings_for(request).auth_secure_cookies, samesite="strict"
    )


async def admit_auth(request: Request, session: AsyncSession, kind: str, email: str) -> None:
    settings = settings_for(request)
    # The TCP peer is intentionally used. Client-supplied forwarded headers cannot vary the quota.
    peer = request.client.host if request.client else "unknown"
    limit = (
        settings.auth_registrations_per_ip
        if kind == "register"
        else settings.auth_login_attempts_per_ip
    )
    allowed = await reserve(session, f"{kind}:ip", peer, limit, 900)
    if kind == "login" and allowed:
        allowed = await reserve(
            session, "login:account", email, settings.auth_login_attempts_per_account, 900
        )
    if not allowed:
        audit(
            session,
            None,
            f"auth.{kind}_limited",
            "account",
            None,
            correlation_id.get(),
            denied=True,
        )
    await session.commit()
    if not allowed:
        raise SecurityError(429, "rate_limited", "Too many attempts. Try again later.")


@router.get("/options")
async def options(request: Request) -> AuthenticationOptions:
    settings = settings_for(request)
    return AuthenticationOptions(
        registration_enabled=settings.registration_enabled,
        minimum_password_length=settings.auth_minimum_password_length,
    )


@router.post("/register", status_code=201)
async def register(payload: Registration, request: Request, session: Session) -> UserView:
    check_origin(request)
    settings = settings_for(request)
    if not settings.registration_enabled:
        raise SecurityError(403, "registration_disabled", "Registration is disabled")
    email = normalized_email(payload.email)
    await admit_auth(request, session, "register", email)
    password = payload.password.get_secret_value()
    validate_password(password, settings.auth_minimum_password_length)
    account = UserAccount(
        email=payload.email,
        normalized_email=email,
        display_name=payload.display_name,
        password_hash=await credentials(request).hash(password),
        role="user",
    )
    session.add(account)
    try:
        await session.flush()
        audit(session, account.id, "auth.register", "account", account.id, correlation_id.get())
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        audit(session, None, "auth.register", "account", None, correlation_id.get(), denied=True)
        await session.commit()
        raise ResourceConflictError("an account could not be registered with that email") from exc
    return UserView.model_validate(account)


@router.post("/login")
async def login(payload: Login, request: Request, response: Response, session: Session) -> UserView:
    check_origin(request)
    email = normalized_email(payload.email)
    await admit_auth(request, session, "login", email)
    row = (
        await session.execute(
            select(UserAccount.id, UserAccount.password_hash).where(
                UserAccount.normalized_email == email, UserAccount.is_active.is_(True)
            )
        )
    ).one_or_none()
    await session.rollback()
    previous_hash = row.password_hash if row else None
    matched = await credentials(request).verify(previous_hash, payload.password.get_secret_value())
    user = await lock_account(session, row.id) if row and matched else None
    if user is None or not user.is_active or user.password_hash != previous_hash:
        audit(session, None, "auth.login", "account", None, correlation_id.get(), denied=True)
        await session.commit()
        raise SecurityError(401, "invalid_credentials", "Email or password is incorrect")
    user.last_login_at = utc_now()
    token = await issue_session(
        session, user.id, settings_for(request), request.cookies.get(SESSION_COOKIE)
    )
    audit(session, user.id, "auth.login", "account", user.id, correlation_id.get())
    await session.commit()
    set_session_cookies(request, response, token)
    return UserView.model_validate(user)


@router.get("/me")
async def me(actor: CurrentActor) -> UserView:
    return UserView.model_validate(actor.user)


@router.patch("/me")
async def patch_me(payload: ProfilePatch, actor: CurrentActor, session: Session) -> UserView:
    user = await lock_account(session, actor.user.id)
    for name, value in payload.model_dump(exclude_none=True).items():
        setattr(user, name, value)
    user.updated_at = utc_now()
    audit(session, user.id, "auth.profile_updated", "account", user.id, correlation_id.get())
    await session.commit()
    return UserView.model_validate(user)


@router.post("/change-password", status_code=204)
async def change_password(
    payload: PasswordChange,
    request: Request,
    response: Response,
    actor: CurrentActor,
    session: Session,
) -> None:
    settings = settings_for(request)
    proposed = payload.new_password.get_secret_value()
    validate_password(proposed, settings.auth_minimum_password_length)
    allowed = await reserve(session, "password:change", str(actor.user.id), 8, 900)
    await session.commit()
    if not allowed:
        raise SecurityError(429, "rate_limited", "Too many attempts. Try again later.")
    expected = actor.user.password_hash
    if not await credentials(request).verify(expected, payload.current_password.get_secret_value()):
        audit(
            session,
            actor.user.id,
            "auth.password_changed",
            "account",
            actor.user.id,
            correlation_id.get(),
            denied=True,
        )
        await session.commit()
        raise SecurityError(401, "invalid_credentials", "Current password is incorrect")
    replacement = await credentials(request).hash(proposed)
    user = await lock_account(session, actor.user.id)
    if user.password_hash != expected or not user.is_active:
        raise ResourceConflictError("account security changed. Sign in and retry.")
    user.password_hash = replacement
    user.updated_at = utc_now()
    await revoke_all(session, user.id)
    token = await issue_session(session, user.id, settings)
    audit(session, user.id, "auth.password_changed", "account", user.id, correlation_id.get())
    await session.commit()
    set_session_cookies(request, response, token)


@router.get("/sessions")
async def sessions(actor: CurrentActor, session: Session) -> list[SessionView]:
    rows = await session.scalars(
        select(UserSession)
        .where(UserSession.user_id == actor.user.id, UserSession.expires_at > utc_now())
        .order_by(UserSession.last_seen_at.desc(), UserSession.id)
        .limit(50)
    )
    return [
        SessionView.model_validate(row).model_copy(update={"current": row.id == actor.session_id})
        for row in rows
    ]


async def end_session(
    session: AsyncSession, user_id: UUID, session_id: UUID, *, action: str
) -> None:
    result = await session.scalar(
        update(UserSession)
        .where(UserSession.id == session_id, UserSession.user_id == user_id)
        .values(revoked_at=func.coalesce(UserSession.revoked_at, utc_now()))
        .returning(UserSession.id)
    )
    if result is None:
        raise ResourceNotFoundError("session was not found")
    audit(session, user_id, action, "session", session_id, correlation_id.get())
    await session.commit()


@router.delete("/sessions/{session_id}", status_code=204)
async def revoke_session(
    session_id: UUID, request: Request, response: Response, actor: CurrentActor, session: Session
) -> None:
    await end_session(session, actor.user.id, session_id, action="auth.session_revoked")
    if actor.session_id == session_id:
        clear_session_cookies(request, response)


@router.post("/logout", status_code=204)
async def logout(
    request: Request, response: Response, actor: CurrentActor, session: Session
) -> None:
    await end_session(session, actor.user.id, actor.session_id, action="auth.logout")
    clear_session_cookies(request, response)


@router.post("/logout-all", status_code=204)
async def logout_all(
    request: Request, response: Response, actor: CurrentActor, session: Session
) -> None:
    await lock_account(session, actor.user.id)
    await revoke_all(session, actor.user.id)
    audit(session, actor.user.id, "auth.logout_all", "account", actor.user.id, correlation_id.get())
    await session.commit()
    clear_session_cookies(request, response)


@admin_router.get("/users")
async def users(
    _actor: Administrator,
    session: Session,
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 30,
) -> UserPage:
    rows = await session.scalars(
        select(UserAccount)
        .order_by(UserAccount.created_at.desc(), UserAccount.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    total = await session.scalar(select(func.count()).select_from(UserAccount))
    return UserPage(
        items=[UserView.model_validate(row) for row in rows],
        total=total or 0,
        page=page,
        page_size=page_size,
    )


@admin_router.patch("/users/{user_id}")
async def update_user(
    user_id: UUID, payload: AdminPatch, actor: Administrator, session: Session
) -> UserView:
    return UserView.model_validate(
        await change_account(session, actor.user.id, user_id, payload, correlation_id.get())
    )


@admin_router.get("/audit")
async def audit_log(
    _actor: Administrator,
    session: Session,
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 30,
) -> AuditPage:
    rows = await session.scalars(
        select(SecurityAudit)
        .order_by(SecurityAudit.created_at.desc(), SecurityAudit.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    total = await session.scalar(select(func.count()).select_from(SecurityAudit))
    return AuditPage(
        items=[AuditView.model_validate(row) for row in rows],
        total=total or 0,
        page=page,
        page_size=page_size,
    )
