import os
from collections.abc import AsyncIterator, Iterator
from uuid import UUID, uuid4

import httpx
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from crawlmind.auth.cli import LocalIdentity, assign_legacy, create_account
from crawlmind.auth.security import CSRF_COOKIE, Passwords
from crawlmind.database.models import ScrapingJob

ORIGIN = "http://127.0.0.1:3000"
TEST_PASSWORD = "Fixture-only test password 27"


@pytest.fixture(scope="session")
def postgres_url() -> str:
    url = os.getenv("CRAWLMIND_TEST_DATABASE_URL")
    if not url:
        pytest.skip("CRAWLMIND_TEST_DATABASE_URL is not configured")
    database_name = url.rsplit("/", maxsplit=1)[-1].split("?", maxsplit=1)[0]
    if not database_name.endswith("_test"):
        pytest.fail("refusing to run destructive tests against a database not ending in _test")
    return url


def alembic_config(url: str) -> Config:
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return config


@pytest.fixture(scope="session")
def migrated_postgres(postgres_url: str) -> Iterator[str]:
    config = alembic_config(postgres_url)
    command.downgrade(config, "base")
    command.upgrade(config, "head")
    yield postgres_url
    command.downgrade(config, "base")


@pytest.fixture
async def pg_sessions(
    migrated_postgres: str,
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(migrated_postgres, pool_pre_ping=True)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "TRUNCATE recovery_events, recovery_candidates, recovery_attempts, "
                "selector_profiles, "
                "ai_operations, record_embeddings, worker_heartbeats, "
                "dead_letter_tasks, schedule_occurrences, "
                "schedules, task_outbox, execution_attempts, run_record_observations, "
                "extracted_records, scraping_runs, scraping_job_versions, scraping_jobs, "
                "security_audit_logs, user_sessions, users, auth_request_buckets CASCADE"
            )
        )
    yield factory
    await engine.dispose()


@pytest.fixture
async def login_client(pg_sessions):
    password_hash = await Passwords().hash(TEST_PASSWORD)

    async def login(
        client: httpx.AsyncClient, *, role: str = "user", legacy_job: UUID | None = None
    ) -> UUID:
        email = f"account-{uuid4().hex}@example.com"
        async with pg_sessions() as session:
            actor = await create_account(
                session,
                LocalIdentity(email=email, display_name="Fixture account"),
                password_hash,
                role=role,
            )
            if legacy_job is not None:
                assert await session.scalar(
                    select(ScrapingJob.id).where(ScrapingJob.id == legacy_job)
                )
                await assign_legacy(session, actor, "job", legacy_job)
        client.headers["Origin"] = ORIGIN
        response = await client.post(
            "/api/v1/auth/login", json={"email": email, "password": TEST_PASSWORD}
        )
        assert response.status_code == 200, response.text
        csrf = client.cookies.get(CSRF_COOKIE)
        assert csrf is not None
        client.headers["X-CSRF-Token"] = csrf
        return actor

    return login
