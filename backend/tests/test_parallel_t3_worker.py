"""Exercise Work dispatch under the v22 organization rollout."""

import asyncio
import os
from functools import partial
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import Settings
from app.core.database import create_database_engine
from app.modules.assistant.adapters.session_usage import PostgreSQLRunBudget
from app.modules.assistant.adapters.tool_loop_recorder import PostgreSQLToolLoopRecorder
from app.modules.assistant.application.job_service import AssistantJobService
from tests import parallel_t0 as baseline
from work_management_ai.agents.work_intelligence.harness import WorkIntelligenceHarness
from work_management_ai.runtime.contracts import (
    AgentHandoff,
    AgentHandoffV2,
    AgentResult,
    AgentRunStatus,
    GoalDirectedAgentResult,
)
from work_management_ai.runtime.delegation_budget import DelegationBranch, GroupGrant
from work_management_ai.runtime.run_budget import current_candidate_budget
from work_management_ai.runtime.session_history import HistoryLimits
from work_management_ai.runtime.session_log import (
    InvocationReceipt,
    SessionRecord,
    SettledInvocation,
)
from work_management_ai.runtime.tool_loop_contracts import RunLease, RunScope

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.skipif(os.getenv("RUN_POSTGRES_INTEGRATION") != "1", reason="PostgreSQL opt-in"),
]


async def expire_test_claim(organization_id: UUID) -> None:
    engine = create_database_engine(Settings(environment="test"))
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "UPDATE assistant_jobs SET lease_until=clock_timestamp()"
                    "-interval '1 second' "
                    "WHERE organization_id=:org AND locked_by='lost'"
                ),
                {"org": organization_id},
            )
            await conn.execute(
                text(
                    "UPDATE orchestration_runtime_states "
                    "SET lease_until=clock_timestamp()-interval '1 second' "
                    "WHERE organization_id=:org"
                ),
                {"org": organization_id},
            )
    finally:
        await engine.dispose()


@pytest.mark.parametrize(
    "case",
    [
        "normal",
        "reserved",
        "one",
        "both",
        "partial",
        "limit",
        "serial",
        "serial_crash",
        "serial_partial",
    ],
)
async def test_worker_orders_reverse_completions(
    monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    serial = case.startswith("serial")
    run_once = AssistantJobService.run_once
    crashed = False

    async def reclaim(
        worker: AssistantJobService, *, worker_id: str, organization_id: UUID
    ) -> bool:
        if case in {"one", "both", "reserved", "serial_crash"}:
            with pytest.raises(asyncio.CancelledError):
                await run_once(worker, worker_id="lost", organization_id=organization_id)
            assert crashed
            await expire_test_claim(organization_id)
        return await run_once(worker, worker_id=worker_id, organization_id=organization_id)

    monkeypatch.setattr(AssistantJobService, "run_once", reclaim)
    if case == "reserved":
        reserve = PostgreSQLRunBudget.reserve_group

        async def interrupt_reservation(
            store: PostgreSQLRunBudget,
            scope: RunScope,
            branches: tuple[DelegationBranch, ...],
            *,
            interval_id: UUID,
            lease: RunLease,
            expected_sequence: int,
        ) -> GroupGrant:
            nonlocal crashed
            grant = await reserve(
                store,
                scope,
                branches,
                interval_id=interval_id,
                lease=lease,
                expected_sequence=expected_sequence,
            )
            if not crashed:
                crashed = True
                raise asyncio.CancelledError
            return grant

        monkeypatch.setattr(PostgreSQLRunBudget, "reserve_group", interrupt_reservation)
    if case == "limit":
        monkeypatch.setattr(
            baseline.runtime,
            "OrchestratorRunner",
            partial(baseline.runtime.OrchestratorRunner, history_limits=HistoryLimits(max_items=5)),
        )
    if case in ("partial", "serial_partial"):
        monkeypatch.setitem(
            baseline.ANSWERS,
            "work-work",
            "Pilot A has zero completed tasks out of two. I could not verify Pilot B.",
        )
    barrier = asyncio.Barrier(2)
    second_done = asyncio.Event()
    allocations: dict[UUID, UUID] = {}
    ids: dict[str, UUID] = {}
    work = WorkIntelligenceHarness.run
    settle = PostgreSQLToolLoopRecorder.settle_invocation

    async def concurrent(
        harness: WorkIntelligenceHarness, handoff: AgentHandoff | AgentHandoffV2
    ) -> AgentResult:
        assert isinstance(handoff, AgentHandoffV2) and handoff.locked_project
        budget = current_candidate_budget()
        assert budget and budget.allocation_id and budget.allowance
        assert handoff.locked_project.resource_id not in allocations
        allocations[handoff.locked_project.resource_id] = budget.allocation_id
        if not serial:
            async with asyncio.timeout(20):
                await barrier.wait()
        if case in ("partial", "serial_partial") and handoff.locked_project.resource_id == ids["B"]:
            return GoalDirectedAgentResult(
                agent_id=handoff.target_agent_id,
                agent_version=handoff.target_agent_version,
                status=AgentRunStatus.FAILED,
                typed_output={},
                stop_reason="WORK_EVIDENCE_INCOMPLETE",
                safe_error_code="WORK_EVIDENCE_INCOMPLETE",
            )
        result = await work(harness, handoff)
        if not serial and handoff.locked_project.resource_id == ids["A"]:
            await asyncio.wait_for(second_done.wait(), 20)
        return result

    async def reversed_settle(
        recorder: PostgreSQLToolLoopRecorder,
        scope: RunScope,
        receipt: InvocationReceipt,
        value: SettledInvocation,
        *,
        lease: RunLease,
    ) -> SessionRecord:
        nonlocal crashed
        if (
            not crashed
            and receipt.descriptor.call_id == "WA-0"
            and case in {"one", "both", "serial_crash"}
        ):
            crashed = True
            if case in ("both", "serial_crash"):
                await settle(recorder, scope, receipt, value, lease=lease)
            raise asyncio.CancelledError
        record = await settle(recorder, scope, receipt, value, lease=lease)
        if receipt.descriptor.call_id == "WB-1":
            second_done.set()
        return record

    async def verify(
        engine: AsyncEngine, run: UUID, script: baseline.Script, trial: int, seconds: float
    ) -> dict[str, bool]:
        async with engine.connect() as conn:
            events = (
                await conn.execute(
                    text(
                        "SELECT kind,call_id,safe_code FROM orchestration_session_events "
                        "WHERE orchestration_run_id=:r ORDER BY sequence"
                    ),
                    {"r": run},
                )
            ).all()
            ledger = (
                await conn.execute(
                    text(
                        "SELECT kind,closed FROM orchestration_usage WHERE orchestration_run_id=:r"
                    ),
                    {"r": run},
                )
            ).all()
            root = (
                await conn.execute(
                    text("SELECT status,stop_reason FROM orchestration_runs WHERE id=:r"),
                    {"r": run},
                )
            ).one()
            children = await conn.scalar(
                text(
                    "SELECT count(*) FROM agent_runs "
                    "WHERE orchestration_run_id=:r AND agent_id='work_intelligence'"
                ),
                {"r": run},
            )
        assert children == 2, (root, events)
        assert sum(r.kind == "HANDOFF" for r in ledger) == 2
        assert sum(r.kind == "MODEL" for r in ledger) == len(script.calls)
        assert len(allocations) == len(set(allocations.values())) == 2, (events, root, ledger)
        assert [row.call_id for row in events if row.kind in ("tool.completed", "tool.failed")][
            -2:
        ] == (["WA-0", "WB-1"] if serial else ["WB-1", "WA-0"]), (events, root)
        if serial:
            assert [
                r.call_id
                for r in events
                if r.kind in ("tool.started", "tool.completed", "tool.failed")
                and r.call_id in ("WA-0", "WB-1")
            ] == ["WA-0", "WA-0", "WB-1", "WB-1"]
        assert all(row.closed for row in ledger if row.kind != "POOL")
        if case == "limit":
            assert root == ("FAILED", "HISTORY_LIMIT"), root
            assert "WA-0" not in script.results and "WB-1" not in script.results
            return {"ok": True}
        if case in ("partial", "serial_partial"):
            assert script.results["WB-1"]["safe_code"] == "WORK_EVIDENCE_INCOMPLETE"
            assert "A1" in script.refs and "B1" not in script.refs
            assert root == ("COMPLETED", "ANSWERED"), root
            return {"ok": True}
        assert list(script.results)[-2:] == ["WA-0", "WB-1"], (script.results.keys(), events, root)
        assert len(script.spans) == 2 and script.repairs == 0
        assert root == ("COMPLETED", "ANSWERED")
        assert set(allocations) == {script.ids["A"], script.ids["B"]}
        for index, key in enumerate(("A", "B")):
            rows = script.results[f"W{key}-{index}"]["typed_output"]["evidence"]
            assert len(rows) == 2
            assert {row["fields"]["title"] for row in rows} == {key + "1", key + "2"}
            assert len({row["reference_id"] for row in rows}) == 2
        return {"ok": True}

    monkeypatch.setattr(baseline, "PLANS", {"batch": baseline.PLANS["batch"]})
    monkeypatch.setitem(baseline.QUESTIONS, "batch", baseline.QUESTIONS["work-work"])
    monkeypatch.setattr(baseline, "measure", verify)
    monkeypatch.setattr(WorkIntelligenceHarness, "run", concurrent)
    monkeypatch.setattr(PostgreSQLToolLoopRecorder, "settle_invocation", reversed_settle)
    original = baseline.Script.reset

    def reset(script: baseline.Script, case: str) -> None:
        original(script, case)
        ids.update(script.ids)
        script.case = "work-work"

    monkeypatch.setattr(baseline.Script, "reset", reset)
    await baseline.main(parallel="work", grouped_sequential=serial)
