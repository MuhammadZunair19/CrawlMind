"""Opaque token, password, and rate-limit primitives."""

import hashlib
import secrets
from datetime import UTC, datetime
from functools import lru_cache

from anyio import CapacityLimiter, to_thread
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from crawlmind.database.accounts import RequestBucket
from crawlmind.database.models import utc_now

SESSION_COOKIE = "crawlmind_session"
CSRF_COOKIE = "crawlmind_csrf"
TOKEN_LENGTH = 43


class SecurityError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code = status, code


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def new_token() -> str:
    return secrets.token_urlsafe(32)


def csrf_token(token: str) -> str:
    return digest(f"crawlmind:csrf:{token}")


def normalized_email(email: str) -> str:
    return email.strip().casefold()


def validate_password(password: str, minimum: int) -> None:
    if not minimum <= len(password) <= 256 or len(password.encode("utf-8")) > 1024:
        raise SecurityError(422, "invalid_password", f"Use between {minimum} and 256 characters")


@lru_cache(maxsize=1)
def _unmatched_hash() -> str:
    return PasswordHasher(time_cost=3, memory_cost=65536, parallelism=2).hash(new_token())


class Passwords:
    def __init__(self) -> None:
        self._hasher = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=2)
        self._capacity = CapacityLimiter(2)

    def _verify(self, expected: str | None, submitted: str) -> bool:
        try:
            matches = self._hasher.verify(expected or _unmatched_hash(), submitted)
        except (InvalidHashError, VerificationError):
            return False
        return expected is not None and matches

    async def hash(self, password: str) -> str:
        return await to_thread.run_sync(self._hasher.hash, password, limiter=self._capacity)

    async def verify(self, expected: str | None, submitted: str) -> bool:
        return await to_thread.run_sync(self._verify, expected, submitted, limiter=self._capacity)


async def reserve(session: AsyncSession, name: str, subject: str, limit: int, seconds: int) -> bool:
    window = int(utc_now().timestamp()) // seconds
    key = digest(f"{name}:{window}:{subject}")
    insert_bucket = insert(RequestBucket).values(
        key=key,
        requests=1,
        expires_at=datetime.fromtimestamp((window + 1) * seconds, tz=UTC),
    )
    statement = insert_bucket.on_conflict_do_update(
        index_elements=[RequestBucket.key],
        set_={"requests": RequestBucket.requests + 1},
        where=RequestBucket.requests < limit,
    ).returning(RequestBucket.requests)
    return await session.scalar(statement) is not None
