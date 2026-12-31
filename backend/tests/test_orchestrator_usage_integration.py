"""Real atomic conservation and tenant/lease boundaries; synthetic providers only."""

import asyncio
import json
import os
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Literal
from uuid import UUID, uuid4, uuid5

import pytest
from sqlalchemy import text

from app.core.execution_fence import ExecutionFenceContext, WorkflowJobFence, execution_fence
from app.modules.assistant.adapters.session_usage import LedgerBudgetExhausted, PostgreSQLRunBudget
from app.modules.assistant.adapters.tool_loop_recorder import session_scope
from app.modules.assistant.domain.session import SessionError
from app.modules.assistant.domain.session_usage import JobClaim
from app.modules.planning_runs.adapters.transaction import PostgreSQLPlanningRunTransactionFactory
from tests.test_orchestrator_session_log_integration import Journal
from tests.test_orchestrator_session_log_integration import journal as journal
from work_management_ai.model_gateway.contracts import ModelUsage
from work_management_ai.runtime.contracts import ActorReference
from work_management_ai.runtime.run_budget import (
    BudgetError,
    BudgetReceipt,
    CandidateBudget,
    ChildAllocation,
    ChildJobClaim,
    UsageReservation,
    candidate_budget,
    specialist_tool_budget,
)
from work_management_ai.runtime.tool_loop_contracts import RunLease, RunScope, ToolLoopUsage

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.getenv("RUN_POSTGRES_INTEGRATION") != "1", reason="PostgreSQL opt-in"),
]


foreign_journal = journal


@pytest.mark.asyncio
@pytest.mark.parametrize("interrupted", [False, True])
async def test_job_budget_survives_parent_expiry_and_denies_reclaimed_attempt(
    journal: Journal,
    foreign_journal: Journal,
    interrupted: bool,
):
    engine, sessions, actor, _, scope, lease, _, _ = journal
    store = PostgreSQLRunBudget(sessions, actor)
    allocation = ChildAllocation(
        allocation_id=uuid4(),
        allowance=ToolLoopUsage(
            total_model_requests=2,
            total_tool_calls=1,
            input_tokens=500,
            output_tokens=200,
            segments=1,
            active_seconds=180,
        ),
    )
    await store.allocate_child(scope, allocation, lease=lease)
    job_id, workflow_id = uuid4(), uuid4()
    deadline = datetime.now(UTC) + timedelta(minutes=3)
    async with engine.begin() as conn:
        ids = {
            "org": scope.organization_id,
            "actor": scope.membership_id,
            "workflow": workflow_id,
            "job": job_id,
            "deadline": deadline,
        }
        await conn.execute(
            text(
                "INSERT INTO workflow_runs (id,organization_id,requested_by_membership_id,status,"
                "workflow_name,workflow_version,verifier_version,input_goal_text) "
                "VALUES (:workflow,:org,:actor,'RUNNING','project_planning','1.0.0','1.0.0','Test')"
            ),
            ids,
        )
        await conn.execute(
            text(
                "INSERT INTO workflow_jobs (id,organization_id,workflow_run_id,job_type,status,"
                "payload,attempt_count,locked_by_worker_id,lease_until) "
                "VALUES (:job,:org,:workflow,'test','RUNNING','{}',1,'worker',:deadline)"
            ),
            ids,
        )
    await store.bind_job(scope, allocation.allocation_id, "PLANNING", job_id, lease=lease)
    with pytest.raises(SessionError, match="ALLOCATION_OWNED_BY_JOB"):
        await store.child_available(
            scope, lease=lease, allocation_id=allocation.allocation_id, interval_id=uuid4()
        )
    await store.close_child(scope, allocation.allocation_id, lease=lease)
    _, foreign_sessions, foreign_actor, _, _, _, _, _ = foreign_journal
    async with foreign_sessions() as foreign, foreign.begin():
        await foreign.execute(text("SET LOCAL ROLE app_runtime"))
        await foreign.execute(
            text(
                "SELECT set_config('app.organization_id',:org,true), "
                "set_config('app.membership_id',:actor,true)"
            ),
            {"org": str(foreign_actor.organization_id), "actor": str(foreign_actor.membership_id)},
        )
        assert (
            await foreign.scalar(
                text("SELECT count(*) FROM orchestration_child_jobs WHERE organization_id=:org"),
                {"org": scope.organization_id},
            )
            == 0
        )
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE orchestration_runtime_states "
                "SET lease_until=clock_timestamp()-interval '1 second' "
                "WHERE organization_id=:org AND orchestration_run_id=:run"
            ),
            {"org": scope.organization_id, "run": scope.orchestration_run_id},
        )
    claim = ChildJobClaim(
        kind="PLANNING",
        job_id=job_id,
        worker_id="worker",
        attempt=1,
        lease_until=deadline,
    )
    assert await store.job_scope(claim) == (scope, allocation.allocation_id)
    with pytest.raises(SessionError, match="SESSION_NOT_FOUND"):
        await PostgreSQLRunBudget(foreign_sessions, foreign_actor).job_scope(claim)
    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE memberships SET is_active=false WHERE organization_id=:org AND id=:actor"),
            ids,
        )
    with pytest.raises(SessionError, match="SESSION_NOT_FOUND"):
        await store.job_scope(claim)
    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE memberships SET is_active=true WHERE organization_id=:org AND id=:actor"),
            ids,
        )
    active = await store.reserve_for_job(
        scope,
        allocation.allocation_id,
        job_claim_token=claim,
        reservation=UsageReservation(kind="INTERVAL", allocation_id=allocation.allocation_id),
    )
    receipt = await store.reserve_for_job(
        scope,
        allocation.allocation_id,
        job_claim_token=claim,
        reservation=UsageReservation(
            kind="MODEL",
            allocation_id=allocation.allocation_id,
            interval_id=active.reservation.operation_id,
            input_tokens=30,
            output_tokens=20,
        ),
    )
    await store.settle_for_job(scope, receipt, ModelUsage(input_tokens=20, output_tokens=10))
    effect = await store.reserve_for_job(
        scope,
        allocation.allocation_id,
        job_claim_token=claim,
        reservation=UsageReservation(
            kind="TOOL",
            allocation_id=allocation.allocation_id,
            interval_id=active.reservation.operation_id,
        ),
    )
    fence = ExecutionFenceContext(
        actor=actor,
        scope=session_scope(scope),
        lease=None,
        operation_id=effect.reservation.operation_id,
        interval_id=active.reservation.operation_id,
        workflow=WorkflowJobFence(
            allocation_id=allocation.allocation_id,
            claim=JobClaim("PLANNING", job_id, "worker", 1, deadline),
        ),
    )
    transactions = PostgreSQLPlanningRunTransactionFactory(sessions)
    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE memberships SET role='EMPLOYEE' WHERE organization_id=:org AND id=:actor"),
            ids,
        )
    with pytest.raises(SessionError, match="SESSION_NOT_FOUND"), execution_fence(fence):
        async with transactions(actor) as transaction:
            await transaction.commit()
    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE memberships SET role='MANAGER' WHERE organization_id=:org AND id=:actor"),
            ids,
        )
    with execution_fence(fence):
        async with transactions(actor) as transaction:
            await transaction.session.execute(
                text(
                    "UPDATE workflow_runs SET updated_at=clock_timestamp() "
                    "WHERE organization_id=:org AND id=:workflow"
                ),
                ids,
            )
            await transaction.commit()
    await store.settle_for_job(scope, effect, None)
    if not interrupted:
        await store.settle_for_job(scope, active, None)
        await store.close_for_job(scope, allocation.allocation_id, claim)
        assert (await store.remaining(scope)).available.total_model_requests == 23
    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE workflow_jobs SET attempt_count=2 WHERE organization_id=:org AND id=:job"),
            ids,
        )
    if interrupted:
        reclaimed = claim.model_copy(update={"attempt": 2})
        await store.close_for_job(scope, allocation.allocation_id, reclaimed)
        remaining = await store.remaining(scope)
        assert remaining.available.total_model_requests == 23
        assert remaining.usage.active_seconds == 180
    with pytest.raises(SessionError, match="WORKFLOW_LEASE_LOST"), execution_fence(fence):
        async with transactions(actor) as transaction:
            await transaction.commit()
    with pytest.raises(SessionError, match="WORKFLOW_LEASE_LOST"):
        await store.settle_for_job(scope, receipt, ModelUsage(input_tokens=20, output_tokens=10))
    with pytest.raises(SessionError, match="WORKFLOW_LEASE_LOST"):
        await store.reserve_for_job(
            scope,
            allocation.allocation_id,
            job_claim_token=claim,
            reservation=UsageReservation(kind="INTERVAL", allocation_id=allocation.allocation_id),
        )
    assert (await store.remaining(scope)).usage.total_model_requests == 1


async def interval(
    store: PostgreSQLRunBudget, scope: RunScope, lease: RunLease, allocation_id: UUID | None = None
) -> BudgetReceipt:
    return await store.reserve(
        scope, UsageReservation(kind="INTERVAL", allocation_id=allocation_id), lease=lease
    )


@pytest.mark.asyncio
async def test_handoff_uses_interval_with_a_renewable_lease(journal: Journal) -> None:
    engine, sessions, actor, _, scope, lease, _, _ = journal
    store = PostgreSQLRunBudget(sessions, actor)
    active = await interval(store, scope, lease)
    interval_id = active.reservation.operation_id
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE orchestration_runtime_states "
                "SET lease_until=clock_timestamp()+interval '20 seconds' "
                "WHERE organization_id=:org AND orchestration_run_id=:run"
            ),
            {"org": scope.organization_id, "run": scope.orchestration_run_id},
        )
    tool = await store.reserve(
        scope, UsageReservation(kind="TOOL", interval_id=interval_id), lease=lease
    )
    handoff = await store.reserve(
        scope, UsageReservation(kind="HANDOFF", interval_id=interval_id), lease=lease
    )
    recovered = await store.recover_tool(
        scope,
        handoff.reservation.operation_id,
        lease=lease,
        interval_id=interval_id,
        allocation_id=None,
    )
    assert 0 < tool.seconds_remaining <= 20
    assert 90 < recovered.seconds_remaining <= handoff.seconds_remaining <= 180


@pytest.mark.asyncio
async def test_inline_child_available_uses_leased_allocation_balance(journal: Journal) -> None:
    _, sessions, actor, _, scope, lease, _, _ = journal
    store = PostgreSQLRunBudget(sessions, actor)
    allocation_id = uuid4()
    await store.allocate_child(
        scope,
        ChildAllocation(
            allocation_id=allocation_id,
            allowance=ToolLoopUsage(
                total_model_requests=2, total_tool_calls=4, segments=1, active_seconds=180
            ),
        ),
        lease=lease,
    )
    active = await interval(store, scope, lease, allocation_id)
    interval_id = active.reservation.operation_id
    model = await store.reserve(
        scope,
        UsageReservation(kind="MODEL", allocation_id=allocation_id, interval_id=interval_id),
        lease=lease,
    )
    tool = await store.reserve(
        scope,
        UsageReservation(kind="TOOL", allocation_id=allocation_id, interval_id=interval_id),
        lease=lease,
    )
    await store.settle(scope, tool, None)

    from app.modules.assistant.adapters.session_usage_repository import (
        PostgreSQLUsageTransactionFactory,
    )
    from app.modules.assistant.application.session_usage_service import RunUsageService

    current = session_scope(scope)
    async with PostgreSQLUsageTransactionFactory(sessions)(actor) as tx:
        repo = tx.repository
        full = await repo.usage_entries(current)
        subset = await repo.allocation_entries(current, (allocation_id,), include=(interval_id,))
        assert len(subset) < len(full)
        assert {e.operation_id for e in subset} == {
            allocation_id,
            interval_id,
            model.reservation.operation_id,
            tool.reservation.operation_id,
        }
        assert RunUsageService._child_available(  # pyright: ignore[reportPrivateUsage]
            full, allocation_id
        ) == RunUsageService._child_available(subset, allocation_id)  # pyright: ignore[reportPrivateUsage]
        for other in (
            replace(current, organization_id=uuid4()),
            replace(current, orchestration_run_id=uuid4()),
        ):
            assert not await repo.allocation_entries(
                other, (allocation_id,), include=(interval_id,)
            )

    assert await store.child_available(
        scope, lease=lease, allocation_id=allocation_id, interval_id=interval_id
    ) == ToolLoopUsage(total_model_requests=1, total_tool_calls=3)

    with pytest.raises(SessionError, match="LEASE_LOST"):
        await store.child_available(
            scope,
            lease=lease.model_copy(update={"fencing_token": lease.fencing_token + 1}),
            allocation_id=allocation_id,
            interval_id=interval_id,
        )

    await store.settle(scope, model, None)
    await store.settle(scope, active, None)
    with pytest.raises(SessionError, match="ACTIVE_INTERVAL_INVALID"):
        await store.child_available(
            scope, lease=lease, allocation_id=allocation_id, interval_id=interval_id
        )


@pytest.mark.asyncio
async def test_specialist_tool_budget_replay_cannot_repeat_tool(journal: Journal) -> None:
    _, sessions, actor, _, scope, lease, _, _ = journal
    store = PostgreSQLRunBudget(sessions, actor)
    allocation_id = uuid4()
    await store.allocate_child(
        scope,
        ChildAllocation(
            allocation_id=allocation_id,
            allowance=ToolLoopUsage(total_tool_calls=2, segments=1, active_seconds=180),
        ),
        lease=lease,
    )
    active = await interval(store, scope, lease, allocation_id)
    actor_ref = ActorReference(
        organization_id=actor.organization_id, membership_id=actor.membership_id
    )
    binding = CandidateBudget(scope, lease, store, active.reservation.operation_id, allocation_id)
    operation_id = uuid5(allocation_id, "test-specialist-tool")

    with candidate_budget(binding):
        async with specialist_tool_budget(actor_ref, operation_id=operation_id):
            with pytest.raises(BudgetError, match="TOOL_ATTEMPT_ALREADY_RESERVED"):
                async with specialist_tool_budget(actor_ref, operation_id=operation_id):
                    pytest.fail("The replay dispatched the tool again")

    assert (await store.remaining(scope)).usage.total_tool_calls == 1
    await store.settle(scope, active, None)


@pytest.mark.asyncio
@pytest.mark.parametrize(("kind", "limit"), [("MODEL", 8), ("TOOL", 12), ("HANDOFF", 6)])
async def test_counter_denied_before_backend(
    journal: Journal, kind: Literal["MODEL", "TOOL", "HANDOFF"], limit: int
):
    _, sessions, actor, _, scope, lease, _, _ = journal
    store = PostgreSQLRunBudget(sessions, actor)
    active = await interval(store, scope, lease)
    request = UsageReservation(
        kind=kind,
        interval_id=active.reservation.operation_id,
        input_tokens=1 if kind == "MODEL" else 0,
        output_tokens=1 if kind == "MODEL" else 0,
    )
    for _ in range(limit):
        await store.reserve(
            scope, request.model_copy(update={"operation_id": uuid4()}), lease=lease
        )
    with pytest.raises(LedgerBudgetExhausted, match="BUDGET_EXHAUSTED") as denied:
        await store.reserve(
            scope, request.model_copy(update={"operation_id": uuid4()}), lease=lease
        )
    stop = denied.value.budget_stop
    assert (
        stop
        and stop.code
        == {
            "MODEL": "LEDGER_ROOT_MODEL_REQUESTS",
            "TOOL": "LEDGER_TOTAL_TOOL_CALLS",
            "HANDOFF": "LEDGER_HANDOFFS",
        }[kind]
    )
    assert (stop.limit, stop.used, stop.requested, stop.remaining) == (limit, limit, 1, 0)
    resumed = await PostgreSQLRunBudget(sessions, actor).remaining(scope)
    assert resumed.usage == (await store.remaining(scope)).usage


@pytest.mark.asyncio
async def test_segment_five_denied_and_waits_stop_clock(journal: Journal):
    engine, sessions, actor, _, scope, lease, _, _ = journal
    store = PostgreSQLRunBudget(sessions, actor)
    for _ in range(4):
        receipt = await interval(store, scope, lease)
        await store.settle(scope, receipt, None)
    before = (await store.remaining(scope)).usage
    await asyncio.sleep(0.02)
    assert (await store.remaining(scope)).usage == before
    assert before.segments == 4 and before.active_seconds < 5
    with pytest.raises(SessionError, match="BUDGET_EXHAUSTED"):
        await interval(store, scope, lease)
    async with engine.connect() as conn:
        assert (
            await conn.scalar(
                text("SELECT count(*) FROM orchestration_usage WHERE organization_id=:org"),
                {"org": scope.organization_id},
            )
            == 5
        )


@pytest.mark.asyncio
async def test_settlement_reads_only_target_and_pending_members(journal: Journal) -> None:
    from app.modules.assistant.adapters.session_usage_repository import (
        PostgreSQLUsageTransactionFactory,
    )

    _, sessions, actor, _, scope, lease, _, _ = journal
    store = PostgreSQLRunBudget(sessions, actor)
    active = await interval(store, scope, lease)
    interval_id = active.reservation.operation_id
    first, second = [
        await store.reserve(
            scope, UsageReservation(kind="MODEL", interval_id=interval_id), lease=lease
        )
        for _ in range(2)
    ]
    await store.settle(scope, first, ModelUsage(input_tokens=9, output_tokens=3))
    target = first.reservation.operation_id
    current = session_scope(scope)
    async with PostgreSQLUsageTransactionFactory(sessions)(actor) as tx:
        repo = tx.repository
        full = {entry.operation_id: entry for entry in await repo.usage_entries(current)}
        settled = full[target].settled
        assert full[target].closed and settled is not None
        assert settled["input_tokens"] == 9
        assert await repo.usage_entries(current, settling=target) == (full[target],)
        members = await repo.usage_entries(current, settling=interval_id)
        assert {e.operation_id for e in members} == {interval_id, second.reservation.operation_id}
        for other in (
            replace(current, organization_id=uuid4()),
            replace(current, orchestration_run_id=uuid4()),
        ):
            assert not await repo.usage_entries(other, settling=target)
            with pytest.raises(SessionError, match="BUDGET_OPERATION_NOT_FOUND"):
                await repo.settle_usage(other, full[target])
    with pytest.raises(SessionError, match="INTERVAL_OPERATIONS_PENDING"):
        await store.settle(scope, active, None)
    await store.settle(scope, second, None)
    await store.settle(scope, active, None)
    await store.settle(scope, active, None)


@pytest.mark.asyncio
async def test_concurrent_model_reservations_and_token_settlement_replay(journal: Journal):
    _, sessions, actor, _, scope, lease, _, _ = journal
    store = PostgreSQLRunBudget(sessions, actor)
    active = await interval(store, scope, lease)
    requests = [
        UsageReservation(
            kind="MODEL",
            interval_id=active.reservation.operation_id,
        )
        for _ in range(4)
    ]
    results = await asyncio.gather(
        *(store.reserve(scope, r, lease=lease) for r in requests), return_exceptions=True
    )
    receipts = [r for r in results if not isinstance(r, BaseException)]
    assert len(receipts) == 4
    persisted = (await store.remaining(scope)).usage
    assert (persisted.input_tokens, persisted.output_tokens) == (0, 0)
    receipt = receipts[0]
    replay = await store.reserve(scope, receipt.reservation, lease=lease)
    assert replay.replayed
    assert (await store.remaining(scope)).usage == persisted
    actual = ModelUsage(input_tokens=60000, output_tokens=9000)
    await store.settle(scope, receipt, actual)
    await store.settle(scope, receipt, actual)
    usage = (await store.remaining(scope)).usage
    assert (usage.input_tokens, usage.output_tokens) == (60000, 9000)
    with pytest.raises(SessionError, match="SETTLEMENT_CONFLICT"):
        await store.settle(scope, receipt, ModelUsage(input_tokens=1, output_tokens=1))


@pytest.mark.asyncio
async def test_child_pool_conservation_and_aggregate_request_25(journal: Journal):
    _, sessions, actor, _, scope, lease, _, _ = journal
    store = PostgreSQLRunBudget(sessions, actor)
    allocation = ChildAllocation(
        allocation_id=uuid4(),
        allowance=ToolLoopUsage(
            total_model_requests=24,
            input_tokens=24000,
            output_tokens=4000,
            segments=1,
            active_seconds=180,
        ),
    )
    await store.allocate_child(scope, allocation, lease=lease)
    remaining = await store.remaining(scope)
    assert remaining.available.total_model_requests == 0
    assert not remaining.input_tokens_limited
    assert remaining.available.root_model_requests == 0
    assert remaining.usage.total_model_requests == 0
    with pytest.raises(SessionError, match="BUDGET_EXHAUSTED"):
        await store.allocate_child(
            scope, allocation.model_copy(update={"allocation_id": uuid4()}), lease=lease
        )
    active = await interval(store, scope, lease, allocation.allocation_id)
    for _ in range(24):
        receipt = await store.reserve(
            scope,
            UsageReservation(
                kind="MODEL",
                allocation_id=allocation.allocation_id,
                interval_id=active.reservation.operation_id,
                input_tokens=1,
                output_tokens=1,
            ),
            lease=lease,
        )
        await store.settle(scope, receipt, ModelUsage(input_tokens=60000, output_tokens=9000))
    with pytest.raises(LedgerBudgetExhausted, match="BUDGET_EXHAUSTED") as denied:
        await store.reserve(
            scope,
            UsageReservation(
                kind="MODEL",
                allocation_id=allocation.allocation_id,
                interval_id=active.reservation.operation_id,
                input_tokens=1,
                output_tokens=1,
            ),
            lease=lease,
        )
    stop = denied.value.budget_stop
    assert stop and stop.code == "LEDGER_TOTAL_MODEL_REQUESTS" and stop.ledger_scope == "CHILD"
    assert (stop.limit, stop.used, stop.remaining, stop.requested) == (24, 24, 0, 1)
    await store.settle(scope, active, None)
    await store.close_child(scope, allocation.allocation_id, lease=lease)
    remaining = await store.remaining(scope)
    assert remaining.usage.total_model_requests == 24
    assert (remaining.usage.input_tokens, remaining.usage.output_tokens) == (1440000, 216000)
    assert await store.allocate_child(scope, allocation, lease=lease) == allocation
    with pytest.raises(SessionError, match="ALLOCATION_CLOSED"):
        await interval(store, scope, lease, allocation.allocation_id)


@pytest.mark.asyncio
async def test_expired_interval_and_stale_worker_cannot_reserve_or_settle(journal: Journal):
    engine, sessions, actor, recorder, scope, lease, _, job_id = journal
    store = PostgreSQLRunBudget(sessions, actor)
    active = await interval(store, scope, lease)
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE orchestration_usage SET started_at=clock_timestamp()-interval '181 "
                "seconds' WHERE operation_id=:id"
            ),
            {"id": active.reservation.operation_id},
        )
    with pytest.raises(BudgetError, match="ACTIVE_INTERVAL_EXPIRED") as expired:
        await store.reserve(
            scope,
            UsageReservation(kind="TOOL", interval_id=active.reservation.operation_id),
            lease=lease,
        )
    stop = expired.value.budget_stop
    assert stop and stop.code == "LEDGER_INTERVAL_MS" and stop.ledger_scope == "RUN"
    assert stop.limit == 180000 and stop.remaining == 0
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE orchestration_runtime_states SET lease_until=clock_timestamp()-interval"
                " '1 second' WHERE organization_id=:org AND orchestration_run_id=:run"
            ),
            {"org": scope.organization_id, "run": scope.orchestration_run_id},
        )
    fresh = await recorder.claim(scope, job_id=job_id, worker_id="worker-b", lease_seconds=60)
    assert fresh.fencing_token > lease.fencing_token
    for operation in (
        store.reserve(scope, UsageReservation(kind="INTERVAL"), lease=lease),
        store.settle(scope, active, None),
    ):
        with pytest.raises(SessionError, match="LEASE_LOST"):
            await operation
    replay = await store.reserve(scope, active.reservation, lease=fresh)
    await store.settle(scope, replay, None)  # lost worker's clock cannot refund its reservation
    assert (await store.remaining(scope)).usage.active_seconds == 180


@pytest.mark.asyncio
async def test_cross_tenant_and_rls(journal: Journal):
    _, sessions, actor, _, scope, _, _, _ = journal
    store = PostgreSQLRunBudget(sessions, actor)
    foreign = scope.model_copy(update={"organization_id": uuid4()})
    with pytest.raises(SessionError, match="SESSION_NOT_FOUND"):
        await store.remaining(foreign)
    async with sessions() as session:
        await session.execute(text("SET LOCAL ROLE app_runtime"))
        await session.execute(
            text(
                "SELECT set_config('app.organization_id', :org, true), "
                "set_config('app.membership_id', :member, true)"
            ),
            {"org": str(uuid4()), "member": str(actor.membership_id)},
        )
        assert list((await session.execute(text("SELECT * FROM orchestration_usage"))).all()) == []


@pytest.mark.asyncio
async def test_retry_repair_bounds_and_clock_cannot_close_pending(journal: Journal) -> None:
    _, sessions, actor, _, scope, lease, _, _ = journal
    store = PostgreSQLRunBudget(sessions, actor)
    active = await interval(store, scope, lease)
    base = UsageReservation(
        kind="MODEL", interval_id=active.reservation.operation_id, input_tokens=20, output_tokens=10
    )
    receipt = await store.reserve(scope, base, lease=lease)
    with pytest.raises(SessionError, match="INTERVAL_OPERATIONS_PENDING"):
        await store.settle(scope, active, None)
    await store.settle(scope, receipt, None)
    retry = await store.reserve(
        scope,
        base.model_copy(update={"operation_id": uuid4(), "retry_of": base.operation_id}),
        lease=lease,
    )
    await store.settle(scope, retry, None)
    with pytest.raises(SessionError, match="BUDGET_ATTEMPT_EXHAUSTED"):
        await store.reserve(
            scope,
            base.model_copy(update={"operation_id": uuid4(), "retry_of": base.operation_id}),
            lease=lease,
        )
    with pytest.raises(SessionError, match="BUDGET_ATTEMPT_EXHAUSTED"):
        await store.reserve(
            scope,
            base.model_copy(
                update={"operation_id": uuid4(), "retry_of": retry.reservation.operation_id}
            ),
            lease=lease,
        )
    repair = await store.reserve(
        scope,
        base.model_copy(update={"operation_id": uuid4(), "repair_of": base.operation_id}),
        lease=lease,
    )
    await store.settle(scope, repair, None)
    with pytest.raises(SessionError, match="BUDGET_ATTEMPT_EXHAUSTED"):
        await store.reserve(
            scope,
            base.model_copy(update={"operation_id": uuid4(), "repair_of": base.operation_id}),
            lease=lease,
        )
    assert (await store.remaining(scope)).usage.input_tokens == 60
    await store.settle(scope, active, None)


@pytest.mark.asyncio
async def test_full_active_budget_and_child_resume_identity(journal: Journal) -> None:
    engine, sessions, actor, recorder, scope, lease, _, job_id = journal
    store = PostgreSQLRunBudget(sessions, actor)
    allocation = ChildAllocation(
        allocation_id=uuid4(),
        allowance=ToolLoopUsage(
            total_model_requests=2,
            input_tokens=100,
            output_tokens=100,
            segments=2,
            active_seconds=360,
        ),
    )
    await store.allocate_child(scope, allocation, lease=lease)
    first = await interval(store, scope, lease, allocation.allocation_id)
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE orchestration_runtime_states SET lease_until=clock_timestamp()-interval"
                " '1 second' WHERE organization_id=:org"
            ),
            {"org": scope.organization_id},
        )
    fresh = await recorder.claim(scope, job_id=job_id, worker_id="resume", lease_seconds=60)
    await store.allocate_child(scope, allocation, lease=fresh)
    resumed = await interval(store, scope, fresh, allocation.allocation_id)
    assert resumed.reservation.allocation_id == first.reservation.allocation_id
    # Four executing worker intervals, including crashed ones, exhaust 720s.
    await interval(store, scope, fresh)
    await interval(store, scope, fresh)
    assert (await store.remaining(scope)).usage.active_seconds == 720
    with pytest.raises(SessionError, match="BUDGET_EXHAUSTED"):
        await interval(store, scope, fresh)


@pytest.mark.asyncio
async def test_inline_child_recovery_conserves_an_unsettled_model_charge(journal: Journal) -> None:
    from app.modules.assistant.adapters.transaction import PostgreSQLAssistantTransactionFactory
    from app.modules.assistant.domain.models import AgentHandoffRecord, AgentRun
    from app.modules.retrieval.domain.state import HARD_CAPS
    from work_management_ai.runtime.session_log import EventDraft, InvocationDescriptor

    engine, sessions, actor, recorder, scope, lease, _, job_id = journal
    store = PostgreSQLRunBudget(sessions, actor)
    invocation_id = uuid4()
    arguments = await recorder.put_payload(
        scope,
        {"agent_id": "retrieve"},
        classification="RAW_CONTEXT",
        kind="TOOL_ARGUMENTS",
        lease=lease,
    )
    await recorder.append(
        scope,
        EventDraft(
            event_id=uuid4(),
            kind="tool.requested",
            invocation=InvocationDescriptor(
                invocation_id=invocation_id,
                call_id="retrieve-child",
                tool_reference="delegate_agent@2",
                tool_version="2.0.0",
                arguments_fingerprint=arguments.fingerprint,
            ),
            payload_ref=arguments,
        ),
        expected_sequence=0,
        lease=lease,
    )
    receipt = await recorder.get_invocation(scope, invocation_id)
    assert receipt is not None and await recorder.start_invocation(scope, receipt, lease=lease)
    allocation = ChildAllocation(
        allocation_id=UUID(
            bytes=sha256(f"retrieve-child-budget:{invocation_id}".encode()).digest()[:16]
        ),
        allowance=ToolLoopUsage(total_model_requests=2, segments=1, active_seconds=180),
    )
    await store.allocate_child(scope, allocation, lease=lease)
    child_interval = UsageReservation(
        operation_id=uuid5(allocation.allocation_id, "interval"),
        kind="INTERVAL",
        allocation_id=allocation.allocation_id,
    )
    await store.reserve(scope, child_interval, lease=lease)
    abandoned = UsageReservation(
        kind="MODEL",
        interval_id=child_interval.operation_id,
        allocation_id=allocation.allocation_id,
    )
    await store.reserve(scope, abandoned, lease=lease)
    assert await store.resume_inline_child(scope, child_interval, lease=lease) is None

    async with PostgreSQLAssistantTransactionFactory(sessions)(actor) as tx:
        parent = AgentRun.create(
            organization_id=scope.organization_id,
            orchestration_run_id=scope.orchestration_run_id,
            agent_id="orchestrator",
            agent_version="2.0.0",
            manifest_fingerprint="a" * 64,
            capability="orchestration.delegate",
            typed_input={},
            budget={},
        ).mark_running()
        handoff = AgentHandoffRecord(
            id=uuid4(),
            organization_id=scope.organization_id,
            orchestration_run_id=scope.orchestration_run_id,
            parent_agent_run_id=parent.id,
            target_agent_id="retrieve",
            target_agent_version="1.2.0",
            capability="orchestration.goal",
            objective="Research public guidance",
            typed_input={"source_turn_ref": str(scope.turn_id)},
            context_references=(),
            budget={},
            step_id=f"delegate:{invocation_id}",
            idempotency_key=f"goal-delegate:{invocation_id}",
            dedupe_key=f"goal-delegate:{invocation_id}",
        )
        child = AgentRun.create(
            organization_id=scope.organization_id,
            orchestration_run_id=scope.orchestration_run_id,
            parent_agent_run_id=parent.id,
            inbound_handoff_id=handoff.id,
            agent_id="retrieve",
            agent_version="1.2.0",
            manifest_fingerprint="b" * 64,
            capability="orchestration.goal",
            typed_input=handoff.typed_input,
            budget={},
        ).mark_running()
        await tx.repository.append_agent_run(run=parent)
        await tx.repository.append_handoff(handoff=handoff)
        await tx.repository.append_agent_run(run=child)
        await tx.commit()
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE orchestration_runtime_states SET lease_until=clock_timestamp()-interval"
                " '1 second' WHERE organization_id=:org"
            ),
            {"org": scope.organization_id},
        )
        await conn.execute(
            text(
                "UPDATE assistant_jobs SET status='RUNNING', locked_by='resume', attempt_count=2, "
                "lease_until=clock_timestamp()+interval '120 seconds' WHERE id=:job"
            ),
            {"job": job_id},
        )
        await conn.execute(
            text("""INSERT INTO retrieval_run_budgets (
                organization_id, agent_run_id, orchestration_run_id, owner_membership_id,
                job_id, worker_id, job_attempt, fencing_token, scope, caps, reserved,
                started_at, deadline, expires_at
            ) VALUES (
                :org, :child, :run, :member, :job, 'worker-a', 1, :fence,
                '{}', CAST(:caps AS jsonb), CAST(:reserved AS jsonb),
                now(), now()+interval '40 seconds', now()+interval '30 days'
            )"""),
            {
                "org": scope.organization_id,
                "child": child.id,
                "run": scope.orchestration_run_id,
                "member": scope.membership_id,
                "job": job_id,
                "fence": uuid4(),
                "caps": json.dumps(HARD_CAPS),
                "reserved": json.dumps(dict.fromkeys(HARD_CAPS, 0)),
            },
        )
    fresh = await recorder.claim(
        scope, job_id=job_id, worker_id="resume", lease_seconds=60, job_attempt=2
    )
    reopened = await store.resume_inline_child(scope, child_interval, lease=fresh)
    assert reopened is not None and reopened.replayed
    assert reopened.reservation == child_interval
    assert (await store.remaining(scope)).usage.total_model_requests == 1
    assert (await store.remaining(scope)).usage.segments == 1
    assert (await store.reserve(scope, abandoned, lease=fresh)).replayed

    last = abandoned.model_copy(update={"operation_id": uuid4()})
    final_attempt = await store.reserve(scope, last, lease=fresh)
    with pytest.raises(SessionError, match="BUDGET_EXHAUSTED"):
        await store.reserve(scope, last.model_copy(update={"operation_id": uuid4()}), lease=fresh)
    await store.settle(scope, final_attempt, None)
    await store.settle(scope, reopened, None)
    await store.close_child(scope, allocation.allocation_id, lease=fresh)


@pytest.mark.asyncio
async def test_effect_fence_lives_in_same_transaction_as_write(journal: Journal) -> None:
    from app.modules.assistant.adapters.session_usage_repository import (
        PostgreSQLUsageTransactionFactory,
    )
    from app.modules.assistant.adapters.tool_loop_recorder import session_lease, session_scope
    from app.modules.assistant.application.session_usage_service import RunUsageService

    engine, sessions, actor, recorder, scope, lease, _, job_id = journal
    store = PostgreSQLRunBudget(sessions, actor)
    active = await interval(store, scope, lease)
    tool = await store.reserve(
        scope,
        UsageReservation(kind="TOOL", interval_id=active.reservation.operation_id),
        lease=lease,
    )
    factory = PostgreSQLUsageTransactionFactory(sessions)
    async with factory(actor) as tx:
        await RunUsageService.guard_effect(
            tx.repository, session_scope(scope), session_lease(lease), tool.reservation.operation_id
        )
        # Operational synthetic write, not an approval bypass/business mutation.
        await tx.repository.session.execute(
            text(
                "UPDATE assistant_jobs SET attempt_count=attempt_count+1 WHERE "
                "organization_id=:org AND id=:id"
            ),
            {"org": scope.organization_id, "id": job_id},
        )
        await tx.commit()
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE orchestration_runtime_states SET lease_until=clock_timestamp()-interval"
                " '1 second' WHERE organization_id=:org"
            ),
            {"org": scope.organization_id},
        )
    await recorder.claim(scope, job_id=job_id, worker_id="takeover", lease_seconds=60)
    with pytest.raises(SessionError, match="LEASE_LOST"):
        async with factory(actor) as tx:
            await RunUsageService.guard_effect(
                tx.repository,
                session_scope(scope),
                session_lease(lease),
                tool.reservation.operation_id,
            )
            await tx.repository.session.execute(
                text(
                    "UPDATE assistant_jobs SET attempt_count=attempt_count+1 WHERE "
                    "organization_id=:org AND id=:id"
                ),
                {"org": scope.organization_id, "id": job_id},
            )
            await tx.commit()
    async with engine.connect() as conn:
        assert (
            await conn.scalar(
                text("SELECT attempt_count FROM assistant_jobs WHERE id=:id"), {"id": job_id}
            )
            == 1
        )


@pytest.mark.asyncio
async def test_recording_boundary_charges_tool_and_handoff_once(journal: Journal) -> None:
    from work_management_ai.runtime.run_budget import CandidateBudget, candidate_budget
    from work_management_ai.runtime.session_log import EventDraft, InvocationDescriptor

    _, sessions, actor, recorder, scope, lease, _, _ = journal
    store = PostgreSQLRunBudget(sessions, actor)
    active = await interval(store, scope, lease)
    payload = await recorder.put_payload(
        scope, {}, classification="RAW_CONTEXT", kind="TOOL_ARGUMENTS", lease=lease
    )
    descriptor = InvocationDescriptor(
        invocation_id=uuid4(),
        call_id="call-1",
        tool_reference="delegate_agent@1",
        tool_version="1.0.0",
        arguments_fingerprint=payload.fingerprint,
    )
    event = EventDraft(
        event_id=uuid4(), kind="tool.requested", invocation=descriptor, payload_ref=payload
    )
    context = CandidateBudget(
        scope=scope, lease=lease, store=store, interval_id=active.reservation.operation_id
    )
    with candidate_budget(context):
        await recorder.append(scope, event, expected_sequence=0, lease=lease)
        await recorder.append(scope, event, expected_sequence=0, lease=lease)
    usage = (await store.remaining(scope)).usage
    assert usage.total_tool_calls == usage.handoffs == 1


@pytest.mark.asyncio
async def test_real_budget_wrapper_denies_ninth_provider_call(journal: Journal) -> None:
    from pydantic import BaseModel

    from work_management_ai.model_gateway.mock import MockModelGateway
    from work_management_ai.model_gateway.tool_contracts import ToolItem, ToolModelRequest
    from work_management_ai.runtime.run_budget import (
        BudgetedToolLoopGateway,
        CandidateBudget,
        candidate_budget,
    )

    class Answer(BaseModel):
        text: str

    _, sessions, actor, _, scope, lease, _, _ = journal
    store = PostgreSQLRunBudget(sessions, actor)
    active = await interval(store, scope, lease)
    provider = MockModelGateway(
        fixtures={"p": {"final": {"text": "ok"}}},
        usage_fixtures={"p": ModelUsage(input_tokens=10, output_tokens=1)},
    )
    gateway = BudgetedToolLoopGateway(provider, native=provider)
    request = ToolModelRequest(
        invocation_key="p",
        items=(ToolItem(kind="message", role="user", content="hi"),),
        tools=(),
        response_schema=Answer,
        max_output_tokens=100,
    )
    context = CandidateBudget(
        scope=scope, lease=lease, store=store, interval_id=active.reservation.operation_id
    )
    with candidate_budget(context):
        for _ in range(8):
            await gateway.generate_step(request)
        with pytest.raises(SessionError, match="BUDGET_EXHAUSTED"):
            await gateway.generate_step(request)
    assert len(provider.step_requests) == 8


@pytest.mark.asyncio
async def test_usage_identity_and_settlement_are_immutable(journal: Journal) -> None:
    from sqlalchemy.exc import DBAPIError

    from app.modules.assistant.adapters.transaction import PostgreSQLAssistantTransactionFactory

    _, sessions, actor, _, scope, lease, _, _ = journal
    store = PostgreSQLRunBudget(sessions, actor)
    active = await interval(store, scope, lease)
    await store.settle(scope, active, None)
    async with PostgreSQLAssistantTransactionFactory(sessions)(actor) as tx:
        role = (
            await tx.session.execute(
                text("SELECT current_user,rolbypassrls FROM pg_roles WHERE rolname=current_user")
            )
        ).one()
        assert role == ("app_runtime", False)
        for sql in (
            "DELETE FROM orchestration_usage",
            "UPDATE orchestration_usage SET amount='{}'::jsonb",
            "UPDATE orchestration_usage SET closed=false",
            "UPDATE orchestration_usage SET settled='{}'::jsonb",
        ):
            with pytest.raises(DBAPIError):
                async with tx.session.begin_nested():
                    await tx.session.execute(text(sql))


@pytest.mark.asyncio
async def test_expiry_before_commit_rolls_back_effect(journal: Journal) -> None:
    from app.modules.assistant.adapters.session_usage_repository import PostgreSQLUsageRepository
    from app.modules.assistant.adapters.tool_loop_recorder import session_lease, session_scope
    from app.modules.assistant.application.session_usage_service import RunUsageService

    engine, sessions, actor, _, scope, lease, _, job_id = journal
    store = PostgreSQLRunBudget(sessions, actor)
    active = await interval(store, scope, lease)
    tool = await store.reserve(
        scope,
        UsageReservation(kind="TOOL", interval_id=active.reservation.operation_id),
        lease=lease,
    )
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE orchestration_runtime_states "
                "SET lease_until=clock_timestamp()+interval '150 milliseconds' "
                "WHERE organization_id=:org"
            ),
            {"org": scope.organization_id},
        )
    with pytest.raises(SessionError, match="LEASE_LOST"):
        async with store.service.effect_transaction(
            session_scope(scope), session_lease(lease), tool.reservation.operation_id
        ) as repo:
            assert isinstance(repo, PostgreSQLUsageRepository)
            await RunUsageService.guard_effect(
                repo, session_scope(scope), session_lease(lease), tool.reservation.operation_id
            )
            await repo.session.execute(
                text("UPDATE assistant_jobs SET attempt_count=1 WHERE id=:id"), {"id": job_id}
            )
            await asyncio.sleep(0.2)
    async with engine.connect() as conn:
        assert (
            await conn.scalar(
                text("SELECT attempt_count FROM assistant_jobs WHERE id=:id"), {"id": job_id}
            )
            == 0
        )


@pytest.mark.asyncio
async def test_preledger_run_cannot_silently_reset_budget(journal: Journal) -> None:
    engine, sessions, actor, recorder, scope, lease, checkpoint, _ = journal
    async with engine.begin() as conn:
        await conn.execute(
            text("DELETE FROM orchestration_usage WHERE organization_id=:org"),
            {"org": scope.organization_id},
        )
    await recorder.initialize(scope, checkpoint)
    store = PostgreSQLRunBudget(sessions, actor)
    with pytest.raises(SessionError, match="BUDGET_NOT_INITIALIZED"):
        await interval(store, scope, lease)


@pytest.mark.asyncio
async def test_usage_foreign_parent_fk_even_without_rls(
    journal: Journal, foreign_journal: Journal
) -> None:
    """A real foreign allocation cannot bind to this run, even for a DB owner."""
    from sqlalchemy.exc import DBAPIError

    engine, sessions, actor, _, scope, lease, _, _ = journal
    _, other_sessions, other_actor, _, other_scope, other_lease, _, _ = foreign_journal
    assert scope.organization_id != other_scope.organization_id
    foreign_id = uuid4()
    await PostgreSQLRunBudget(other_sessions, other_actor).allocate_child(
        other_scope,
        ChildAllocation(allocation_id=foreign_id, allowance=ToolLoopUsage(total_model_requests=1)),
        lease=other_lease,
    )
    store = PostgreSQLRunBudget(sessions, actor)
    active = await interval(store, scope, lease)
    with pytest.raises(DBAPIError):
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO orchestration_usage "
                    "(organization_id,orchestration_run_id,operation_id,kind,amount,fingerprint,"
                    "fence,started_at,allocation_id,interval_id,closed) "
                    "SELECT organization_id,orchestration_run_id,:op,'TOOL',amount,fingerprint,"
                    "fence,started_at,:foreign,:active,false FROM orchestration_usage "
                    "WHERE organization_id=:org AND operation_id=:active"
                ),
                {
                    "op": uuid4(),
                    "foreign": foreign_id,
                    "active": active.reservation.operation_id,
                    "org": scope.organization_id,
                },
            )


@pytest.mark.asyncio
async def test_root_interval_keeps_original_deadline_across_renewable_leases(journal: Journal):
    from app.modules.assistant.domain.session_usage import assistant_job_interval

    engine, sessions, actor, _, scope, lease, _, job_id = journal
    store = PostgreSQLRunBudget(sessions, actor)
    request = UsageReservation(kind="INTERVAL", operation_id=assistant_job_interval(job_id))
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE orchestration_runtime_states SET lease_until=clock_timestamp()+interval "
                "'20 seconds' WHERE organization_id=:org AND orchestration_run_id=:run"
            ),
            {"org": scope.organization_id, "run": scope.orchestration_run_id},
        )
    first = await store.reserve(scope, request, lease=lease)
    assert 170 < first.seconds_remaining <= 180
    # Simulate the database wall clock stepping back between claim and recovery.
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE orchestration_usage SET started_at=clock_timestamp()+interval "
                "'10 seconds' WHERE operation_id=:id"
            ),
            {"id": request.operation_id},
        )
    skewed = await store.reserve(scope, request, lease=lease)
    assert skewed.replayed and skewed.seconds_remaining == first.seconds_remaining
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE orchestration_usage SET started_at=clock_timestamp()-interval "
                "'120 seconds' WHERE operation_id=:id"
            ),
            {"id": request.operation_id},
        )
    resumed = await store.reserve(scope, request, lease=lease)
    assert resumed.replayed and 50 < resumed.seconds_remaining <= 60
    attempt = await store.reserve(
        scope, UsageReservation(kind="MODEL", interval_id=request.operation_id), lease=lease
    )
    assert 0 < attempt.seconds_remaining <= 20


@pytest.mark.asyncio
async def test_exclusive_inline_work_grant_conserves_held_and_spent_slots(journal: Journal) -> None:
    _, sessions, actor, _, scope, lease, _, _ = journal
    store = PostgreSQLRunBudget(sessions, actor)
    root = await interval(store, scope, lease)
    handoff = await store.reserve(
        scope,
        UsageReservation(kind="HANDOFF", interval_id=root.reservation.operation_id),
        lease=lease,
    )
    await store.settle(scope, handoff, None)
    grants = [
        ChildAllocation(
            allocation_id=uuid4(),
            allowance=ToolLoopUsage(
                total_tool_calls=11, total_model_requests=5, segments=1, active_seconds=180
            ),
        )
        for _ in range(2)
    ]
    results = await asyncio.gather(
        *(store.allocate_child(scope, g, lease=lease) for g in grants), return_exceptions=True
    )
    assert sum(isinstance(res, LedgerBudgetExhausted) for res in results) == 1
    granted = next(res for res in results if isinstance(res, ChildAllocation))
    assert (await store.remaining(scope)).available.total_tool_calls == 0
    active = await interval(store, scope, lease, granted.allocation_id)
    for _ in range(9):
        receipt = await store.reserve(
            scope,
            UsageReservation(
                kind="TOOL",
                allocation_id=granted.allocation_id,
                interval_id=active.reservation.operation_id,
            ),
            lease=lease,
        )
        await store.settle(scope, receipt, None)
    reloaded = PostgreSQLRunBudget(sessions, actor)
    assert await reloaded.allocate_child(scope, granted, lease=lease) == granted
    await reloaded.settle(scope, active, None)
    await reloaded.close_child(scope, granted.allocation_id, lease=lease)
    balance = await store.remaining(scope)
    assert (balance.usage.total_tool_calls, balance.available.total_tool_calls) == (10, 2)
    await store.settle(scope, root, None)


@pytest.mark.asyncio
async def test_legacy_run_cannot_initialize_expanded_tool_pool(journal: Journal) -> None:
    from app.modules.assistant.adapters.session_repository import PostgreSQLSessionRepository
    from app.modules.assistant.domain.session_usage import limits_from_checkpoint

    _, sessions, actor, _, scope, _, checkpoint, _ = journal
    limits = limits_from_checkpoint(checkpoint.model_dump(mode="json"))
    limits["total_tool_calls"] = 24
    async with sessions() as session:
        repo = PostgreSQLSessionRepository(session)
        assert await repo.authorize(session_scope(scope), actor, lock=True)
        with pytest.raises(SessionError, match="DRIVER_PIN_MISMATCH"):
            await repo.initialize_budget(session_scope(scope), limits)
