import os
from collections.abc import AsyncIterator, Iterator

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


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
                "extracted_records, scraping_runs, scraping_job_versions, scraping_jobs CASCADE"
            )
        )
    yield factory
    await engine.dispose()
