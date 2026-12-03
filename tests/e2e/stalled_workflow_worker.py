"""Disposable worker that pauses after claiming a workflow node."""

import asyncio
import os
from uuid import UUID

from celery import Celery  # type: ignore[import-untyped]
from sqlalchemy.engine import make_url

from crawlmind.config import Settings
from crawlmind.database import Database
from crawlmind.workflows.engine import WorkflowEngine


class PausedEngine(WorkflowEngine):
    async def _perform(self, node_id: UUID, generation: int) -> None:
        await asyncio.Event().wait()


def main() -> None:
    postgres = os.environ["CRAWLMIND_TEST_DATABASE_URL"]
    broker = os.environ["CRAWLMIND_TEST_BROKER_URL"]
    prefix = os.environ["CRAWLMIND_WORKFLOW_TEST_NAMESPACE"]
    if not (make_url(postgres).database or "").endswith("_test") or not broker.endswith("/15"):
        raise ValueError("workflow worker fixtures require dedicated test datastore instances")
    settings = Settings(
        database_url=postgres,
        broker_url=broker,
        lease_duration_seconds=15,
        heartbeat_interval_seconds=2,
    )
    celery = Celery("phase7-paused-worker", broker=broker, set_as_current=False)
    celery.conf.update(
        task_default_queue="scraping",
        task_ignore_result=True,
        task_acks_late=True,
        task_reject_on_worker_lost=True,
        broker_transport_options={"global_keyprefix": prefix},
    )

    @celery.task(name="crawlmind.execute_workflow_node", shared=False, lazy=False)  # type: ignore[misc]
    def execute_node(node_id: str, generation: int) -> None:
        async def execute() -> None:
            database = Database(settings)
            try:
                await PausedEngine(database.require_session_factory(), settings).execute(
                    UUID(node_id),
                    generation,
                )
            finally:
                await database.dispose()

        asyncio.run(execute())

    celery.worker_main(["worker", "--pool=solo", "--queues=scraping", "--loglevel=WARNING"])


if __name__ == "__main__":
    main()
