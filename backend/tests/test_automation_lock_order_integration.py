"""Project-scoped automation revalidates worker authority after waiting for the project."""

import asyncio
import os
from datetime import UTC, datetime
from typing import Literal
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.modules.automations.adapters.digest_repository import DigestTransactions
from app.modules.automations.adapters.repository import ScheduleTransactions
from app.modules.automations.application.digest_service import DigestService
from app.modules.automations.application.schedule_service import ScheduleService
from app.modules.automations.domain.digests import AuthorizedJobScope
from app.modules.automations.domain.schedules import ScheduleError
from tests.test_daily_summary_scheduler_integration import setup
from tests.test_daily_update_concurrency_integration import Case, case

__all__ = ["case"]
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.getenv("RUN_POSTGRES_INTEGRATION") != "1", reason="requires PostgreSQL"),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["schedule_pause", "digest_trigger", "digest_complete"])
async def test_automation_revalidates_manager_after_project_lock(
    case: Case, operation: Literal["schedule_pause", "digest_trigger", "digest_complete"]
) -> None:
    engine, actor, _, schedule, window, digests = await setup(case)
    scope = AuthorizedJobScope(actor=actor, at=datetime.now(UTC))
    delivery_id = None
    try:
        if operation == "digest_complete":
            await digests.trigger(scope, window.id, "CUTOFF")
            async with digests.transactions(actor) as repo:
                await repo.authenticate()
                delivery_id = await repo.claim(scope.at, "worker")
            assert delivery_id is not None

        async with engine.connect() as automation:
            waiter = await automation.scalar(text("SELECT pg_backend_pid()"))
            await automation.rollback()
            sessions = async_sessionmaker(automation, autoflush=False, expire_on_commit=False)
            schedules = ScheduleService(ScheduleTransactions(sessions))
            digests = DigestService(DigestTransactions(sessions))

            async def run_automation() -> None:
                with pytest.raises(ScheduleError, match="FORBIDDEN"):
                    if operation == "schedule_pause":
                        await schedules.pause(
                            actor, schedule.id, schedule.version, True, str(uuid4())
                        )
                    elif operation == "digest_trigger":
                        await digests.trigger(scope, window.id, "CUTOFF")
                    else:
                        assert delivery_id is not None
                        async with digests.transactions(actor) as repo:
                            await repo.complete_delivery(delivery_id, scope.at, "worker")

            async with (
                asyncio.timeout(5),
                asyncio.TaskGroup() as concurrent,
                engine.begin() as edit,
            ):
                await edit.execute(
                    text("SELECT id FROM projects WHERE id=:id FOR NO KEY UPDATE"),
                    {"id": schedule.project_id},
                )
                concurrent.create_task(run_automation())
                while not await edit.scalar(  # noqa: ASYNC110
                    text("SELECT pg_backend_pid()=ANY(pg_blocking_pids(:waiter))"),
                    {"waiter": waiter},
                ):
                    await asyncio.sleep(0.01)
                await edit.execute(text("SET LOCAL lock_timeout='300ms'"))
                await edit.execute(
                    text("UPDATE memberships SET role='EMPLOYEE' WHERE id=:id"),
                    {"id": actor.membership_id},
                )
    finally:
        await engine.dispose()
