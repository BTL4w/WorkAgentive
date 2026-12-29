"""Two Work requests share a PostgreSQL transaction. No provider or child is dispatched."""

import asyncio
import os
from datetime import UTC, datetime
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4, uuid5

import pytest
from sqlalchemy import text

from app.modules.assistant.adapters.session_usage import PostgreSQLRunBudget
from app.modules.assistant.adapters.session_usage_repository import PostgreSQLUsageRepository
from app.modules.assistant.domain.session import SessionError, SessionScope
from app.modules.assistant.domain.session_usage import UsageEntry, assistant_job_interval
from tests.test_orchestrator_session_log_integration import Journal
from tests.test_orchestrator_session_log_integration import journal as journal
from tests.test_orchestrator_tool_pipeline_integration import Policy
from work_management_ai.model_gateway.contracts import ModelUsage
from work_management_ai.model_gateway.tool_contracts import ToolCall, ToolSchema
from work_management_ai.runtime.agent_registry import AgentRegistry, RegisteredAgent
from work_management_ai.runtime.contracts import AgentId, ContextReference
from work_management_ai.runtime.delegation import DelegationAdapterV2, VerifiedDelegationReferences
from work_management_ai.runtime.delegation_budget import DelegationPair, GroupGrant
from work_management_ai.runtime.manifests import load_agent_manifest_resource
from work_management_ai.runtime.run_budget import (
    BudgetError,
    CandidateBudget,
    UsageReservation,
    candidate_budget,
)
from work_management_ai.runtime.session_history import ToolArgumentsPayload
from work_management_ai.runtime.session_log import SegmentJournal, SettledInvocation
from work_management_ai.runtime.tool_loop_contracts import AdmittedTool, RunLease, VersionPin
from work_management_ai.runtime.tool_pipeline import ToolPipeline, ToolPolicyError
from work_management_ai.tools.delegation.contracts import (
    DelegateAgentInputV2,
    DelegateAgentOutputV2,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.skipif(os.getenv("RUN_POSTGRES_INTEGRATION") != "1", reason="PostgreSQL opt-in"),
]


class Catalog:
    tool = AdmittedTool(
        schema=ToolSchema(
            reference="delegate_agent@2",
            description="Delegate",
            input_contract=DelegateAgentInputV2,
        ),
        input_contract=DelegateAgentInputV2,
        output_contract=DelegateAgentOutputV2,
        version="2.0.0",
        fingerprint="pin",
    )
    schemas = (tool.schema,)
    fingerprint = "catalog"

    def resolve(self, wire_name: str) -> AdmittedTool:
        assert wire_name == "delegate_agent"
        return self.tool

    def close(self) -> None:
        pass


class Pair:
    def __init__(self, j: Journal):
        _, self.sessions, self.actor, self.recorder, self.scope, self.lease, self.checkpoint, _ = j
        self.store = PostgreSQLRunBudget(self.sessions, self.actor)
        self.interval_id = assistant_job_interval(self.lease.job_id)
        self.policy = Policy()
        self.runner = AsyncMock()
        refs = tuple(
            ContextReference(
                reference_id=uuid4(),
                organization_id=self.scope.organization_id,
                resource_type="PROJECT",
                resource_id=uuid4(),
                version=1,
                observed_at=datetime.now(UTC),
            )
            for _ in range(2)
        )
        self.calls = tuple(
            ToolCall(
                name="delegate_agent",
                call_id=f"call-{index}",
                arguments=DelegateAgentInputV2(
                    agent_id=AgentId.WORK_INTELLIGENCE,
                    objective="Progress",
                    expected_result="Evidence",
                    context_ref_ids=(ref.reference_id,),
                ).model_dump(mode="json"),
            )
            for index, ref in enumerate(refs)
        )
        registry = Mock(spec=AgentRegistry)
        manifest = load_agent_manifest_resource(
            "work_management_ai.agents.work_intelligence", "agent.v1_7.yaml"
        )
        registry.resolve.return_value = RegisteredAgent(manifest=manifest, fingerprint="pin")
        adapter = DelegationAdapterV2(
            scope=self.scope,
            parent_agent_run_id=uuid4(),
            actor_role="MANAGER",
            locale="vi",
            timezone="UTC",
            agent_registry=registry,
            specialist_pins=(
                VersionPin(
                    reference=manifest.agent.id.value,
                    version=manifest.agent.version,
                    fingerprint="pin",
                ),
            ),
            runners={AgentId.WORK_INTELLIGENCE: self.runner},
            references=VerifiedDelegationReferences(
                scope=self.scope,
                exploration=refs,
                active_context=(),
                completed_specialists=(),
                recheck=AsyncMock(),
            ),
        )
        self.pipeline = ToolPipeline(
            parallel_pairs=frozenset({DelegationPair.WORK}),
            store=self.recorder,
            policy=self.policy,
            backends={"delegate_agent@2": adapter},
        )

    async def open(self) -> None:
        pin = VersionPin(reference="delegate_agent@2", version="2.0.0", fingerprint="pin")
        await self.recorder.checkpoint(
            self.scope,
            self.checkpoint.model_copy(update={"tool_versions": (pin,)}),
            lease=self.lease,
        )
        await self.store.reserve(
            self.scope,
            UsageReservation(kind="INTERVAL", operation_id=self.interval_id),
            lease=self.lease,
        )

    async def reserve(self, lease: RunLease | None = None) -> GroupGrant:
        current = lease or self.lease
        with candidate_budget(
            CandidateBudget(
                scope=self.scope,
                lease=current,
                interval_id=self.interval_id,
                store=PostgreSQLRunBudget(self.sessions, self.actor),
            )
        ):
            return await self.pipeline.reserve_delegations(
                self.scope,
                self.calls,
                admitted=Catalog(),
                lease=current,
                journal=SegmentJournal(self.recorder, self.scope),
            )


async def test_race_replay_and_reconcile(journal: Journal) -> None:
    pair = Pair(journal)
    await pair.open()
    store, scope, lease = pair.store, pair.scope, pair.lease
    grants = await asyncio.gather(pair.reserve(), pair.reserve())
    assert sorted(g.replayed for g in grants) == [False, True]
    grant = grants[0]
    assert grants[1].allocations == grant.allocations
    assert [a.allowance.total_model_requests for a in grant.allocations] == [7, 7]
    assert [a.allowance.total_tool_calls for a in grant.allocations] == [5, 5]
    rem = await store.remaining(scope)
    assert rem.available.total_tool_calls == 0 and rem.usage.handoffs == 2
    events = await pair.recorder.read(scope, after_sequence=0)
    assert len(events) == 2
    for index, event in enumerate(events):
        assert event.invocation and event.payload_ref and event.correlation_id == grant.group_id
        args = ToolArgumentsPayload.model_validate(
            await pair.recorder.get_payload(scope, event.payload_ref)
        )
        assert args.batch and args.batch.index == index and args.batch.id == grant.group_id
        assert args.batch.delegation and args.batch.delegation.size == 2
        assert args.batch.delegation.allocation_id == grant.allocations[index].allocation_id
        assert args.policy_version == "test-policy-1"
        assert event.invocation.arguments_fingerprint == event.payload_ref.fingerprint
    first, second = [e.invocation.invocation_id for e in events if e.invocation]

    async def reconcile() -> tuple[UUID, ...]:
        return await PostgreSQLRunBudget(pair.sessions, pair.actor).reconcile_group(
            scope, grant.group_id, lease=lease
        )

    assert await reconcile() == (first, second)
    a = await pair.recorder.get_invocation(scope, first)
    b = await pair.recorder.get_invocation(scope, second)
    assert a and b
    aid = grant.allocations[0].allocation_id
    child = UsageReservation(
        kind="INTERVAL", allocation_id=aid, operation_id=uuid5(aid, "interval")
    )
    with pytest.raises(SessionError, match="EFFECT_INVOCATION_INVALID"):
        await store.reserve(scope, child, lease=lease)
    with pytest.raises(SessionError, match="GROUP_RECONCILIATION_REQUIRED"):
        await store.close_child(scope, aid, lease=lease)
    assert await pair.recorder.start_invocation(scope, a, lease=lease)
    assert not await pair.recorder.start_invocation(scope, a, lease=lease)
    assert not (await store.reserve(scope, child, lease=lease)).replayed
    assert (await store.reserve(scope, child, lease=lease)).replayed
    attempt = await store.reserve(
        scope,
        UsageReservation(kind="MODEL", allocation_id=aid, interval_id=child.operation_id),
        lease=lease,
    )
    await pair.recorder.settle_invocation(
        scope, b, SettledInvocation(status="REJECTED", safe_code="CANCELLED"), lease=lease
    )
    assert await reconcile() == (first,)
    assert (await store.remaining(scope)).available.total_tool_calls == 5
    await pair.recorder.settle_invocation(
        scope, a, SettledInvocation(status="FAILED", safe_code="READ_FAILED"), lease=lease
    )
    assert await reconcile() == (first,)  # Pending provider receipt retains the hold.
    await store.settle(scope, attempt, ModelUsage(input_tokens=123, output_tokens=10))
    assert await reconcile() == ()
    assert await reconcile() == ()
    assert (await pair.reserve()).replayed
    rem = await store.remaining(scope)
    assert rem.available.total_tool_calls == 10 and rem.available.total_model_requests == 23
    assert rem.usage.input_tokens == 123 and rem.usage.output_tokens == 10
    assert rem.usage.segments == 2 and rem.usage.total_tool_calls == 2
    pair.calls[1].arguments["objective"] = "Changed"
    with pytest.raises(SessionError, match="RESERVATION_CONFLICT"):
        await pair.reserve()
    pair.policy.deny = True
    with pytest.raises(ToolPolicyError, match="TOOL_BATCH_REQUIRES_READS"):
        await pair.reserve()
    pair.runner.run.assert_not_awaited()


async def test_rollback_at_second_hold(journal: Journal, monkeypatch: pytest.MonkeyPatch) -> None:
    pair = Pair(journal)
    await pair.open()
    before = await pair.store.remaining(pair.scope)
    insert = PostgreSQLUsageRepository.insert_usage
    n = 0

    async def crash(
        repo: PostgreSQLUsageRepository, scope: SessionScope, entry: UsageEntry
    ) -> None:
        nonlocal n
        await insert(repo, scope, entry)
        if entry.kind == "ALLOCATION":
            n += 1
            if n == 2:
                raise RuntimeError("interrupted")

    with monkeypatch.context() as patch:
        patch.setattr(PostgreSQLUsageRepository, "insert_usage", crash)
        with pytest.raises(RuntimeError, match="interrupted"):
            await pair.reserve()
    assert await pair.store.remaining(pair.scope) == before
    assert not await pair.recorder.read(pair.scope, after_sequence=0)
    assert not (await pair.reserve()).replayed
    pair.runner.run.assert_not_awaited()


@pytest.mark.parametrize("case", ["lease", "short", "stale_interval"])
async def test_no_partial_grants(journal: Journal, case: str) -> None:
    pair = Pair(journal)
    await pair.open()
    scope, store, lease = pair.scope, pair.store, pair.lease
    if case == "short":
        for _ in range(9):
            charge = await store.reserve(
                scope, UsageReservation(kind="TOOL", interval_id=pair.interval_id), lease=lease
            )
            await store.settle(scope, charge, None)
        assert (await store.remaining(scope)).available.total_tool_calls == 3
    else:
        engine, _, _, recorder, _, _, _, job_id = journal
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "UPDATE orchestration_runtime_states SET "
                    "lease_until=clock_timestamp()-interval '1 second' WHERE organization_id=:org"
                ),
                {"org": scope.organization_id},
            )
        fresh = await recorder.claim(scope, job_id=job_id, worker_id="takeover", lease_seconds=60)
        if case == "stale_interval":
            lease = fresh
    before = await store.remaining(scope)
    with pytest.raises(
        (SessionError, BudgetError),
        match={
            "lease": "LEASE_LOST",
            "short": "BUDGET_EXHAUSTED",
            "stale_interval": "ACTIVE_INTERVAL_INVALID",
        }[case],
    ):
        await pair.reserve(lease)
    assert await store.remaining(scope) == before
    assert not await pair.recorder.read(scope, after_sequence=0)
    pair.runner.run.assert_not_awaited()


async def test_commit_before_ack_then_takeover(journal: Journal) -> None:
    pair = Pair(journal)
    await pair.open()
    engine, sessions, actor, recorder, scope, lease, _, job_id = journal
    # The first worker loses its response after PostgreSQL committed both requests.
    original = await pair.reserve()
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE orchestration_runtime_states SET lease_until=clock_timestamp()-interval "
                "'1 second' WHERE organization_id=:org"
            ),
            {"org": scope.organization_id},
        )
        await conn.execute(
            text(
                "UPDATE assistant_jobs SET status='RUNNING', locked_by='new-owner', "
                "attempt_count=2, lease_until=clock_timestamp()+interval '120 seconds' "
                "WHERE id=:id"
            ),
            {"id": job_id},
        )
    fresh = await recorder.claim(
        scope, job_id=job_id, worker_id="new-owner", lease_seconds=60, job_attempt=2
    )
    store = PostgreSQLRunBudget(sessions, actor)
    with pytest.raises(SessionError, match="LEASE_LOST"):
        await store.reconcile_group(scope, original.group_id, lease=lease)
    interval = await store.reserve(
        scope, UsageReservation(kind="INTERVAL", operation_id=pair.interval_id), lease=fresh
    )
    assert interval.replayed
    replay = await pair.reserve(fresh)
    assert replay.replayed and replay.allocations == original.allocations
    assert len(await recorder.read(scope, after_sequence=0)) == 2
    ids = await store.reconcile_group(scope, original.group_id, lease=fresh)
    assert len(ids) == 2
    for operation in ids:
        receipt = await recorder.get_invocation(scope, operation)
        assert receipt and receipt.settlement is None
        await recorder.settle_invocation(
            scope, receipt, SettledInvocation(status="REJECTED", safe_code="CANCELLED"), lease=fresh
        )
        assert not await recorder.start_invocation(scope, receipt, lease=fresh)
    assert await store.reconcile_group(scope, original.group_id, lease=fresh) == ()
    await store.settle(scope, interval, None)
    rem = await store.remaining(scope)
    assert rem.available.total_model_requests == 24 and rem.available.total_tool_calls == 10
    assert rem.usage.handoffs == 2 and rem.usage.segments == 1


async def test_checkpoint_conflict_and_competing_pairs(journal: Journal) -> None:
    a, b = Pair(journal), Pair(journal)
    await a.open()
    await a.recorder.checkpoint(a.scope, a.checkpoint, lease=a.lease)
    with pytest.raises(SessionError, match="PIN_CONFLICT"):
        await a.reserve()
    await a.open()
    b.calls = tuple(
        call.model_copy(update={"call_id": f"other-{i}"}) for i, call in enumerate(b.calls)
    )
    results = await asyncio.gather(a.reserve(), b.reserve(), return_exceptions=True)
    assert sum(isinstance(r, GroupGrant) for r in results) == 1
    assert any(
        isinstance(r, SessionError) and str(r) in {"BUDGET_EXHAUSTED", "SEQUENCE_CONFLICT"}
        for r in results
    )
    records = await a.recorder.read(a.scope, after_sequence=0)
    assert len(records) == 2 and records[0].correlation_id == records[1].correlation_id
    assert (await a.store.remaining(a.scope)).usage.handoffs == 2


async def test_completed_branch_cannot_borrow_sibling_capacity(journal: Journal) -> None:
    pair = Pair(journal)
    await pair.open()
    grant = await pair.reserve()
    scope, lease, store = pair.scope, pair.lease, pair.store
    first, second = await pair.recorder.read(scope, after_sequence=0)
    assert first.invocation and second.invocation
    receipt = await pair.recorder.get_invocation(scope, first.invocation.invocation_id)
    assert receipt and await pair.recorder.start_invocation(scope, receipt, lease=lease)
    allocation = grant.allocations[0]
    aid = allocation.allocation_id
    interval = await store.reserve(
        scope,
        UsageReservation(kind="INTERVAL", allocation_id=aid, operation_id=uuid5(aid, "interval")),
        lease=lease,
    )
    for _ in range(allocation.allowance.total_tool_calls):
        read = await store.reserve(
            scope,
            UsageReservation(
                kind="TOOL", allocation_id=aid, interval_id=interval.reservation.operation_id
            ),
            lease=lease,
        )
        await store.settle(scope, read, None)
    with pytest.raises(BudgetError, match="BUDGET_EXHAUSTED"):
        await store.reserve(
            scope,
            UsageReservation(
                kind="TOOL", allocation_id=aid, interval_id=interval.reservation.operation_id
            ),
            lease=lease,
        )
    result = await pair.recorder.put_payload(
        scope,
        {"kind": "TOOL_RESULT", "output": {"status": "COMPLETED"}},
        classification="RAW_CONTEXT",
        kind="TOOL_RESULT",
        lease=lease,
    )
    await pair.recorder.settle_invocation(
        scope,
        receipt,
        SettledInvocation(status="COMPLETED", payload_ref=result),
        lease=lease,
    )
    assert await store.reconcile_group(scope, grant.group_id, lease=lease) == (
        second.invocation.invocation_id,
    )
    rem = await store.remaining(scope)
    assert rem.available.total_model_requests == 17
    assert rem.usage.total_tool_calls == 7 and rem.available.total_tool_calls == 0
    assert (await store.reserve(scope, interval.reservation, lease=lease)).replayed
    with pytest.raises(SessionError, match="ACTIVE_INTERVAL_INVALID"):
        await store.reserve(
            scope,
            UsageReservation(
                kind="TOOL", allocation_id=aid, interval_id=interval.reservation.operation_id
            ),
            lease=lease,
        )


async def test_replay_after_one_settlement_rechecks_permission(journal: Journal) -> None:
    pair = Pair(journal)
    await pair.open()
    grant = await pair.reserve()
    first, second = await pair.store.reconcile_group(pair.scope, grant.group_id, lease=pair.lease)
    receipt = await pair.recorder.get_invocation(pair.scope, first)
    assert receipt
    await pair.recorder.settle_invocation(
        pair.scope,
        receipt,
        SettledInvocation(status="FAILED", safe_code="READ_FAILED"),
        lease=pair.lease,
    )
    before = await pair.store.remaining(pair.scope)
    events = await pair.recorder.read(pair.scope, after_sequence=0)
    pair.policy.deny = True
    with pytest.raises(ToolPolicyError):
        await pair.reserve()
    assert await pair.recorder.read(pair.scope, after_sequence=0) == events
    assert await pair.store.remaining(pair.scope) == before
    assert not pair.runner.mock_calls
    assert await pair.store.reconcile_group(pair.scope, grant.group_id, lease=pair.lease) == (
        second,
    )


async def test_disconnect_during_second_hold_cannot_publish_a_partial_pair(
    journal: Journal, monkeypatch: pytest.MonkeyPatch
) -> None:
    pair = Pair(journal)
    await pair.open()
    before = await pair.store.remaining(pair.scope)
    insert = PostgreSQLUsageRepository.insert_usage
    holds = 0

    async def disconnect(
        repo: PostgreSQLUsageRepository, scope: SessionScope, entry: UsageEntry
    ) -> None:
        nonlocal holds
        await insert(repo, scope, entry)
        if entry.kind == "ALLOCATION":
            holds += 1
            if holds == 2:
                connection = await repo.session.connection()
                await connection.invalidate()

    with monkeypatch.context() as patch:
        patch.setattr(PostgreSQLUsageRepository, "insert_usage", disconnect)
        with pytest.raises(SessionError, match="SESSION_STORAGE_FAILED"):
            await pair.reserve()
    assert holds == 2
    # Check authoritative state after reconnect before allowing another request.
    assert await pair.store.remaining(pair.scope) == before
    assert not await pair.recorder.read(pair.scope, after_sequence=0)
    grants = await asyncio.gather(pair.reserve(), pair.reserve())
    assert sorted(g.replayed for g in grants) == [False, True]
    assert grants[0].allocations == grants[1].allocations
    assert len(await pair.recorder.read(pair.scope, after_sequence=0)) == 2
    pair.runner.run.assert_not_awaited()
