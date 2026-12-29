"""Serial delegation baseline. Run on a disposable migrated test database only."""

import asyncio
import json
import os
from contextlib import nullcontext, suppress
from decimal import Decimal
from itertools import pairwise
from pathlib import Path
from time import perf_counter
from typing import Any
from unittest.mock import patch
from uuid import UUID, uuid4

from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app import worker
from app.core.config import Settings
from app.core.database import create_database_engine, create_session_factory
from app.modules.assistant.adapters import tool_loop_runtime as runtime
from app.modules.assistant.adapters.delegation_tools import BackendDelegationTool
from app.modules.assistant.adapters.skill_policy import PostgreSQLSkillPolicy
from app.modules.assistant.adapters.skill_release import WORK_GOAL_RELEASE
from app.modules.assistant.adapters.transaction import PostgreSQLAssistantTransactionFactory
from app.modules.assistant.application.job_service import AssistantJobService
from app.modules.assistant.application.service import AssistantService
from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.risk.adapters.repository import RiskTransactions
from app.modules.risk.application.risk_service import RiskService
from tests.parallel_profile import Span, covered_ms, latency_breakdown, profile_worker
from tests.parallel_sql import branch, trace_sql, trace_waits
from tests.test_orchestrator_tool_loop_worker_integration import PlanningSnapshot, seed_manager
from tests.test_skill_policy_integration import SKILL, seed_operator
from work_management_ai.model_gateway.contracts import ModelUsage
from work_management_ai.model_gateway.mock import MockModelGateway
from work_management_ai.model_gateway.tool_contracts import ToolModelRequest, ToolModelResponse
from work_management_ai.runtime.tool_loop_contracts import BackendToolResult, ToolInvocationContext
from work_management_ai.schemas.risk import RiskInputs, RiskJudgment, RiskObservation
from work_management_ai.tools.delegation.contracts import DelegateAgentOutputV2, WorkAnswerRequest

COUNT = WorkAnswerRequest(
    project_completion_only=True,
    assignment_status=False,
    risk_scores=False,
    delay_cause=False,
    finish_date=False,
    dependency_paths=False,
    user_assumptions=False,
    other_requested=False,
)
PLANS: dict[str, list[str | tuple[str, str]]] = {
    "work-work": ["A", "B", "WA", "WB"],
    "dependent": ["A", "WA", "R1"],
    "risk-risk": ["A", "WA", "R1", "R2"],
    "work-risk": ["A", "B", "WA", "WB", "R1"],
    "risk-batch": ["A", "WA", ("R1", "R2")],
    "cross-batch": ["A", "B", "WA", ("WB", "R1")],
    "batch": ["A", "B", ("WA", "WB")],
    "duplicate": ["A", "WA", ("R1", "R1")],
    "mixed": ["A", ("WA", "B")],
    "denied": ["X"],
    "denied-batch": ["A", ("WA", "X")],
    "planning-batch": ["A", ("WA", "P")],
}

ANSWERS = {
    "work-work": "Pilot A and Pilot B each have zero completed tasks out of two.",
    "dependent": "Pilot A has zero of two complete. A1 has a stored score of 75.",
    "risk-risk": "A1 and A2 each have a stored risk score of 75.",
    "work-risk": "Pilot B has zero of two complete. A1 has a stored score of 75.",
}
QUESTIONS = {
    "work-work": "How many tasks are complete in Pilot A and Pilot B?",
    "dependent": "Check Pilot A completion and explain the risk of A1 using that list.",
    "risk-risk": "Explain stored risks for A1 and A2 in Pilot A.",
    "work-risk": "Check Pilot B completion and the risk of A1 in Pilot A.",
}


class Scores:
    async def assess(self, inputs: RiskInputs) -> tuple[RiskJudgment, str]:
        source = next(f for f in inputs.facts if f.kind == "TASK")
        return RiskJudgment(
            score=Decimal(75),
            rationale="Task in progress",
            observations=(RiskObservation(text="Task in progress", source_ids=(source.id,)),),
        ), "t0"


async def seed(
    engine: AsyncEngine,
    sessions: async_sessionmaker[AsyncSession],
    actor: AuthenticatedActor,
    names: str,
) -> dict[str, UUID]:
    ids: dict[str, UUID] = {}
    async with engine.begin() as c:
        for name in names:
            p = ids[name] = uuid4()
            args = dict(
                id=p, org=actor.organization_id, m=actor.membership_id, name="Pilot " + name
            )
            await c.execute(
                text(
                    "INSERT INTO projects(id,organization_id,name,description,"
                    "created_by_membership_id,updated_by_membership_id) "
                    "VALUES(:id,:org,:name,'',:m,:m)"
                ),
                args,
            )
            for i in range(1, 3):
                t = ids[name + str(i)] = uuid4()
                await c.execute(
                    text(
                        "INSERT INTO tasks(id,organization_id,project_id,title,status,"
                        "assignee_membership_id,created_by_membership_id,updated_by_membership_id) "
                        "VALUES(:task,:org,:id,:title,'IN_PROGRESS',:m,:m,:m)"
                    ),
                    dict(args, task=t, title=name + str(i)),
                )
    if "A" in names:
        service = RiskService(RiskTransactions(sessions), Scores())
        for key in ("A1", "A2"):
            await service.request_refresh(actor, ids[key], str(uuid4()))
            assert await service.run_once(actor)
    return ids


class Script:
    expected_repairs = 0

    def __init__(self, ids: dict[str, UUID]):
        self.ids = ids

    def reset(self, case: str) -> None:
        self.case = case
        plan = PLANS[case]
        self.plan = plan
        self.steps = list(plan)
        self.spans: dict[UUID, tuple[UUID, float, float]] = {}
        self.repairs = 0
        self.repaired_ids: dict[str, str] = {}
        self.calls: list[str] = []
        self.refs: dict[str, str] = {}
        self.results: dict[str, Any] = {}

    def call(self, step: str, index: int) -> dict[str, Any]:
        call_id = f"{step}-{index}"
        if step in ("A", "B"):
            return dict(
                call_id=call_id,
                name="explore_projects",
                arguments=dict(
                    query="Pilot " + step, cursor=None, page_size=5, include_overview_if_unique=True
                ),
            )
        if step == "P":
            return dict(
                call_id=call_id,
                name="delegate_agent",
                arguments=dict(
                    agent_id="planning",
                    objective="Prepare a draft",
                    expected_result="Draft",
                    context_ref_ids=[],
                    constraints=[],
                ),
            )
        work = step.startswith("W") or step == "X"
        target = "A" + step[1] if not work else step[-1]
        args: dict[str, Any] = dict(
            agent_id="work_intelligence" if work else "risk",
            objective="Count completed tasks" if work else "Explain stored risk",
            context_ref_ids=[str(self.ids["X"]) if step == "X" else self.refs[target]],
            constraints=[],
            expected_result="Verified evidence",
        )
        if work:
            args["work_request"] = COUNT.model_dump(mode="json")
        return dict(call_id=call_id, name="delegate_agent", arguments=args)

    def decision[T: BaseModel](self, request: ToolModelRequest[T]) -> dict[str, Any]:
        self.repairs += int(request.single_decision_repair)
        decision: dict[str, Any]
        name = request.response_schema.__name__
        self.calls.append(name)
        if name == "RiskInvestigationSelection":
            root = json.loads(str(request.items[1].content))["root_assessment"]
            obs = root["observations"][0]
            decision = dict(
                final=dict(
                    observation_explanations=[
                        dict(
                            observation_ids=[obs["id"]],
                            source_ids=obs["source_ids"],
                            assertions=[
                                dict(
                                    source_id=obs["source_ids"][0],
                                    field="status",
                                    value="IN_PROGRESS",
                                )
                            ],
                        )
                    ],
                    limitations=[],
                    recommendations=[],
                    replan_requested=False,
                    upstream_task_ids=[],
                )
            )
        elif name == "WorkAnswerReview":
            decision = dict(final={"corrections": []})
        else:
            for item in request.items:
                if item.kind != "tool_result" or item.call_id in self.results:
                    continue
                assert item.call_id
                assert isinstance(item.content, dict)
                data: dict[str, Any] = item.content
                self.results[item.call_id] = data
                for ref in data.get("context_refs", []):
                    for k, uid in self.ids.items():
                        if ref["resource_id"] == str(uid):
                            self.refs[k] = ref["ref_id"]
                for row in data.get("typed_output", {}).get("evidence", []):
                    self.refs[row["fields"]["title"]] = row["reference_id"]
            if self.steps:
                step = self.steps.pop(0)
                batch = step if isinstance(step, tuple) else (step,)
                decision = dict(tool_calls=[self.call(s, i) for i, s in enumerate(batch)])
            else:
                decision = dict(
                    final=ANSWERS.get(self.case, "I could not verify the requested comparison.")
                )
        return decision

    async def generate_step[T: BaseModel](
        self, request: ToolModelRequest[T]
    ) -> ToolModelResponse[T]:
        decision = self.decision(request)
        key = request.invocation_key
        return await MockModelGateway(
            fixtures={key: decision}, usage_fixtures={key: ModelUsage(500, 80, 0)}
        ).generate_step(request)


class Finished(Exception):
    pass


async def measure(
    engine: AsyncEngine, run: UUID, script: Script, trial: int, seconds: float
) -> dict[str, Any]:
    case = script.case
    async with engine.connect() as c:

        async def rows(sql: str) -> list[Any]:
            return list((await c.execute(text(sql), {"r": run})).mappings())

        children = await rows("""
        SELECT agent_id,agent_version,id,status,typed_output->'typed_output' AS data
        FROM agent_runs WHERE orchestration_run_id=:r AND agent_id!='orchestrator'""")
        events = await rows("""
        SELECT call_id,invocation_id,kind,safe_code,occurred_at,correlation_id
        FROM orchestration_session_events
        WHERE orchestration_run_id=:r AND call_id IS NOT NULL ORDER BY sequence""")
        charges = await rows("""
        SELECT kind,attempt_kind,closed,settled FROM orchestration_usage
        WHERE orchestration_run_id=:r AND kind!='POOL'""")
        (root,) = await rows("SELECT status,stop_reason FROM orchestration_runs WHERE id=:r")
    assert not script.steps and root["status"] == "COMPLETED"
    expected = [
        (step, f"{step}-{index}")
        for group in script.plan
        for index, step in enumerate(group if isinstance(group, tuple) else (group,))
        if step not in ("A", "B", "X") and (case in ANSWERS or isinstance(group, str))
    ]
    assert all(ch["closed"] for ch in charges)
    usage = {
        key: sum(ch["settled"].get(key, 0) for ch in charges if ch["settled"])
        for key in (
            "root_model_requests",
            "total_model_requests",
            "total_tool_calls",
            "handoffs",
            "input_tokens",
            "output_tokens",
        )
    }
    assert usage["total_model_requests"] == len(script.calls)
    assert len(children) == len(expected)
    # A denied single handoff consumes a reservation before resolving its references.
    assert usage["handoffs"] == len(children) + int(case == "denied")
    assert len(script.spans) == len(expected)
    grouped = case in ANSWERS and isinstance(script.plan[-1], tuple)
    groups = [
        e["correlation_id"] for e in events if e["kind"] == "tool.requested" and e["correlation_id"]
    ]
    if grouped:
        assert len(groups) == 2 and groups[0] == groups[1]
    else:
        assert not groups
    if not grouped:
        assert all(a[2] <= b[1] for a, b in pairwise(script.spans.values()))
    intervals: list[tuple[float, float]] = []
    branches: list[dict[str, Any]] = []
    for key, call_id in expected:
        call_id = script.repaired_ids.get(call_id, call_id)
        (started, ended) = [
            e
            for e in events
            if e["call_id"] == call_id and e["kind"] in ("tool.started", "tool.completed")
        ]
        assert started["invocation_id"] == ended["invocation_id"]
        child_id, begin, finish = script.spans[started["invocation_id"]]
        intervals.append((begin, finish))
        (child,) = [row for row in children if row["id"] == child_id]
        output = child["data"]
        assert child["status"] == "COMPLETED"
        if key.startswith("W"):
            assert (child["agent_id"], child["agent_version"]) == ("work_intelligence", "1.7.0")
            assert {row["resource_id"] for row in output["evidence"]} == {
                str(script.ids[key[1] + i]) for i in "12"
            }
            assert all(
                row["fields"]["project_id"] == str(script.ids[key[1]])
                and row["fields"]["status"] == "IN_PROGRESS"
                for row in output["evidence"]
            )
        else:
            assert (child["agent_id"], child["agent_version"]) == ("risk", "1.2.0")
            task = str(script.ids["A" + key[1]])
            assert output["task_id"] == task and output["score"] == "75" and not output["fallback"]
            assert output["explanation"]["observation_explanations"][0]["source_ids"] == [
                f"task:{task}:v1"
            ]
        branches.append(
            dict(
                step=key,
                invocation=str(started["invocation_id"]),
                child=str(child_id),
                ms=round((finish - begin) * 1000, 2),
            )
        )
    if grouped:
        assert all(end <= min(begin for begin, _ in intervals[-2:]) for _, end in intervals[:-2])
    if case in ANSWERS:
        assert script.repairs == script.expected_repairs
        assert script.calls[-2:] == ["ModelFinalResponse", "WorkAnswerReview"]
        assert root["stop_reason"] == "ANSWERED"
    elif case == "denied":
        assert script.results["X-0"]["safe_code"] == "DELEGATION_CONTEXT_DENIED"
    elif case not in ANSWERS:
        assert script.repairs == 1
        group = PLANS[case][-1]
        assert isinstance(group, tuple)
        assert not any(e["call_id"] in {f"{s}-{i}" for i, s in enumerate(group)} for e in events)
    return dict(
        case=case,
        trial=trial,
        run=str(run),
        worker_ms=round(seconds * 1000, 2),
        branches=branches,
        models=script.calls,
        cost_usd=0,
        source_checks=len(branches),
        repairs=script.repairs,
        retries=sum(ch["attempt_kind"] == "RETRY" for ch in charges),
        usage=usage,
        stop=root["stop_reason"],
    )


async def main(
    *,
    parallel: str = "",
    comparison: str = "",
    trial_number: int = 1,
    profile: bool = False,
    access_detail: bool = False,
    model_delay_ms: int | None = None,
    sql_log: Path | None = None,
    wait_log: Path | None = None,
    grouped_sequential: bool = False,
) -> None:
    if grouped_sequential and not parallel:
        raise ValueError("Grouped execution requires an admitted pair")
    if model_delay_ms is not None and (model_delay_ms < 0 or not profile or not comparison):
        raise ValueError("Latency trials require a profiled comparison and nonnegative delay")
    org = uuid4()
    settings = Settings(
        ai_provider="mock",
        ai_model="mock",
        reporting_timezone="UTC",
        orchestrator_driver="tool_loop",
        planning_risk_review_signals_enabled=bool(comparison) or parallel in ("risk", "mixed"),
        worker_organization_ids=[org],
        orchestrator_tool_loop_organizations=(org,),
        orchestrator_investigation_organizations=(org,),
        orchestrator_score_organizations=(org,),
        orchestrator_grouped_sequential_organizations=(org,) if grouped_sequential else (),
        orchestrator_parallel_work_organizations=(org,) if parallel == "work" else (),
        orchestrator_parallel_risk_organizations=(org,) if parallel == "risk" else (),
        orchestrator_parallel_mixed_organizations=(org,) if parallel == "mixed" else (),
    )
    if (
        not __debug__
        or settings.environment != "test"
        or os.getenv("RUN_POSTGRES_INTEGRATION") != "1"
        or not os.getenv("APP_DATABASE_URL")
    ):
        raise RuntimeError("Use a disposable PostgreSQL integration database")
    engine = create_database_engine(settings)
    try:
        actor = await seed_manager(engine, org, uuid4())
        sessions = create_session_factory(engine)
        ids = await seed(engine, sessions, actor, "AB")
        ids.update(await seed(engine, sessions, await seed_manager(engine, uuid4(), uuid4()), "X"))
        tx = PostgreSQLAssistantTransactionFactory(sessions)
        policy = PostgreSQLSkillPolicy(tx)
        await policy.configure(
            await seed_operator(sessions, actor),
            ref=SKILL.ref,
            expected_revision=0,
            release_id=WORK_GOAL_RELEASE,
            admit_new=True,
            reason_code="ENABLE",
        )
        admission = runtime.DriverAdmission(settings, runtime.build_candidate_artifacts())
        service = AssistantService(
            skill_policy=policy,
            transaction_factory=tx,
            planning_snapshot=PlanningSnapshot(),
            orchestrator_version="1.0.0",
            orchestrator_fingerprint="legacy",
            driver_admission=admission,
        )
        script = Script(ids)

        execute = BackendDelegationTool.execute

        async def timed(
            tool: BackendDelegationTool, context: ToolInvocationContext, arguments: BaseModel
        ) -> BackendToolResult:
            start = perf_counter()
            token = branch.set(str(context.invocation_id))
            try:
                result = await execute(tool, context, arguments)
            finally:
                branch.reset(token)
            end = perf_counter()
            assert isinstance(result.output, DelegateAgentOutputV2)
            assert context.invocation_id not in script.spans
            script.spans[context.invocation_id] = (result.output.child_agent_run_id, start, end)
            return result

        async def run(*, assistant_job_service: AssistantJobService, **kwargs: object) -> None:
            for trial in (trial_number,) if comparison else (1, 2, 3):
                for case in (comparison,) if comparison else PLANS:
                    if trial > 1 and case not in ANSWERS:
                        continue
                    key = f"{case}-{trial}"
                    plan = case
                    if comparison and parallel:
                        plan = {
                            "work-work": "batch",
                            "risk-risk": "risk-batch",
                            "work-risk": "cross-batch",
                            "dependent": "dependent",
                        }[case]
                    script.reset(plan)
                    if comparison:
                        script.case = case
                    conversation = await service.create_conversation(
                        actor=actor, locale="en", title=case, request_id=key, idempotency_key=key
                    )
                    posted = await service.post_message(
                        actor=actor,
                        conversation_id=conversation.conversation.id,
                        message=QUESTIONS.get(case, "Check the requested projects."),
                        locale="en",
                        card_action=None,
                        if_match_version=None,
                        request_id=key,
                        idempotency_key=key,
                    )
                    timeline: dict[str, list[Span]] = {}
                    with (
                        profile_worker(
                            Script,
                            detail=access_detail,
                            model_delay_ms=model_delay_ms,
                            timeline=timeline if model_delay_ms is not None else None,
                        )
                        if profile or access_detail
                        else nullcontext() as metrics,
                        trace_sql(sql_log) if sql_log else nullcontext() as trace,
                        trace_waits(wait_log) if wait_log else nullcontext() as waits,
                    ):
                        start = perf_counter()
                        # SKIP LOCKED can return no job on an otherwise idle test tenant.
                        # Only repoll an empty queue. Never replay a claimed job.
                        empty_polls = 0
                        while not await assistant_job_service.run_once(
                            worker_id="t0", organization_id=org
                        ):
                            if wait_log is None or empty_polls >= 3:
                                raise AssertionError(f"Unclaimed test run {posted.run.id}")
                            empty_polls += 1
                            await asyncio.sleep(0.05 * empty_polls)
                        elapsed = perf_counter() - start
                    pin = posted.run.execution_plan["driver_pin"]
                    assert (
                        isinstance(pin, dict)
                        and pin["prompt_version"]
                        == "orchestrator-tool-loop.v"
                        + {"": "21", "work": "22", "risk": "23", "mixed": "24"}[parallel]
                    )
                    row = await measure(engine, posted.run.id, script, trial, elapsed)
                    if grouped_sequential:
                        assert all(a[2] <= b[1] for a, b in pairwise(script.spans.values()))
                    if waits is not None:
                        row["waits_ms"] = waits
                        if empty_polls:
                            row["empty_polls"] = empty_polls
                    if trace is not None:
                        row["trace"] = trace
                    if metrics is not None:
                        spans = [(begin, end) for _, begin, end in script.spans.values()]
                        metrics["specialist_ms"] = covered_ms(spans)
                        metrics["overlap_ms"] = round(
                            sum((end - begin) * 1000 for begin, end in spans)
                            - metrics["specialist_ms"],
                            2,
                        )
                        if model_delay_ms is not None:
                            row["model_delay_ms"] = model_delay_ms
                            metrics["exclusive_ms"] = latency_breakdown(
                                timeline, spans, row["worker_ms"]
                            )
                        row["profile"] = metrics
                    if comparison:
                        row.update(enabled=bool(parallel), prompt=pin["prompt_version"])
                    if grouped_sequential:
                        row["grouped_sequential"] = True
                    print(json.dumps(row), flush=True)
            raise Finished

        with (
            patch.object(BackendDelegationTool, "execute", timed),
            patch.object(worker, "get_settings", return_value=settings),
            patch.object(worker, "process_tenant_once", run),
            patch.object(runtime, "build_native_gateway", return_value=script),
            suppress(Finished),
        ):
            await worker._run_worker()  # pyright: ignore[reportPrivateUsage]
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
