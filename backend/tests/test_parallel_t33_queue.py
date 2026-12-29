"""T33. Compare queue wait with real claims and a gated, offline turn handler."""

import asyncio
import os
from datetime import UTC, datetime, timedelta
from math import ceil
from time import perf_counter
from uuid import UUID, uuid4

import pytest

from app.core.config import Settings
from app.core.database import create_database_engine, create_session_factory
from app.modules.assistant.adapters.transaction import PostgreSQLAssistantTransactionFactory
from app.modules.assistant.application.job_service import AssistantJobService
from app.modules.assistant.application.service import AssistantService
from app.modules.assistant.domain.models import AssistantJob
from tests.test_orchestrator_tool_loop_worker_integration import PlanningSnapshot, seed_manager

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.skipif(os.getenv("RUN_POSTGRES_INTEGRATION") != "1", reason="PostgreSQL opt-in"),
]


@pytest.mark.parametrize("same_org", [True, False])
@pytest.mark.parametrize("short_first", [True, False])
async def test_independent_conversations(same_org: bool, short_first: bool) -> None:
    engine = create_database_engine(Settings(environment="test"))
    try:
        actor = await seed_manager(engine, uuid4(), uuid4())
        other = actor if same_org else await seed_manager(engine, uuid4(), uuid4())
        actors = (actor, other)
        tx = PostgreSQLAssistantTransactionFactory(create_session_factory(engine))
        service = AssistantService(
            transaction_factory=tx,
            planning_snapshot=PlanningSnapshot(),
            orchestrator_version="1.0.0",
            orchestrator_fingerprint="orchestrator-test",
        )
        scopes = {a.organization_id for a in actors}
        trials = int(os.getenv("T33_TRIALS", "1"))
        assert trials > 0
        misses = {1: 0, 2: 0}
        waits: dict[int, list[float]] = {1: [], 2: []}
        totals: dict[int, list[float]] = {1: [], 2: []}

        async def trial(count: int) -> None:
            runs: list[UUID] = []
            queued: list[float] = []
            for user in actors:
                key = uuid4().hex
                conversation = await service.create_conversation(
                    actor=user, locale="en", title="Queue", request_id=key, idempotency_key=key
                )
                posted = await service.post_message(
                    actor=user,
                    conversation_id=conversation.conversation.id,
                    message="Read",
                    locale="en",
                    card_action=None,
                    if_match_version=None,
                    request_id=key,
                    idempotency_key=key,
                )
                queued.append(perf_counter())
                runs.append(posted.run.id)
            started: dict[int, float] = {}
            settled: dict[int, float] = {}
            done: list[int] = []
            entered, release = asyncio.Event(), asyncio.Event()
            short = 0 if short_first else 1

            async def handler(*, job: AssistantJob, worker_id: str) -> None:
                index = runs.index(job.orchestration_run_id)
                assert index not in started and job.locked_by == worker_id
                assert job.organization_id == actors[index].organization_id
                started[index] = perf_counter()
                entered.set()
                if index != short:
                    # Hold the first long job until the independent claim settles.
                    if count == 2 and not short_first:
                        await release.wait()
                    await asyncio.sleep(max(0, 0.15 - (perf_counter() - started[index])))
                done.append(index)

            async def claim(index: int) -> None:
                worker = AssistantJobService(
                    transaction_factory=tx, handler=handler, organization_scopes=scopes
                )
                # An empty SKIP LOCKED poll dispatches no handler. Include any
                # such polls in the measured wait, never retry a claimed job.
                for _ in range(5):
                    if await worker.run_once(
                        worker_id=f"t33-{index % count}",
                        organization_id=actors[index].organization_id,
                    ):
                        break
                    misses[count] += 1
                    await asyncio.sleep(0.01)
                else:
                    pytest.fail("no eligible job after five polls")
                settled[index] = perf_counter()

            async with asyncio.timeout(10), asyncio.TaskGroup() as group:
                first = group.create_task(claim(0))
                await entered.wait()
                if count == 1:
                    await first
                await claim(1)
                if count == 2 and not short_first:
                    assert done == [short]
                    release.set()
            assert done == ([0, 1] if short_first or count == 1 else [1, 0])
            totals[count].append(1000 * (settled[short] - queued[short]))
            waits[count].append(1000 * (started[short] - queued[short]))

        for i in range(trials):
            for count in (1, 2) if i % 2 == 0 else (2, 1):
                await trial(count)
        for count, samples in waits.items():
            samples.sort()
            total = sorted(totals[count])
            print(
                f"T33 same_org={same_org} short_first={short_first} workers={count} n={trials} "
                f"wait_ms p50={samples[ceil(trials * 0.5) - 1]:.1f} "
                f"p95={samples[ceil(trials * 0.95) - 1]:.1f} "
                f"empty_polls={misses[count]} settled_ms p50={total[ceil(trials * 0.5) - 1]:.1f} "
                f"p95={total[ceil(trials * 0.95) - 1]:.1f}"
            )
    finally:
        await engine.dispose()


async def test_followup_waits_for_previous_turn_across_claim_and_retry() -> None:
    """A worker must not skip a locked, running or delayed first turn."""

    engine = create_database_engine(Settings(environment="test"))
    try:
        org = uuid4()
        actor = await seed_manager(engine, org, uuid4())
        tx = PostgreSQLAssistantTransactionFactory(create_session_factory(engine))
        service = AssistantService(
            transaction_factory=tx,
            planning_snapshot=PlanningSnapshot(),
            orchestrator_version="1.0.0",
            orchestrator_fingerprint="orchestrator-test",
        )
        conversation = await service.create_conversation(
            actor=actor,
            locale="en",
            title="Follow-up",
            request_id="create",
            idempotency_key="create",
        )
        jobs: list[AssistantJob] = []
        for key in ("first", "second"):
            posted = await service.post_message(
                actor=actor,
                conversation_id=conversation.conversation.id,
                message=key,
                locale="en",
                card_action=None,
                if_match_version=None,
                request_id=key,
                idempotency_key=key,
            )
            jobs.append(posted.job)
        now = datetime.now(UTC)
        retry = now + timedelta(seconds=5)

        async def next_job(at: datetime) -> AssistantJob | None:
            async with tx(org) as other:
                return await other.repository.claim_job(
                    organization_id=org,
                    worker_id="second-worker",
                    now=at,
                    lease_until=at + timedelta(minutes=1),
                )

        async with asyncio.timeout(10):
            async with tx(org) as first:
                job = await first.repository.claim_job(
                    organization_id=org,
                    worker_id="first-worker",
                    now=now,
                    lease_until=now + timedelta(minutes=1),
                )
                assert job and job.id == jobs[0].id
                assert await next_job(now) is None
                await first.commit()
            assert await next_job(now) is None
            async with tx(org) as failed:
                await failed.repository.fail_job(
                    job_id=job.id,
                    worker_id="first-worker",
                    error_code="ASSISTANT_EXECUTION_FAILED",
                    next_available_at=retry,
                )
                await failed.commit()
            assert await next_job(now) is None
            async with tx(org) as recovered:
                claimed = await recovered.repository.claim_job(
                    organization_id=org,
                    worker_id="second-worker",
                    now=retry,
                    lease_until=retry + timedelta(minutes=1),
                )
                assert claimed and claimed.id == job.id and claimed.attempt_count == 2
                await recovered.repository.complete_job(job_id=job.id, worker_id="second-worker")
                await recovered.commit()
            following = await next_job(retry)
            assert following and following.id == jobs[1].id
    finally:
        await engine.dispose()
