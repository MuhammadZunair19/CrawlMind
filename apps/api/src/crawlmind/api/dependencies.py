"""FastAPI dependencies for database-backed Phase 2 routes."""

from collections.abc import AsyncIterator

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    database = request.app.state.database
    async for session in database.session():
        yield session
