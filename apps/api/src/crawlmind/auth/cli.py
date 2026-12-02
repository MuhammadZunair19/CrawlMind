"""Local administration using the operator's configured PostgreSQL connection."""

import argparse
import asyncio
from getpass import getpass
from uuid import UUID

from pydantic import BaseModel, EmailStr, ValidationError
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from crawlmind.auth.schemas import DisplayName
from crawlmind.auth.security import Passwords, SecurityError, normalized_email, validate_password
from crawlmind.auth.service import audit, lock_account, revoke_all
from crawlmind.config import get_settings
from crawlmind.database import Database
from crawlmind.database.accounts import UserAccount
from crawlmind.database.models import AIOperation, ScrapingJob, utc_now
from crawlmind.jobs.errors import ResourceNotFoundError


class LocalIdentity(BaseModel):
    email: EmailStr
    display_name: DisplayName


async def create_account(
    session: AsyncSession, identity: LocalIdentity, password_hash: str, *, role: str
) -> UUID:
    account = UserAccount(
        email=identity.email,
        normalized_email=normalized_email(identity.email),
        display_name=identity.display_name,
        password_hash=password_hash,
        role=role,
    )
    session.add(account)
    await session.flush()
    audit(session, None, "operator.account_created", "account", account.id, None)
    await session.commit()
    return account.id


async def assign_legacy(
    session: AsyncSession, owner_id: UUID, resource: str, resource_id: UUID
) -> None:
    target = await lock_account(session, owner_id)
    if not target.is_active:
        raise SecurityError(409, "account_disabled", "Select an active account")
    if resource == "job":
        query = update(ScrapingJob).where(
            ScrapingJob.id == resource_id, ScrapingJob.owner_id.is_(None)
        )
    elif resource == "operation":
        query = update(AIOperation).where(
            AIOperation.id == resource_id,
            AIOperation.owner_id.is_(None),
            AIOperation.job_id.is_(None),
        )
    else:
        raise ValueError("unknown resource")
    if await session.scalar(query.values(owner_id=owner_id).returning(query.table.c.id)) is None:
        raise ResourceNotFoundError("unassigned resource was not found")
    audit(session, None, "operator.legacy_assigned", resource, resource_id, None)
    await session.commit()


def parser() -> argparse.ArgumentParser:
    command = argparse.ArgumentParser(description=__doc__)
    commands = command.add_subparsers(dest="command", required=True)
    for name in ("create-admin", "create-user"):
        create = commands.add_parser(name)
        create.add_argument("--email", required=True)
        create.add_argument("--name", required=True)
    reset = commands.add_parser("reset-password")
    reset.add_argument("--user", required=True, type=UUID)
    listing = commands.add_parser("list-legacy")
    listing.add_argument("--limit", type=int, choices=range(1, 101), default=25)
    claim = commands.add_parser("assign")
    claim.add_argument("--user", required=True, type=UUID)
    claim.add_argument("--resource", choices=["job", "operation"], required=True)
    claim.add_argument("--id", required=True, type=UUID)
    return command


async def _run(args: argparse.Namespace) -> None:
    settings = get_settings()
    password_hash = None
    if args.command in {"create-admin", "create-user", "reset-password"}:
        password = getpass("Password: ")
        if password != getpass("Repeat password: "):
            raise SecurityError(422, "password_mismatch", "Passwords do not match")
        validate_password(password, settings.auth_minimum_password_length)
        password_hash = await Passwords().hash(password)
    database = Database(settings)
    try:
        async with database.require_session_factory()() as session:
            if args.command in {"create-admin", "create-user"} and password_hash:
                identity = LocalIdentity(email=args.email, display_name=args.name)
                owner = await create_account(
                    session,
                    identity,
                    password_hash,
                    role="admin" if args.command == "create-admin" else "user",
                )
                print(f"Created account {owner}")
            elif args.command == "reset-password" and password_hash:
                account = await lock_account(session, args.user)
                account.password_hash, account.updated_at = password_hash, utc_now()
                await revoke_all(session, account.id)
                audit(session, None, "operator.password_reset", "account", account.id, None)
                await session.commit()
                print("Password reset and sessions revoked")
            elif args.command == "list-legacy":
                jobs = select(ScrapingJob.id).where(ScrapingJob.owner_id.is_(None))
                operations = select(AIOperation.id).where(
                    AIOperation.owner_id.is_(None), AIOperation.job_id.is_(None)
                )
                for label, query in (("job", jobs), ("operation", operations)):
                    count = await session.scalar(select(func.count()).select_from(query.subquery()))
                    print(f"{count} unassigned {label} resources")
                    for resource_id in await session.scalars(
                        query.order_by("id").limit(args.limit)
                    ):
                        print(f"{label} {resource_id}")
            elif args.command == "assign":
                await assign_legacy(session, args.user, args.resource, args.id)
                print("Assigned resource")
    finally:
        await database.dispose()


def main() -> None:
    try:
        asyncio.run(_run(parser().parse_args()))
    except (IntegrityError, ValidationError):
        raise SystemExit("Invalid or conflicting account data") from None
    except (SecurityError, ResourceNotFoundError) as exc:
        raise SystemExit(str(exc)) from None
    except SQLAlchemyError:
        raise SystemExit("Database operation failed") from None


if __name__ == "__main__":
    main()
