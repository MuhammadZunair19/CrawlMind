"""Outbox dispatcher process entry point."""

import asyncio

from crawlmind.config import get_settings
from crawlmind.database import Database
from crawlmind.logging import configure_logging
from crawlmind.messaging.outbox import OutboxDispatcher
from crawlmind.tasks.celery_app import celery_app


async def _main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    database = Database(settings)
    try:
        await OutboxDispatcher(
            database.require_session_factory(), celery_app, settings
        ).run_forever()
    finally:
        await database.dispose()


def main() -> None:
    asyncio.run(_main())


if __name__ == "__main__":
    main()
