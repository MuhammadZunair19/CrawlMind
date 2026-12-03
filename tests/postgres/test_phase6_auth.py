"""Real PostgreSQL checks for sessions, ownership, and administrative boundaries."""

import asyncio
import json
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import func, select, update
from werkzeug.wrappers import Response

from crawlmind.auth.cli import LocalIdentity, assign_legacy, create_account
from crawlmind.auth.security import CSRF_COOKIE, SESSION_COOKIE, Passwords, digest
from crawlmind.config import Settings
from crawlmind.database import Database
from crawlmind.database.accounts import SecurityAudit, UserAccount, UserSession
from crawlmind.database.models import (
    DeadLetterTask,
    RecoveryAttempt,
    RecoveryCandidate,
    ScrapingJob,
    utc_now,
)
from crawlmind.execution.coordinator import ExecutionCoordinator
from crawlmind.jobs.errors import ResourceNotFoundError
from crawlmind.jobs.schemas import JobExecutionConfiguration
from crawlmind.main import create_app
from crawlmind.recovery.service import RecoveryService
from crawlmind.scraping.http import HttpScraper
from crawlmind.scraping.robots import HttpRobotsChecker
from crawlmind.scraping.security import UrlSafetyPolicy

pytestmark = [pytest.mark.postgres, pytest.mark.integration]
ORIGIN = "http://127.0.0.1:3000"
PASSWORD = "A deliberately disposable passphrase"
NEW_PASSWORD = "Another deliberately disposable passphrase"
DATASET = json.loads(Path("tests/fixtures/phase5/development.json").read_text(encoding="utf-8"))


@asynccontextmanager
async def scrapers(_config: JobExecutionConfiguration) -> AsyncIterator[HttpScraper]:
    policy = UrlSafetyPolicy.for_tests()
    async with httpx.AsyncClient(trust_env=False, timeout=3) as client:
        yield HttpScraper(policy, client=client, robots=HttpRobotsChecker(client, policy))


@pytest.fixture
async def make_workspace(postgres_url, pg_sessions):
    databases = []

    def workspace(**overrides):
        settings = Settings(
            database_url=postgres_url,
            broker_url=os.getenv("CRAWLMIND_TEST_BROKER_URL", "redis://127.0.0.1:1/15"),
            auth_allowed_origins=ORIGIN,
            registration_enabled=True,
            default_requests_per_second=40,
            **overrides,
        )
        database = Database(settings)
        databases.append(database)
        app = create_app(
            settings,
            database=database,
            url_policy=UrlSafetyPolicy.for_tests(),
            scraper_context_factory=scrapers,
        )
        return app, settings

    yield workspace
    for database in databases:
        await database.dispose()


def client(app):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
        headers={"Origin": ORIGIN},
    )


def identity(name: str, password: str = PASSWORD) -> dict[str, str]:
    return {"email": f"{name}@example.com", "password": password}


async def sign_in(browser, name: str, password: str = PASSWORD):
    response = await browser.post("/api/v1/auth/login", json=identity(name, password))
    if response.is_success:
        browser.headers["X-CSRF-Token"] = browser.cookies[CSRF_COOKIE]
    return response


async def register(browser, name: str):
    response = await browser.post(
        "/api/v1/auth/register", json={**identity(name), "display_name": name}
    )
    assert response.status_code == 201, response.text
    return response


async def test_registration_login_fixation_expiry_and_logout(make_workspace, pg_sessions) -> None:
    app, _ = make_workspace()
    async with client(app) as browser, client(app) as stale:
        unauthenticated = await browser.get("/api/v1/jobs")
        assert unauthenticated.status_code == 401
        created = await register(browser, "Example")
        assert created.json()["role"] == "user" and SESSION_COOKIE not in browser.cookies
        duplicate = await browser.post(
            "/api/v1/auth/register", json={**identity("example"), "display_name": "Duplicate"}
        )
        assert duplicate.status_code == 409
        invalid = await sign_in(browser, "example", "incorrect password")
        unknown = await sign_in(browser, "missing", "incorrect password")
        assert invalid.status_code == unknown.status_code == 401
        assert invalid.json()["error"]["message"] == unknown.json()["error"]["message"]
        signed = await sign_in(browser, "example")
        assert signed.status_code == 200, signed.text
        cookies = signed.headers.get_list("set-cookie")
        assert any("HttpOnly" in value and "SameSite=strict" in value for value in cookies)
        assert signed.headers["cache-control"] == "no-store"
        first = browser.cookies[SESSION_COOKIE]
        stale.cookies.set(SESSION_COOKIE, first)
        assert (await sign_in(browser, "example")).status_code == 200
        second = browser.cookies[SESSION_COOKIE]
        assert second != first
        assert (await stale.get("/api/v1/auth/me")).status_code == 401
        async with pg_sessions() as session:
            stored = await session.scalar(
                select(UserSession).where(UserSession.token_hash == digest(second))
            )
            assert stored is not None and stored.token_hash != second
            assert (await session.scalar(select(UserAccount.password_hash))).startswith(
                "$argon2id$"
            )
            await session.execute(
                update(UserSession)
                .where(UserSession.id == stored.id)
                .values(expires_at=utc_now() - timedelta(seconds=1))
            )
            await session.commit()
        assert (await browser.get("/api/v1/auth/me")).status_code == 401
        assert (await sign_in(browser, "example")).status_code == 200
        assert (await browser.post("/api/v1/auth/logout")).status_code == 204
        assert (await browser.get("/api/v1/auth/me")).status_code == 401


async def test_csrf_rate_limits_and_password_change(make_workspace, pg_sessions) -> None:
    app, _ = make_workspace(auth_login_attempts_per_account=5)
    async with client(app) as first, client(app) as second:
        await register(first, "session")
        assert (await sign_in(first, "session")).status_code == 200
        assert (await sign_in(second, "session")).status_code == 200
        for headers, code in (
            ({"X-CSRF-Token": ""}, "invalid_csrf"),
            ({"Origin": "http://outside.example"}, "invalid_origin"),
        ):
            result = await first.patch(
                "/api/v1/auth/me", json={"display_name": "Changed"}, headers=headers
            )
            assert result.status_code == 403 and result.json()["error"]["code"] == code
        assert (await first.patch("/api/v1/auth/me", json={"role": "admin"})).status_code == 422
        assert (
            await first.patch("/api/v1/auth/me", json={"theme": "dark", "timezone": "Asia/Karachi"})
        ).status_code == 200
        session_ids = (await first.get("/api/v1/auth/sessions")).json()
        active_other = next(row for row in session_ids if not row["current"])
        assert (
            await first.delete(f"/api/v1/auth/sessions/{active_other['id']}")
        ).status_code == 204
        assert (await second.get("/api/v1/auth/me")).status_code == 401
        assert (await sign_in(second, "session")).status_code == 200
        change = await first.post(
            "/api/v1/auth/change-password",
            json={
                "current_password": PASSWORD,
                "new_password": NEW_PASSWORD,
            },
        )
        assert change.status_code == 204, change.text
        first.headers["X-CSRF-Token"] = first.cookies[CSRF_COOKIE]
        assert (await second.get("/api/v1/auth/me")).status_code == 401
        assert (await sign_in(second, "session", PASSWORD)).status_code == 401
        assert (await sign_in(second, "session", NEW_PASSWORD)).status_code == 200
        throttled = await sign_in(second, "session", NEW_PASSWORD)
        assert throttled.status_code == 429
        assert (await first.post("/api/v1/auth/logout-all")).status_code == 204
        assert (await second.get("/api/v1/auth/me")).status_code == 401
    async with pg_sessions() as session:
        actions = set(await session.scalars(select(SecurityAudit.action)))
        assert {
            "auth.password_changed",
            "auth.session_revoked",
            "auth.login_limited",
            "auth.logout_all",
        } <= actions


def job_payload(url: str, **extras):
    return {
        "target_url": url,
        "name": "Controlled catalog",
        "configuration": {
            "render_mode": "http",
            "record_container": ".product",
            "identity_fields": ["title"],
            "field_formats": {"price": "money"},
            "requests_per_second": 30,
        },
        "extraction_schema": {
            "fields": [
                {"name": "title", "selector": ".product-name"},
                {"name": "price", "selector": ".product-price", "value_type": "number"},
            ]
        },
        **extras,
    }


@pytest.fixture
def tenant_catalog(httpserver):
    state = {"changed": False}
    changed = next(case["html"] for case in DATASET["cases"] if case["name"] == "B_classes")

    def page(_request):
        return Response(
            changed if state["changed"] else DATASET["reference"], content_type="text/html"
        )

    httpserver.expect_request("/catalog").respond_with_handler(page)
    httpserver.expect_request("/robots.txt").respond_with_data("User-agent: *\nAllow: /\n")
    return httpserver.url_for("/catalog"), state


async def test_owned_resources_reject_valid_foreign_ids_and_exports(
    make_workspace, pg_sessions, tenant_catalog, login_client
) -> None:
    app, settings = make_workspace(ai_enabled=True)
    url, state = tenant_catalog
    async with client(app) as owner, client(app) as foreign, client(app) as admin:
        owner_id = await login_client(owner)
        await login_client(foreign)
        await login_client(admin, role="admin")
        job_response = await owner.post(
            "/api/v1/jobs", json=job_payload(url, recovery_policy={"mode": "suggest_only"})
        )
        assert job_response.status_code == 201, job_response.text
        job = job_response.json()["id"]
        run = await owner.post(f"/api/v1/jobs/{job}/run")
        assert run.json()["status"] == "succeeded", run.text
        run_id = run.json()["id"]
        record = (await owner.get(f"/api/v1/runs/{run_id}/records")).json()["items"][0]["id"]
        assert (await owner.get(f"/api/v1/records/{record}/observations")).json()[0][
            "run_id"
        ] == run_id
        schedule_response = await owner.post(
            "/api/v1/schedules",
            json={
                "job_id": job,
                "name": "Owned schedule",
                "cron_expression": "0 9 * * *",
                "timezone": "UTC",
            },
        )
        assert schedule_response.status_code == 201, schedule_response.text
        schedule = schedule_response.json()["id"]
        operation = (
            await owner.post("/api/v1/ai/schema/generate", json={"instruction": "Extract prices"})
        ).json()["operation_id"]
        state["changed"] = True
        failed = await owner.post(f"/api/v1/jobs/{job}/run")
        assert failed.json()["status"] == "failed", failed.text
        broken_id = UUID(failed.json()["id"])
        async with pg_sessions() as session:
            recovery = await session.scalar(
                select(RecoveryAttempt).where(RecoveryAttempt.original_run_id == broken_id)
            )
            assert recovery is not None
            dead_letter = await session.scalar(
                select(DeadLetterTask).where(DeadLetterTask.run_id == broken_id)
            )
            assert dead_letter is not None
        await RecoveryService(pg_sessions, settings, scrapers).execute(
            recovery.id, recovery.generation
        )
        async with pg_sessions() as session:
            candidate = await session.scalar(
                select(RecoveryCandidate.id)
                .where(RecoveryCandidate.recovery_attempt_id == recovery.id)
                .limit(1)
            )
            assert candidate
        denied = [
            await foreign.get(f"/api/v1/jobs/{job}"),
            await admin.get(f"/api/v1/jobs/{job}/versions/1"),
            await foreign.get(f"/api/v1/runs/{run_id}"),
            await foreign.get(f"/api/v1/runs/{run_id}/attempts"),
            await foreign.get(f"/api/v1/runs/{run_id}/records"),
            await foreign.get(f"/api/v1/records/{record}/observations"),
            await foreign.get(f"/api/v1/records/{record}/similar", params={"fields": "title"}),
            await foreign.get("/api/v1/records/export", params={"format": "csv", "job_id": job}),
            await foreign.get(f"/api/v1/schedules/{schedule}/occurrences"),
            await foreign.post(
                "/api/v1/schedules",
                json={"job_id": job, "name": "Wrong owner", "cron_expression": "0 9 * * *"},
            ),
            await foreign.get(f"/api/v1/ai/proposals/{operation}"),
            await foreign.post(f"/api/v1/ai/operations/{operation}/cancel"),
            await foreign.get(f"/api/v1/recovery-attempts/{recovery.id}/events"),
            await foreign.post(
                f"/api/v1/recovery-attempts/{recovery.id}/approve",
                json={"candidate_id": str(candidate)},
            ),
            await foreign.post(f"/api/v1/dead-letters/{dead_letter.id}/replay"),
        ]
        assert {response.status_code for response in denied} == {404}, [
            (r.status_code, r.text) for r in denied
        ]
        for path in ("jobs", "runs", "records", "schedules", "ai/operations", "dead-letters"):
            assert (await foreign.get(f"/api/v1/{path}")).json()["total"] == 0
        assert (await foreign.get("/api/v1/recovery-attempts")).json()["items"] == []
        assert (await foreign.get("/api/v1/dashboard/overview")).json()["total_jobs"] == 0
        assert (await owner.get("/api/v1/dashboard/overview")).json()["records"] == 2
        assert (await owner.get("/api/v1/records/export")).json()["metadata"]["count"] == 2
        assert (await foreign.get("/api/v1/workers")).status_code == 403
        assert (await foreign.post("/api/v1/runs/reconcile-stale", json={})).status_code == 403
        assert (await admin.get("/api/v1/workers")).status_code == 200
        audit_rows = (await admin.get("/api/v1/admin/audit")).json()["items"]
        assert any(
            row["action"] == "recovery.approved" and row["outcome"] == "denied"
            for row in audit_rows
        )
        assert (
            await admin.patch(f"/api/v1/admin/users/{owner_id}", json={"is_active": False})
        ).status_code == 200
        assert (await owner.get("/api/v1/jobs")).status_code == 401


async def test_operator_legacy_assignment_admin_guard_and_atomic_quotas(
    make_workspace, pg_sessions, login_client, tenant_catalog
) -> None:
    app, settings = make_workspace(
        max_jobs_per_user=1, max_schedules_per_user=1, max_active_runs_per_user=1
    )
    url, _ = tenant_catalog
    async with client(app) as regular, client(app) as operator:
        admin = await login_client(operator, role="admin")
        actor = await login_client(regular)
        async with pg_sessions() as session:
            legacy = ScrapingJob(name="Legacy", target_url=url, current_version=1)
            session.add(legacy)
            await session.commit()
        assert (await regular.get(f"/api/v1/jobs/{legacy.id}")).status_code == 404
        assert (await operator.get(f"/api/v1/jobs/{legacy.id}")).status_code == 404
        assert (
            await operator.patch(f"/api/v1/admin/users/{admin}", json={"role": "user"})
        ).status_code == 409
        assert (await regular.get("/api/v1/admin/users")).status_code == 403
        async with pg_sessions() as session:
            await assign_legacy(session, actor, "job", legacy.id)
            with pytest.raises(ResourceNotFoundError):
                await assign_legacy(session, admin, "job", legacy.id)
        assert (await regular.get(f"/api/v1/jobs/{legacy.id}")).status_code == 200
        await regular.delete(f"/api/v1/jobs/{legacy.id}")
        outcomes = await asyncio.gather(
            regular.post("/api/v1/jobs", json=job_payload(url)),
            regular.post("/api/v1/jobs", json=job_payload(url)),
        )
        assert sorted(response.status_code for response in outcomes) == [201, 409]
        job = next(response.json()["id"] for response in outcomes if response.is_success)
        schedule = {"job_id": job, "name": "Fixture", "cron_expression": "0 * * * *"}
        assert (await regular.post("/api/v1/schedules", json=schedule)).status_code == 201
        assert (await regular.post("/api/v1/schedules", json=schedule)).status_code == 409
        pending = await regular.post(f"/api/v1/jobs/{job}/enqueue")
        assert pending.status_code == 202
        identifier = UUID(pending.json()["run_id"])
        assert (
            await operator.patch(f"/api/v1/admin/users/{actor}", json={"is_active": False})
        ).status_code == 200
        claim = await ExecutionCoordinator(pg_sessions, settings).claim(
            identifier, task_id="disable-fixture", worker_id="worker"
        )
        assert claim is None
        async with pg_sessions() as session:
            assert await session.scalar(select(func.count()).select_from(UserAccount)) == 2


async def test_local_bootstrap_hashes_credentials_and_returns_unique_actor(pg_sessions) -> None:
    async with pg_sessions() as session:
        account_id = await create_account(
            session,
            LocalIdentity(email="operator@example.com", display_name="Operator"),
            await Passwords().hash(PASSWORD),
            role="admin",
        )
        account = await session.get(UserAccount, account_id)
        assert account is not None and account.role == "admin"
        assert account.password_hash != PASSWORD


async def test_https_session_flags_and_disabled_registration(postgres_url, pg_sessions) -> None:
    with pytest.raises(ValidationError, match="secure session cookies"):
        Settings(env="production")
    with pytest.raises(ValidationError, match="browser origins"):
        Settings(env="production", auth_secure_cookies=True, auth_allowed_origins="*")
    production = {
        "env": "production",
        "auth_secure_cookies": True,
        "auth_allowed_origins": "https://workspace.example.com",
    }
    with pytest.raises(ValidationError, match="production database credentials"):
        Settings(**production)
    strong = uuid4().hex
    settings = Settings(
        **production,
        database_url=f"postgresql+asyncpg://user:{strong}@postgres:5432/database",
        broker_url=f"redis://:{uuid4().hex}@valkey:6379/0",
    )
    database = Database(Settings(database_url=postgres_url))
    try:
        app = create_app(settings, database=database)
        email = f"secure-{uuid4().hex}@example.com"
        encrypted = await Passwords().hash(PASSWORD)
        async with pg_sessions() as session:
            await create_account(
                session,
                LocalIdentity(email=email, display_name="HTTPS account"),
                encrypted,
                role="user",
            )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://workspace.example.com",
            headers={"Origin": "https://workspace.example.com"},
        ) as browser:
            blocked = await browser.post(
                "/api/v1/auth/register", json={**identity("disabled"), "display_name": "Disabled"}
            )
            assert (
                blocked.status_code == 403
                and blocked.json()["error"]["code"] == "registration_disabled"
            )
            logged_in = await browser.post(
                "/api/v1/auth/login", json={"email": email, "password": PASSWORD}
            )
            assert logged_in.status_code == 200
            set_cookies = logged_in.headers.get_list("set-cookie")
            assert all("Secure" in value and "SameSite=strict" in value for value in set_cookies)
            assert any(
                value.startswith(SESSION_COOKIE) and "HttpOnly" in value for value in set_cookies
            )
            assert (await browser.get("/api/v1/auth/me")).status_code == 200
    finally:
        await database.dispose()


async def test_active_run_quota_is_atomic_across_jobs(
    make_workspace, login_client, tenant_catalog
) -> None:
    app, _ = make_workspace(max_active_runs_per_user=1)
    url, _ = tenant_catalog
    async with client(app) as browser:
        await login_client(browser)
        injection = await browser.post("/api/v1/jobs", json=job_payload(url, owner_id=str(uuid4())))
        assert injection.status_code == 422
        ids = [
            (await browser.post("/api/v1/jobs", json=job_payload(url))).json()["id"]
            for _ in range(2)
        ]
        results = await asyncio.gather(
            *(browser.post(f"/api/v1/jobs/{job_id}/enqueue") for job_id in ids)
        )
        assert sorted(response.status_code for response in results) == [202, 409]
