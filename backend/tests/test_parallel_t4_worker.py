"""T4 uses real driver admission, receipts, planning review and a scripted model."""

import asyncio
import os
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import Settings
from app.core.database import create_database_engine
from app.modules.assistant.adapters.risk_tools import RiskToolAdapter
from app.modules.assistant.adapters.tool_loop_recorder import PostgreSQLToolLoopRecorder
from app.modules.assistant.application.job_service import AssistantJobService
from tests import parallel_t0 as baseline
from tests.test_parallel_t3_worker import expire_test_claim
from work_management_ai.runtime.contracts import AgentHandoffV2, GoalDirectedAgentResult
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


@pytest.mark.parametrize(
    "case",
    [
        "risk",
        "mixed",
        "running",
        "recorded",
        "stale",
        "disabled",
        "overlap",
        "duplicate",
        "work_only",
        "risk_only",
    ],
)
async def test_risk_pairs(monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    mixed = case in {"mixed", "risk_only", "overlap"}
    reject = case in {"disabled", "work_only", "risk_only", "duplicate", "overlap"}
    plan = "cross-batch" if mixed else "risk-batch"
    mode = "mixed" if mixed else "risk"
    if case == "work_only":
        mode = "work"
    if case == "risk_only":
        mode = "risk"
    steps = list(baseline.PLANS[plan])
    if case == "overlap":
        steps[-1] = ("R1", "WA")
    if case == "duplicate":
        steps[-1] = ("R1", "R1")
    answer = "work-risk" if mixed else "risk-risk"
    monkeypatch.setattr(baseline, "PLANS", {plan: steps})
    monkeypatch.setitem(baseline.QUESTIONS, plan, baseline.QUESTIONS[answer])
    original = baseline.Script.reset

    def reset(script: baseline.Script, case: str) -> None:
        original(script, case)
        ids.update(script.ids)
        if not reject:
            script.case = answer

    run_once = AssistantJobService.run_once
    review = RiskToolAdapter.with_planning_review
    settle = PostgreSQLToolLoopRecorder.settle_invocation
    crashed = False
    peer_done = asyncio.Event()
    reviewed: list[UUID] = []

    def disabled(admission: baseline.runtime.DriverAdmission, organization_id: UUID) -> None:
        return None

    async def reclaim(
        worker: AssistantJobService, *, worker_id: str, organization_id: UUID
    ) -> bool:
        if case == "disabled":
            monkeypatch.setattr(baseline.runtime.DriverAdmission, "parallel_version", disabled)
        if case in {"running", "recorded", "stale"}:
            with pytest.raises(asyncio.CancelledError):
                await run_once(worker, worker_id="lost", organization_id=organization_id)
            assert crashed
            await expire_test_claim(organization_id)
            # A rollback disables new groups without stranding already accepted work.
            monkeypatch.setattr(baseline.runtime.DriverAdmission, "parallel_version", disabled)
            if case == "stale":
                engine = create_database_engine(Settings(environment="test"))
                try:
                    async with engine.begin() as conn:
                        await conn.execute(
                            text("UPDATE tasks SET title='Changed' WHERE id=:id"), {"id": ids["A1"]}
                        )
                finally:
                    await engine.dispose()
        return await run_once(worker, worker_id=worker_id, organization_id=organization_id)

    async def inspect_review(
        adapter: RiskToolAdapter, handoff: AgentHandoffV2, result: GoalDirectedAgentResult
    ) -> GoalDirectedAgentResult:
        nonlocal crashed
        assert handoff.locked_task
        reviewed.append(handoff.locked_task.resource_id)
        checked = await review(adapter, handoff, result)
        if case == "running" and not crashed and handoff.locked_task.resource_id == ids["A1"]:
            await asyncio.wait_for(peer_done.wait(), 20)
            crashed = True
            raise asyncio.CancelledError
        return checked

    async def interrupt(
        recorder: PostgreSQLToolLoopRecorder,
        scope: RunScope,
        receipt: InvocationReceipt,
        value: SettledInvocation,
        *,
        lease: RunLease,
    ) -> SessionRecord:
        nonlocal crashed
        if case in {"recorded", "stale"} and not crashed and receipt.descriptor.call_id == "R1-0":
            crashed = True
            raise asyncio.CancelledError
        row = await settle(recorder, scope, receipt, value, lease=lease)
        if receipt.descriptor.call_id == "R2-1":
            peer_done.set()
        return row

    ids: dict[str, UUID] = {}

    async def verify(
        engine: AsyncEngine, run: UUID, script: baseline.Script, trial: int, seconds: float
    ) -> dict[str, Any]:
        async with engine.connect() as conn:

            async def rows(sql: str) -> list[Any]:
                return list((await conn.execute(text(sql), {"r": run})).mappings())

            children = await rows(
                "SELECT agent_id,status,typed_output->'typed_output' AS data "
                "FROM agent_runs WHERE orchestration_run_id=:r AND agent_id!='orchestrator'"
            )
            ledger = await rows(
                "SELECT kind,closed FROM orchestration_usage "
                "WHERE orchestration_run_id=:r AND kind!='POOL'"
            )
            events = await rows(
                "SELECT kind,call_id,safe_code FROM orchestration_session_events "
                "WHERE orchestration_run_id=:r AND call_id IS NOT NULL ORDER BY sequence"
            )
            (root,) = await rows("SELECT status,stop_reason FROM orchestration_runs WHERE id=:r")
        if case == "stale":
            assert root["status"] == "FAILED", (root, events)
            assert "R1-0" not in script.results and "WorkAnswerReview" not in script.calls
            assert not any(e["call_id"] == "R1-0" and e["kind"] == "tool.completed" for e in events)
            assert script.calls.count("RiskInvestigationSelection") <= 2
            return {"ok": True}
        assert root["status"] == "COMPLETED", (root, events)
        assert all(row["closed"] for row in ledger), events
        assert sum(row["kind"] == "MODEL" for row in ledger) == len(script.calls)
        assert sum(row["kind"] == "HANDOFF" for row in ledger) == len(children)
        if reject:
            assert len(children) == 1 and not reviewed and script.repairs == 1, events
            return {"ok": True}
        assert len(children) == 3 and script.repairs == 0, events
        assert list(script.results)[-2:] == (["WB-0", "R1-1"] if mixed else ["R1-0", "R2-1"])
        risks = [row["data"] for row in children if row["agent_id"] == "risk"]
        assert len(risks) == (1 if mixed else 2)
        assert script.calls.count("RiskInvestigationSelection") == len(risks)
        assert {UUID(r["task_id"]) for r in risks} == {
            ids[key] for key in (("A1",) if mixed else ("A1", "A2"))
        }
        assert all(r["score"] == "75" and r["upstream_findings"] == [] for r in risks)
        assert all("planning_review" in r for r in risks)
        assert sum(r["fallback"] for r in risks) == int(case == "running")
        return {"ok": True}

    monkeypatch.setattr(baseline.Script, "reset", reset)
    monkeypatch.setattr(baseline, "measure", verify)
    monkeypatch.setattr(AssistantJobService, "run_once", reclaim)
    monkeypatch.setattr(RiskToolAdapter, "with_planning_review", inspect_review)
    monkeypatch.setattr(PostgreSQLToolLoopRecorder, "settle_invocation", interrupt)
    await baseline.main(parallel=mode)
