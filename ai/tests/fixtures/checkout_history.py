"""Synthetic checkout turn. Narrative lengths approximate the v16 UI observations."""

from collections.abc import Callable
from copy import deepcopy
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid5

import pytest
from pydantic import BaseModel

from evaluations.skills.ablation.work_live import checkout
from work_management_ai.agents.orchestrator import runner
from work_management_ai.agents.risk.contracts import RiskInvestigationOutput
from work_management_ai.agents.work_intelligence.contracts import (
    EvidenceItem,
    WorkIntelligenceOutput,
    WorkQuestionKind,
    WorkReadCoverage,
)
from work_management_ai.evaluation.tool_loop_harness import FixtureToolBackend, answer_fixture
from work_management_ai.model_gateway.mock import MockModelGateway
from work_management_ai.model_gateway.tool_contracts import ToolItem
from work_management_ai.runtime import session_history as history
from work_management_ai.runtime.contracts import (
    AgentId,
    AgentRunStatus,
    ContextReference,
    JsonValue,
)
from work_management_ai.runtime.tool_loop_contracts import BackendToolResult, ToolInvocationContext
from work_management_ai.tools.context.contracts import (
    ContextFact,
    ContextReadObservation,
    ContextRef,
    EntityResolution,
    ReadCoverage,
    SourceContent,
)
from work_management_ai.tools.delegation.contracts import (
    DelegateAgentInputV2,
    DelegateAgentOutputV2,
)

NOW = datetime(2026, 12, 20, 19, 20, 0, 123456, tzinfo=UTC)
PROJECT_REF = UUID(int=101)
ANSWER = "Đã tổng hợp dữ liệu thử nghiệm."
CASES = ("work", "utf8", "scores", "board23", "board24")


def narrative(length: int) -> str:
    phrase = "Dữ liệu kiểm thử được tạo riêng cho phép đo. "
    return phrase * (length // len(phrase.encode())) + "x" * (length % len(phrase.encode()))


def risk_data(
    task: EvidenceItem, parents: list[EvidenceItem], blocker: EvidenceItem | None, size: int
) -> RiskInvestigationOutput:
    sources: list[dict[str, Any]] = []

    def source(kind: str, **values: Any) -> None:
        sources.append(
            dict(kind=kind, id=f"{kind}:{task.resource_id}:{len(sources)}", values=values)
        )

    source(
        "TASK",
        title=task.fields["title"],
        status=task.fields["status"],
        due_date=task.fields["due_date"],
        overdue=True,
        timezone="Asia/Ho_Chi_Minh",
        evaluation_date="2026-12-21",
        assignee=str(UUID(int=400)),
        estimated_effort_hours=10,
    )
    if blocker:
        source(
            "BLOCKER",
            text=blocker.fields["text"],
            status="OPEN",
            severity="CRITICAL",
            working_days_open=6,
        )
    for parent in parents:
        source(
            "DEPENDENCY",
            title=parent.fields["title"],
            status=parent.fields["status"],
            overdue=parent.fields["status"] != "DONE",
            version=parent.resource_version,
            severe_blocker=parent.fields["due_date"] == "2026-12-10",
            predecessor_task_id=str(parent.resource_id),
        )
    source(
        "CAPACITY",
        scope=str(UUID(int=400)),
        overload=None,
        approximation=narrative(64),
        unknown_tasks=2,
        available_hours=20,
        known_remaining_hours=1,
        remaining_working_days=5,
    )
    source(
        "BASELINE",
        current_week_start="2026-12-21",
        current_week_end="2026-12-27",
        current_week_status="ACTIVE",
    )
    source(
        "BASELINE",
        calendar=narrative(29),
        deviation_pp=None,
        planned_percent=100,
        reported_percent=None,
    )
    observations = [
        dict(id=f"observation-{i}", source_ids=[s["id"]], text=narrative(142))
        for i, s in enumerate(sources)
    ]
    notes = dict(
        limitations=[narrative(145)] * (5 if blocker else 4), recommendations=[narrative(145)] * 5
    )
    return RiskInvestigationOutput.model_validate(
        dict(
            task_id=task.resource_id,
            task_version=task.resource_version,
            risk_assessment_id=uuid5(task.resource_id, "risk"),
            version=1,
            fingerprint="b" * 64,
            state="READY",
            scope="MANAGER",
            score="72",
            band="HIGH",
            fallback=True,
            rationale=narrative(size),
            permitted_sources=sources,
            observations=observations,
            affected_week_ids=[UUID(int=500)],
            **notes,
            explanation=dict(
                **notes,
                observation_explanations=[
                    dict(
                        text=o["text"],
                        source_ids=o["source_ids"],
                        observation_ids=[o["id"]],
                        assertions=[],
                    )
                    for o in observations
                ],
                replan_requested=False,
            ),
        )
    )


class CheckoutTurn:
    def __init__(self, case: str):
        assert case in CASES
        self.case = case
        self.objective_ref: UUID | None = None
        scores = case == "scores"
        records = checkout()[1].records
        self.project = records.project.model_copy(
            update={
                "observed_at": NOW,
                "fields": {"name": "Sao Mai Checkout", "description": narrative(129)},
            }
        )
        pid = str(self.project.resource_id)
        tasks: list[EvidenceItem] = []
        for task in records.tasks:
            version = {"DONE": 3, "IN_PROGRESS": 2, "TO_DO": 1}[str(task.fields["status"])]
            description = ("ộ" if case == "utf8" else "a") * 90
            tasks.append(
                task.model_copy(
                    update=dict(
                        observed_at=NOW,
                        resource_version=version,
                        evidence_id=f"TASK:{task.resource_id}:{version}",
                        fields=dict(task.fields, description=description, is_assigned=True),
                    )
                )
            )
        edges = [e.model_copy(update=dict(observed_at=NOW)) for e in records.edges]
        blockers = [
            b.model_copy(
                update=dict(
                    observed_at=NOW,
                    fields=dict(
                        b.fields,
                        history="COMPLETE",
                        at_0=NOW.isoformat(),
                        change_0="OPENED",
                        to_0="OPEN",
                        from_0=None,
                    ),
                )
            )
            for b in records.blockers
        ]
        blockers[0].fields["text"] = narrative(124)
        blockers[1].fields.update(
            at_1=NOW.isoformat(), change_1="CLOSED", from_1="OPEN", to_1="RESOLVED"
        )

        def page(name: str, count: int, **filters: JsonValue) -> WorkReadCoverage:
            return WorkReadCoverage.model_validate(
                dict(
                    tool="work.read_project_" + name,
                    filters=dict(page=1, project_id=pid, **filters),
                    read=count,
                    shown=count,
                    resolution="UNIQUE",
                    omitted=0,
                )
            )

        pages = [page("tasks", 10, limit=20, assigned_to_me=False), page("dependencies", 11)]
        items = [*tasks, *edges]
        by_id = {str(t.resource_id): t for t in tasks}
        risks: list[EvidenceItem] = []
        for day, size in [(10, 1078), (11, 582), (15, 850)]:
            task = next(t for t in tasks if t.fields["due_date"] == f"2026-12-{day}")
            parents = [
                by_id[str(e.fields["predecessor_task_id"])]
                for e in edges
                if e.fields["successor_task_id"] == str(task.resource_id)
            ]
            risk = risk_data(task, parents, blockers[0] if day == 10 else None, size)
            if day == 10:
                self.risk = risk
            fields: dict[str, JsonValue] = risk.model_dump(
                mode="json", include={"score", "state", "scope", "rationale", "limitations"}
            )
            fields["facts"] = [s.model_dump(mode="json") for s in risk.permitted_sources]
            for i, s in enumerate(risk.permitted_sources):
                if s.kind == "BLOCKER":
                    fields.update(
                        {f"blocker.{i}.{k}": s.values[k] for k in ("severity", "status", "text")}
                    )
                if s.kind == "DEPENDENCY":
                    fields[f"dependency.{i}.predecessor_task_id"] = s.values["predecessor_task_id"]
            risks.append(
                EvidenceItem(
                    resource_type="RISK_CONTEXT",
                    resource_id=task.resource_id,
                    resource_version=task.resource_version,
                    observed_at=NOW,
                    evidence_id=f"RISK_CONTEXT:{task.resource_id}:{task.resource_version}",
                    fields=fields,
                )
            )
        self.risk_item = risks[0]
        if scores:
            items.extend(risks)
        else:
            items.extend(blockers)
            pages.append(page("blockers", 2, status="ALL"))
        if case == "board24":
            items.insert(0, self.project)
        self.work = WorkIntelligenceOutput(
            question_kind=WorkQuestionKind.RISK if scores else WorkQuestionKind.PROGRESS,
            local_date=NOW.date(),
            evidence=tuple(items),
            read_coverage=tuple(pages),
            claims=(),
            needs_clarification=False,
            limitations=(narrative(91),),
        )
        self.message = "Kiểm tra Sao Mai Checkout. " + narrative(240 if scores else 836)
        self.allowed: list[ContextReference] = []
        self.backends = {
            "explore_projects@1": FixtureToolBackend(self.explore),
            "delegate_agent@2": FixtureToolBackend(self.delegate),
        }

    def responses(self) -> tuple[dict[str, Any], ...]:
        def call(key: str, name: str, **args: Any) -> dict[str, Any]:
            return {"tool_call": dict(name=name, call_id=key.ljust(48, "0"), arguments=args)}

        calls = [
            call(
                "project",
                "explore_projects",
                query="Sao Mai Checkout",
                cursor=None,
                page_size=10,
                include_overview_if_unique=True,
            ),
            call(
                "work",
                "delegate_agent",
                agent_id="work_intelligence",
                context_ref_ids=[str(PROJECT_REF)],
                objective=narrative(614 if self.case == "scores" else 814),
                constraints=[narrative(86)] * 5,
                expected_result=narrative(380),
            ),
        ]
        if self.case.startswith("board"):
            calls.append(
                call(
                    "risk",
                    "delegate_agent",
                    agent_id="risk",
                    context_ref_ids=[
                        str(PROJECT_REF),
                        str(self.ref_id(self.risk_item.resource_id, "TASK")),
                    ],
                    objective=narrative(285),
                    constraints=[narrative(75)] * 4,
                    expected_result=narrative(247),
                )
            )
        return (*calls, answer_fixture(ANSWER))

    @staticmethod
    def ref_id(uid: UUID, kind: str) -> UUID:
        return uuid5(uid, kind)

    async def explore(self, ctx: ToolInvocationContext, args: BaseModel) -> BackendToolResult:
        ref = ContextRef(
            ref_id=PROJECT_REF,
            scope=ctx.scope,
            resource_type="project",
            resource_id=self.project.resource_id,
            version=1,
            fingerprint="a" * 64,
            observed_at=NOW,
            invocation_id=ctx.invocation_id,
            source="project_service",
        )
        obs = ContextReadObservation(
            scope=ctx.scope,
            objective_ref=self.objective_ref or ctx.scope.turn_id,
            invocation_id=ctx.invocation_id,
            tool_reference="explore_projects@1",
            tool_version=ctx.tool_version,
            observed_at=NOW,
            outcome="OK",
            context_refs=(ref,),
            entities=(
                EntityResolution(
                    query_fingerprint="a" * 64,
                    resolution="UNIQUE",
                    candidate_ref_ids=(PROJECT_REF,),
                    selected_ref_id=PROJECT_REF,
                ),
            ),
            facts=(
                ContextFact(ref_id=PROJECT_REF, field="project.name", value="Sao Mai Checkout"),
            ),
            coverage=(
                ReadCoverage(
                    requested=("overview",),
                    returned=("overview",),
                    status="COMPLETE",
                    query_fingerprint="a" * 64,
                ),
            ),
            source_content_refs=(SourceContent(ref_id=PROJECT_REF, text=narrative(129)),),
        )
        evidence = (
            ContextReference(
                reference_id=PROJECT_REF,
                organization_id=ctx.scope.organization_id,
                resource_type="PROJECT",
                resource_id=ref.resource_id,
                version=1,
                observed_at=NOW,
                fingerprint=ref.fingerprint,
            ),
        )
        self.allowed.extend(evidence)
        return BackendToolResult(output=obs, evidence=evidence)

    async def delegate(self, ctx: ToolInvocationContext, args: BaseModel) -> BackendToolResult:
        assert isinstance(args, DelegateAgentInputV2)
        risk = args.agent_id == AgentId.RISK
        rows = (self.risk_item,) if risk else self.work.evidence
        refs = tuple(
            ContextReference(
                reference_id=self.ref_id(row.resource_id, row.resource_type),
                organization_id=ctx.scope.organization_id,
                resource_type=row.resource_type,
                resource_id=row.resource_id,
                version=row.resource_version,
                observed_at=NOW,
                fingerprint="b" * 64,
            )
            for row in rows
        )
        self.allowed.extend(refs)
        stop = "STORED_RATIONALE_FALLBACK" if risk else "WORK_INVESTIGATION_VERIFIED"
        output = DelegateAgentOutputV2(
            agent_id=args.agent_id,
            agent_version="1.2.0" if risk else "1.5.0",
            child_agent_run_id=uuid5(ctx.invocation_id, "child"),
            status=AgentRunStatus.COMPLETED,
            resolved_action="risk.explain"
            if risk
            else "work.read_project"
            if self.case == "board24"
            else "work.answer_question",
            stop_reason=stop,
            summary=stop,
            evidence=refs,
            artifact_refs=refs if risk else (),
            typed_output=(self.risk if risk else self.work).model_dump(mode="json"),
            usage={"model_attempts_used": 2, "iterations_used": 2, "tool_calls_used": 2},
        )
        return BackendToolResult(output=output, evidence=refs)


def _unpack(table: dict[str, Any]) -> list[dict[str, Any]]:
    return [dict(zip(table["columns"], row, strict=True)) for row in table["rows"]]


def assert_checkout_tables(work: dict[str, Any], source: dict[str, Any]) -> None:
    """Check task and edge values by source reference after column encoding."""
    coverage = work["work_coverage"]
    data = deepcopy(work["typed_output"])
    tasks = _unpack(data["task_table"])
    edges = _unpack(data["dependency_table"])
    ids = {t["local_task"]: t["resource_id"] for t in tasks}
    assert len(ids) == len(tasks) == 10 and len(edges) == 11
    assert any(t["fields"].get("due_date") == "2026-12-22" for t in tasks)
    for task in tasks:
        task["resource_type"] = "TASK"
        for k in ("project_id", "is_assigned"):
            if "visible_tasks_" + k in coverage:
                task["fields"][k] = coverage["visible_tasks_" + k]
    for edge in edges:
        edge["resource_type"] = "DEPENDENCY"
        edge["fields"] = dict(
            predecessor_task_id=ids[edge["predecessor_local_task"]],
            successor_task_id=ids[edge["successor_local_task"]],
        )
    rows = [*tasks, *edges, *data["evidence"]]
    if "all_rows_observed_at" in coverage:
        for row in rows:
            row["observed_at"] = coverage["all_rows_observed_at"]
    blockers = [row["fields"] for row in rows if row["resource_type"] == "BLOCKER"]
    assert len(blockers) == 2 and sum(b["status"] == "OPEN" for b in blockers) == 1
    assert all(b["task_id"] in ids.values() for b in blockers)
    by_ref = {r["reference_id"]: r for r in rows}
    assert len(by_ref) == len(rows) == len(source["typed_output"]["evidence"])
    for original in source["typed_output"]["evidence"]:
        decoded = by_ref[original["reference_id"]]
        for key in ("resource_type", "resource_id", "resource_version", "observed_at", "fields"):
            assert decoded[key] == original[key]


def observe_projection(
    monkeypatch: pytest.MonkeyPatch,
    gateway: MockModelGateway,
    case: str,
    *,
    oversized: bool = False,
) -> Callable[[], None]:
    """Record the real fit attempts. No substituted limits or extra projections."""
    results: dict[str, Any] = {}
    sizes: list[int] = []
    prompts: list[int] = []
    measures: dict[str, int] = {}
    measure = history.model_history_bytes
    project = history._history_items  # pyright: ignore[reportPrivateUsage]

    def record(items: tuple[ToolItem, ...]) -> int:
        size = measure(items)
        # Component measurements (one tool result) are not complete fit attempts.
        if items and items[0].kind == "message":
            sizes.append(size)
        return size

    def system(items: tuple[ToolItem, ...]) -> int:
        size = measure(items)
        if len(items) == 1 and items[0].role == "system":
            prompts.append(size)
        return size

    def trace(units: list[tuple[int, tuple[ToolItem, ...]]], **kw: Any) -> Any:
        sizes.clear()
        measures.clear()
        results.clear()
        items = tuple(item for _, group in units for item in group)
        measures.update(
            limit=kw["diagnostics"].effective_limit_bytes,
            refs=len(set(kw["refs"])) + len(set(kw["evidence"])),
            items=len(items),
            raw=measure(items),
        )
        for item in items:
            if item.kind == "tool_result" and item.call_id:
                key = item.call_id.rstrip("0")
                measures[key] = measure((item,))
                results[key] = item.content
        return project(units, **kw)

    monkeypatch.setattr(history, "_history_items", trace)
    monkeypatch.setattr(history, "model_history_bytes", record)
    monkeypatch.setattr(runner, "model_history_bytes", system)

    def check() -> None:
        last = gateway.step_requests[-1]
        schemas = sum(len(t.model_dump_json(exclude_none=True).encode()) for t in last.tools)
        measures.update(
            prompt=prompts[-1],
            schema=schemas,
            final=sizes[-1],
            remaining=measures["limit"] - sizes[-1],
            requests=len(gateway.step_requests),
        )
        if not oversized:
            for item in last.items:
                if item.kind == "tool_result" and item.call_id:
                    measures[item.call_id.rstrip("0") + "_sent"] = measure((item,))
        print(case, measures)
        assert measures["limit"] + schemas + prompts[-1] + 512 == 48000
        assert measures["items"] < 48 and measures["refs"] < 64 and measures["raw"] < 48000
        assert sizes[0] == measures["raw"]
        coverage = results["work"]["work_coverage"]
        counts = {"TASK": 10, "DEPENDENCY": 11}
        if case == "scores":
            counts["RISK_CONTEXT"] = 3
            evidence = results["work"]["typed_output"]["evidence"]
            assert (
                sum(
                    row["fields"].get("state") == "READY" and row["fields"].get("score") == "72"
                    for row in evidence
                )
                == 3
            )
        else:
            counts["BLOCKER"] = 2
        if case == "board24":
            counts["PROJECT"] = 1
        assert coverage["returned_by_type"] == counts
        assert coverage["visible_task_counts"]["overdue"] == 6
        assert "visible_project_paths" in coverage
        if case.startswith("board"):
            assert results["risk"]["stop_reason"] == "STORED_RATIONALE_FALLBACK"
            assert results["risk"]["typed_output"]["score"] == "72"
        if oversized:
            assert 0 < measures["limit"] < sizes[-1] < sizes[0]
            assert len(gateway.step_requests) == (2 if case == "scores" else 3)
            return
        gateway.assert_complete()
        assert len(gateway.step_requests) == (4 if case.startswith("board") else 3)
        if case in ("work", "utf8"):
            assert measures["remaining"] >= 0
            assert last.items[-1].content == results["work"]
        else:
            assert sizes[-1] <= measures["limit"] < sizes[0]
            visible: dict[str, Any] = {
                i.call_id.rstrip("0"): i.content for i in last.items if i.call_id
            }
            assert measures["work_sent"] < measures["work"]
            work = visible["work"]
            assert work["work_coverage"]["returned_by_type"] == counts
            assert work["work_coverage"]["visible_task_counts"] == coverage["visible_task_counts"]
            if case == "scores":
                assert work["work_coverage"]["visible_task_risk"] == {
                    "tasks": 10,
                    "ready_with_score": 3,
                    "checked_without_score": 0,
                    "unchecked": 7,
                }
                tasks = [
                    row
                    for row in work["typed_output"]["evidence"]
                    if row["resource_type"] == "TASK"
                ]
                assert (
                    len({row["reference_id"] for row in tasks if not row["risk_context_in_call"]})
                    == 7
                )
            if "task_table" in work["typed_output"]:
                assert_checkout_tables(work, results["work"])
            else:
                for before, after in zip(
                    results["work"]["typed_output"]["evidence"],
                    work["typed_output"]["evidence"],
                    strict=True,
                ):
                    for key in (
                        "fields",
                        "reference_id",
                        "resource_id",
                        "resource_type",
                        "resource_version",
                    ):
                        assert before[key] == after[key]
            if case.startswith("board"):
                assert measures["risk_sent"] < measures["risk"]
                risk = visible["risk"]
                assert risk["evidence"] == results["risk"]["evidence"]
                assert risk["stop_reason"] == "STORED_RATIONALE_FALLBACK"
                for key, original in results["risk"]["typed_output"].items():
                    if key != "explanation":
                        assert risk["typed_output"][key] == original

    return check
