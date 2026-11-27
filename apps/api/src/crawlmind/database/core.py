"""Async SQLAlchemy engine lifecycle and request sessions."""

import asyncio
from collections.abc import AsyncIterator

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from crawlmind.config import Settings


class DatabaseNotConfiguredError(RuntimeError):
    """Raised when a database operation is requested without a URL."""


class Database:
    def __init__(self, settings: Settings) -> None:
        self._connect_timeout = settings.database_connect_timeout_seconds
        if settings.database_url is None:
            self.engine: AsyncEngine | None = None
            self.session_factory: async_sessionmaker[AsyncSession] | None = None
            return
        self.engine = create_async_engine(
            settings.database_url.get_secret_value(),
            pool_pre_ping=True,
            hide_parameters=True,
            pool_size=settings.database_pool_size,
            max_overflow=settings.database_max_overflow,
            pool_timeout=settings.database_connect_timeout_seconds,
        )
        self.session_factory = async_sessionmaker(
            self.engine, class_=AsyncSession, expire_on_commit=False, autoflush=False
        )

    def require_session_factory(self) -> async_sessionmaker[AsyncSession]:
        if self.session_factory is None:
            raise DatabaseNotConfiguredError("database is not configured")
        return self.session_factory

    async def session(self) -> AsyncIterator[AsyncSession]:
        factory = self.require_session_factory()
        async with factory() as session:
            yield session

    async def ping(self) -> bool:
        if self.engine is None:
            return False
        try:
            async with asyncio.timeout(self._connect_timeout):
                async with self.engine.connect() as connection:
                    await connection.execute(text("SELECT 1"))
            return True
        except Exception:
            return False

    async def dispose(self) -> None:
        if self.engine is not None:
            await self.engine.dispose()
