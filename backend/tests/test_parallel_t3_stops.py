"""An unsafe or interrupted pair may never publish a partial answer."""

import asyncio
import os
from uuid import uuid4

import pytest
from pydantic import BaseModel

from tests.test_orchestrator_session_log_integration import Journal
from tests.test_orchestrator_session_log_integration import journal as journal
from tests.test_parallel_t2_integration import Catalog, Pair
from work_management_ai.runtime.run_budget import BudgetError, CandidateBudget, candidate_budget
from work_management_ai.runtime.session_log import SegmentJournal
from work_management_ai.runtime.tool_loop_contracts import (
    BackendToolResult,
    ToolInvocationContext,
    WaitReference,
)
from work_management_ai.runtime.tool_pipeline import PendingDelegationGroup, ToolPolicyError

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.skipif(os.getenv("RUN_POSTGRES_INTEGRATION") != "1", reason="PostgreSQL opt-in"),
]


@pytest.mark.parametrize(
    "case", ["off", "deadline", "denied", "wait", "cancel", "child_cancel", "timeout"]
)
async def test_group_stops_before_synthesis(
    journal: Journal, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    pair = Pair(journal)
    await pair.open()
    if case == "off":
        # Pinned version still permits recovery, but this pair has no receipt.
        pair.pipeline.parallel_pairs = frozenset()
        with pytest.raises(ToolPolicyError):
            await pair.reserve()
    both = asyncio.Barrier(2)
    stopped = asyncio.Event()
    entered = asyncio.Event()

    async def interrupt(context: ToolInvocationContext, arguments: BaseModel) -> BackendToolResult:
        assert context.group_handoff and context.group_handoff.locked_project
        await both.wait()
        if context.call_id == "call-0":
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()
        await entered.wait()
        if case == "child_cancel":
            raise asyncio.CancelledError
        if case == "wait":
            return BackendToolResult(
                wait_ref=WaitReference(
                    wait_id=uuid4(),
                    scope=context.scope,
                    kind="USER_INPUT",
                    source_invocation_id=context.invocation_id,
                )
            )
        if case == "cancel":
            await asyncio.Event().wait()
        if case == "timeout":
            raise TimeoutError
        raise ToolPolicyError("PERMISSION_DENIED", stop_segment=True, terminal=True)

    monkeypatch.setattr(pair.pipeline.backends["delegate_agent@2"], "execute", interrupt)
    binding = CandidateBudget(
        scope=pair.scope,
        lease=pair.lease,
        store=pair.store,
        interval_id=pair.interval_id,
        investigation_deadline=0 if case == "deadline" else None,
    )
    with candidate_budget(binding):
        request = pair.pipeline.execute_delegations(
            pair.scope,
            pair.calls,
            admitted=Catalog(),
            lease=pair.lease,
            journal=SegmentJournal(pair.recorder, pair.scope),
        )
        if case in ("off", "deadline"):
            with pytest.raises((BudgetError, ToolPolicyError)):
                await request
            assert not await pair.recorder.read(pair.scope, after_sequence=0)
            assert (await pair.store.remaining(pair.scope)).usage.handoffs == 0
            return
        async with asyncio.timeout(10):
            if case == "cancel":
                task = asyncio.create_task(request)
                await entered.wait()
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
            elif case == "child_cancel":
                with pytest.raises(asyncio.CancelledError):
                    await request
            else:
                with pytest.raises(
                    PendingDelegationGroup,
                    match={
                        "timeout": "TOOL_TIMEOUT",
                        "denied": "CONTEXT_REVOKED",
                        "wait": "TOOL_BATCH_UNEXPECTED_WAIT",
                    }[case],
                ):
                    await request
    assert stopped.is_set()
    records = await pair.recorder.read(pair.scope, after_sequence=0)
    assert not any(
        row.kind in {"run.waiting", "turn.completed", "tool.completed"} for row in records
    )
    if case == "denied":
        assert any(
            row.settlement and row.settlement.context_failure == "CONTEXT_REVOKED"
            for row in records
        )
    assert sum(row.kind == "tool.started" for row in records) == 2


@pytest.mark.parametrize("case", ["denied", "cancel", "timeout"])
async def test_serial_group_stops_before_second_dispatch(
    journal: Journal, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    pair = Pair(journal)
    await pair.open()
    pair.pipeline.grouped_sequential = True
    calls: list[str] = []

    async def stop(context: ToolInvocationContext, arguments: BaseModel) -> BackendToolResult:
        calls.append(context.call_id)
        if case == "cancel":
            raise asyncio.CancelledError
        if case == "timeout":
            raise TimeoutError
        raise ToolPolicyError("PERMISSION_DENIED", stop_segment=True, terminal=True)

    monkeypatch.setattr(pair.pipeline.backends["delegate_agent@2"], "execute", stop)
    binding = CandidateBudget(
        scope=pair.scope, lease=pair.lease, store=pair.store, interval_id=pair.interval_id
    )
    with candidate_budget(binding):
        request = pair.pipeline.execute_delegations(
            pair.scope,
            pair.calls,
            admitted=Catalog(),
            lease=pair.lease,
            journal=SegmentJournal(pair.recorder, pair.scope),
        )
        if case == "cancel":
            with pytest.raises(asyncio.CancelledError):
                await request
        elif case == "timeout":
            with pytest.raises(PendingDelegationGroup, match="TOOL_TIMEOUT"):
                await request
        else:
            outcomes = await request
            assert len(outcomes) == 1
    assert calls == ["call-0"]
    records = await pair.recorder.read(pair.scope, after_sequence=0)
    assert sum(row.kind == "tool.started" for row in records) == 1
    assert not any(row.kind == "turn.completed" for row in records)
    settlements = [r.settlement for r in records if r.settlement]
    if case == "cancel":
        assert not settlements
    elif case == "timeout":
        # The first branch started but has no authoritative terminal outcome.
        assert [(s.status, s.safe_code) for s in settlements] == [("REJECTED", "CANCELLED")]
    else:
        assert [r.status for r in settlements] == ["FAILED", "REJECTED"]
        assert settlements[-1].safe_code == "CANCELLED"
        assert (await pair.store.remaining(pair.scope)).available.total_tool_calls == 10
