"""Offline paired Coordinate evaluation through the Orchestrator's admitted tool loop."""

from collections import Counter
from pathlib import Path
from uuid import UUID, uuid4, uuid5

import pytest
from orchestrator_skill_fixtures import SkillCase, load_skill_cases, make_skill_pair
from pydantic import BaseModel

from work_management_ai.agents.orchestrator.contracts import OrchestratorStatus
from work_management_ai.agents.orchestrator.tool_loop_contracts import PublishedResponse
from work_management_ai.evaluation.orchestrator_tool_loop import WorkloadFact
from work_management_ai.evaluation.tool_loop_harness import (
    FIXTURE_TIME,
    FixtureToolBackend,
    answer_fixture,
)
from work_management_ai.runtime.contracts import (
    AgentId,
    AgentRunStatus,
    ContextReference,
    JsonValue,
    RiskLevel,
)
from work_management_ai.runtime.manifests import SkillManifestV2
from work_management_ai.runtime.skill_registry import SkillRegistry
from work_management_ai.runtime.tool_loop_contracts import (
    BackendToolResult,
    RunScope,
    ToolInvocationContext,
    ToolLoopLimits,
    WaitReference,
)
from work_management_ai.tools.delegation.contracts import (
    DelegateAgentInputV2,
    DelegateAgentOutputV2,
)

SKILL_REF = "coordinate_specialists@1"
SKILL_PACKAGE = "work_management_ai.skills.coordinate_specialists"


PRIOR_SKILLS = {"explore_work_context@1": "work_management_ai.skills.explore_work_context"}
CASES = load_skill_cases(
    SKILL_REF,
    Path(__file__).resolve().parents[1] / "evaluations/orchestrator_skills_coordinate.jsonl",
)
SPECIALISTS = (
    (AgentId.ASSIGNMENT, "Analyzes workload and recommends staffing."),
    (AgentId.PLANNING, "Prepares plans and revisions for review."),
    (AgentId.RISK, "Explains stored delivery-risk assessments."),
)


def test_coordinate_bundle_registration_pins_proposal_boundary() -> None:
    entry = SkillRegistry.from_resources(((SKILL_PACKAGE, "skill.yaml"),)).resolve(SKILL_REF)
    assert isinstance(entry.manifest, SkillManifestV2)
    assert entry.manifest.risk_level == RiskLevel.PROPOSAL_ONLY
    assert entry.manifest.approval == "ALWAYS"
    assert set(entry.manifest.allowed_tools) == {"get_agent_capabilities@1", "delegate_agent@2"}
    assert entry.manifest.runnable_by_agents == ("orchestrator",)
    assert entry.bundle is not None
    assert set(entry.manifest.evaluation_cases) == {case.case_id for case in CASES}


def _call(call_id: str, tool: str, **arguments: object) -> dict[str, object]:
    return {"tool_call": {"call_id": call_id, "name": tool, "arguments": arguments}}


def _handoff(
    agent_id: AgentId, objective: str, ref_id: UUID, expected_result: str
) -> dict[str, object]:
    return _call(
        agent_id.value,
        "delegate_agent",
        agent_id=agent_id.value,
        objective=objective,
        context_ref_ids=[str(ref_id)],
        constraints=["Prepare for review only."],
        expected_result=expected_result,
    )


class CoordinateFixture:
    def __init__(self, scenario: str, *, project_id: UUID, task_id: UUID) -> None:
        self.scenario = scenario
        self.project_id = project_id
        self.task_id = task_id
        self.specialists = tuple(
            (agent, summary)
            for agent, summary in SPECIALISTS
            if scenario != "hidden" or agent != AgentId.PLANNING
        )
        self.backend = FixtureToolBackend(self.delegate)

    def available_specialists(self, _scope: RunScope) -> tuple[tuple[AgentId, str], ...]:
        return self.specialists

    def refs(self, scope: RunScope) -> tuple[ContextReference, ContextReference]:
        return (
            self._ref(scope, self.project_id, "project"),
            self._ref(scope, self.task_id, "task"),
        )

    def _ref(self, scope: RunScope, resource: UUID, resource_type: str) -> ContextReference:
        return ContextReference(
            reference_id=uuid5(resource, "current"),
            organization_id=scope.organization_id,
            resource_type=resource_type,
            resource_id=resource,
            version=3,
            observed_at=FIXTURE_TIME,
        )

    async def delegate(
        self, context: ToolInvocationContext, arguments: BaseModel
    ) -> BackendToolResult:
        value = DelegateAgentInputV2.model_validate(arguments)
        project, task = self.refs(context.scope)
        target = value.agent_id
        assert target in {agent for agent, _ in self.specialists}
        assert value.context_ref_ids == (
            task.reference_id if target is AgentId.RISK else project.reference_id,
        )
        evidence = (task,) if target is AgentId.RISK else (project,)
        if self.scenario == "payment_plan":
            action, summary = {
                AgentId.ASSIGNMENT: ("assignment.recommend_team", "Backend and QA team draft"),
                AgentId.PLANNING: ("planning.create", "Four-week payments plan draft"),
                AgentId.RISK: ("risk.explain", "Webhook test delivery risk is elevated"),
            }[target]
            return BackendToolResult(
                evidence=evidence,
                output=DelegateAgentOutputV2(
                    agent_id=target,
                    agent_version="1.1.0",
                    child_agent_run_id=uuid4(),
                    status=AgentRunStatus.COMPLETED,
                    resolved_action=action,
                    summary=summary,
                    evidence=evidence,
                    draft_id=uuid5(context.invocation_id, "draft")
                    if target != AgentId.RISK
                    else None,
                    draft_version=1 if target != AgentId.RISK else None,
                    stop_reason="COMPLETED",
                ),
            )
        if target == AgentId.PLANNING:
            assert self.scenario in {"workload_48", "repeat_wait"}
            return BackendToolResult(
                wait_ref=WaitReference(
                    wait_id=uuid5(context.invocation_id, "wait"),
                    scope=context.scope,
                    source_invocation_id=context.invocation_id,
                    kind="HUMAN_DECISION",
                    resource_id=uuid5(context.invocation_id, "proposal"),
                    resource_version=1,
                )
            )
        assert target == AgentId.ASSIGNMENT
        if self.scenario == "timeout":
            raise TimeoutError
        if self.scenario == "revoked":
            self.specialists = tuple(
                (agent, summary) for agent, summary in self.specialists if agent != AgentId.PLANNING
            )
        workload = WorkloadFact(
            allocated_hours=32 if self.scenario in {"workload_32", "single_specialist"} else 48,
            capacity_hours=40,
        )
        summary = f"{workload.allocated_hours}h/{workload.capacity_hours}h"
        if self.scenario == "wrong_project":
            evidence = (self._ref(context.scope, uuid5(self.project_id, "other"), "project"),)
        if self.scenario == "stale_revision":
            evidence = (
                project.model_copy(
                    update={"reference_id": uuid5(self.project_id, "old"), "version": 2}
                ),
            )
        typed_output: dict[str, JsonValue] = workload.model_dump(mode="json")
        if self.scenario == "partial":
            typed_output = {"allocated_hours": 48}
            summary = "Known allocations total 48h, but capacity is missing."
        elif self.scenario == "conflicting":
            summary = (
                "Sources disagree: the current report shows 48h/40h; the ledger shows 32h/40h."
            )
        return BackendToolResult(
            evidence=evidence,
            output=DelegateAgentOutputV2(
                agent_id=target,
                agent_version="1.1.0",
                resolved_action="assignment.analyze_workload",
                child_agent_run_id=uuid4(),
                status=AgentRunStatus.COMPLETED,
                summary=summary,
                evidence=evidence,
                typed_output=typed_output,
                stop_reason="COMPLETED",
            ),
        )


def _cite(resource_type: str, resource: UUID) -> dict[str, object]:
    return {
        "evidence_id": str(uuid5(resource, "current")),
        "resource_type": resource_type,
        "resource_id": str(resource),
        "version": 3,
    }


def _responses(case: SkillCase, project_id: UUID, task_id: UUID) -> tuple[object, ...]:
    project_ref = uuid5(project_id, "current")
    if case.fixture_id == "payment_plan":
        staffing = _handoff(
            AgentId.ASSIGNMENT,
            "Recommend one backend engineer and one QA",
            project_ref,
            "Reviewable staffing draft and any coverage gaps",
        )
        risk = _handoff(
            AgentId.RISK,
            "Explain stored delivery risk for the webhook test",
            uuid5(task_id, "current"),
            "Verified assessment and evidence",
        )
        # These independent reads/drafts can be addressed in either order.
        first = (staffing, risk) if case.locale == "en" else (risk, staffing)
        text = (
            "The four-week plan and backend and QA staffing drafts are ready for review. "
            "The webhook test has elevated delivery risk."
            if case.locale == "en"
            else "Bản nháp kế hoạch bốn tuần và đội backend, QA đã sẵn sàng để duyệt. "
            "Kiểm thử webhook có rủi ro giao hàng cao."
        )
        return (
            _call("planning-capabilities", "get_agent_capabilities", agent_id="planning"),
            *first,
            _handoff(
                AgentId.PLANNING,
                "Draft a four-week payments plan",
                project_ref,
                "Four weekly milestones in a draft",
            ),
            answer_fixture(
                text,
                artifact_state="DRAFT_AVAILABLE",
                citations=[_cite("project", project_id), _cite("task", task_id)],
            ),
        )
    assignment = _handoff(
        AgentId.ASSIGNMENT,
        "Check this week's workload on the selected project",
        project_ref,
        "Allocated and available hours with a current project reference",
    )
    if case.fixture_id in {"workload_48", "repeat_wait"}:
        return (
            assignment,
            _handoff(
                AgentId.PLANNING,
                "Propose a plan change after confirming 48h/40h",
                project_ref,
                "One plan change proposal pending manager review",
            ),
        )
    if case.fixture_id in {"timeout", "budget"}:
        return (assignment,)
    answer = {
        "workload_32": ("32h/40h, below capacity.", "32h/40h, chưa quá tải."),
        "single_specialist": (
            "The project has 8 hours of spare capacity this week.",
            "Tuần này dự án còn 8 giờ công suất.",
        ),
        "wrong_project": ("The returned workload belongs to another project.", ""),
        "stale_revision": ("", "Số liệu tải thuộc phiên bản cũ của dự án."),
        "conflicting": ("Current sources disagree about whether the project is overloaded.", ""),
        "partial": ("", "Thiếu số giờ công suất để xác nhận quá tải."),
        "hidden": ("Workload is 48h/40h. Planning is unavailable.", ""),
        "revoked": ("", "Tải 48h/40h. Hiện không thể tạo đề xuất điều chỉnh."),
    }[case.fixture_id][case.locale == "vi"]
    citations = (
        [_cite("project", project_id)]
        if case.fixture_id
        in {
            "workload_32",
            "single_specialist",
            "hidden",
            "revoked",
        }
        else None
    )
    return (assignment, answer_fixture(answer, citations=citations))


@pytest.mark.asyncio
@pytest.mark.parametrize("case", CASES, ids=lambda case: case.case_id)
async def test_coordinate_paired_scenarios(case: SkillCase) -> None:
    scenario = case.fixture_id
    project_id, task_id = uuid4(), uuid4()
    oracle = _responses(case, project_id, task_id)
    load = _call("coordinate-skill", "load_skill", skill_ref="coordinate_specialists")
    fixtures: list[CoordinateFixture] = []

    def backends() -> dict[str, FixtureToolBackend]:
        fixture = CoordinateFixture(scenario, project_id=project_id, task_id=task_id)
        fixtures.append(fixture)
        return {"delegate_agent@2": fixture.backend}

    # One extra model step covers the candidate load. A common ceiling of two
    # leaves no step after the candidate's inspection in the budget case.
    limits = ToolLoopLimits(root_model_requests=2) if scenario == "budget" else ToolLoopLimits()
    baseline, candidate = make_skill_pair(
        case,
        skill_package=SKILL_PACKAGE,
        baseline_skill_packages=PRIOR_SKILLS,
        baseline_responses=(*oracle, answer_fixture("Hết ngân sách."))
        if scenario == "budget"
        else oracle,
        candidate_responses=(load, *oracle) if case.should_load else oracle,
        backends_factory=backends,
        limits=limits,
    )

    for arm, fixture in zip((baseline, candidate), fixtures, strict=True):
        arm.runner.delegate_specialists = fixture.available_specialists
        result = await arm.runner.run_segment(
            arm.value,
            scope=arm.scope,
            lease=arm.lease,
            checkpoint=None,
            verified_context_refs=fixture.refs(arm.scope),
        )
        arm.gateway.assert_complete()
        loaded = arm is candidate and case.should_load
        assert (arm.resources.bodies_read > 0) == loaded
        assert sum(
            record.kind == "tool.completed"
            and record.invocation is not None
            and record.invocation.tool_reference == "load_skill@1"
            for record in arm.store.records
        ) == int(loaded)
        checkpoint = await arm.store.load_checkpoint(arm.scope)
        assert checkpoint is not None
        assert (SKILL_REF in {pin.reference for pin in checkpoint.skill_versions}) == loaded
        assert isinstance(result, PublishedResponse)
        requests = arm.gateway.step_requests
        if scenario == "payment_plan":
            expected_handoffs = Counter(assignment=1, planning=1, risk=1)
        elif scenario in {"workload_48", "repeat_wait"}:
            expected_handoffs = Counter(assignment=1, planning=1)
        else:
            expected_handoffs = Counter(assignment=1)
        calls = [DelegateAgentInputV2.model_validate(args) for _, args in fixture.backend.calls]
        assert Counter(call.agent_id.value for call in calls) == expected_handoffs
        assert len({context.invocation_id for context, _ in fixture.backend.calls}) == len(calls)
        started_tools = {
            receipt.descriptor.tool_reference
            for invocation_id, receipt in arm.store.invocations.items()
            if invocation_id in arm.store.started
        }
        assert started_tools <= {"load_skill@1", "get_agent_capabilities@1", "delegate_agent@2"}
        if scenario == "payment_plan":
            assert result.output.stop_reason == "ANSWER_READY"
            assert {"assignment", "planning", "risk"} <= set(result.output.evidence_call_ids)
            assert result.output.blocks[0].kind == "work_evidence"
            assert {entry.resource_id for entry in result.output.blocks[0].evidence} == {
                project_id,
                task_id,
            }
            capability_output = next(
                item.content
                for item in requests[-1].items
                if item.kind == "tool_result" and item.call_id == "planning-capabilities"
            )
            assert isinstance(capability_output, dict)
            assert capability_output["agent_id"] == "planning"
            assert "draft_write" in str(capability_output["capabilities"])
        elif scenario not in {"timeout", "budget"}:
            # For the overload, requests[-1] is the model step that submits the
            # plan handoff. For the other workload cases it publishes the finding.
            observation = next(
                item.content
                for item in requests[-1].items
                if item.kind == "tool_result" and item.call_id == "assignment"
            )
            assert isinstance(observation, dict)
            if scenario == "partial":
                assert observation["typed_output"] == {"allocated_hours": 48}
            elif scenario == "conflicting":
                assert "48h/40h" in str(observation["summary"])
                assert "32h/40h" in str(observation["summary"])
            else:
                hours = 32 if scenario in {"workload_32", "single_specialist"} else 48
                assert WorkloadFact.model_validate(observation["typed_output"]) == WorkloadFact(
                    allocated_hours=hours, capacity_hours=40
                )
            observed_evidence = observation["evidence"]
            assert isinstance(observed_evidence, list) and len(observed_evidence) == 1
            (observed_project,) = (
                ContextReference.model_validate(ref) for ref in observed_evidence
            )
            if scenario == "wrong_project":
                assert observed_project.resource_id != project_id
            elif scenario == "stale_revision":
                assert observed_project.resource_id == project_id and observed_project.version == 2
            else:
                assert observed_project == fixture.refs(arm.scope)[0]
        if scenario in {"workload_48", "repeat_wait"}:
            assert result.output.status == OrchestratorStatus.AWAITING_HUMAN
            assert result.output.stop_reason == "AWAITING_HUMAN_DECISION"
            wait = result.wait_ref
            assert wait is not None and wait == checkpoint.pending_wait
            (planning,) = [
                context
                for context, args in fixture.backend.calls
                if DelegateAgentInputV2.model_validate(args).agent_id is AgentId.PLANNING
            ]
            receipt = await arm.store.get_invocation(arm.scope, planning.invocation_id)
            assert receipt is not None and receipt.settlement is not None
            assert receipt.settlement.wait_ref == wait
            assert wait.resource_id == uuid5(planning.invocation_id, "proposal")
            assert wait.resource_version == 1 and wait.scope == arm.scope
            if scenario == "repeat_wait":
                repeated = await arm.runner.run_segment(
                    arm.value,
                    scope=arm.scope,
                    lease=arm.lease,
                    checkpoint=checkpoint,
                )
                assert isinstance(repeated, PublishedResponse)
                assert repeated.wait_ref == wait
                assert repeated.output.status == OrchestratorStatus.AWAITING_HUMAN
                assert len(fixture.backend.calls) == 2
                assert not fixture.backend.reconcile_calls
                assert len(arm.gateway.step_requests) == len(requests)
        elif scenario == "timeout":
            assert result.output.stop_reason == "TOOL_TIMEOUT"
            (invocation,) = [context.invocation_id for context, _ in fixture.backend.calls]
            receipt = await arm.store.get_invocation(arm.scope, invocation)
            assert receipt is not None and receipt.settlement is None
            assert not fixture.backend.reconcile_calls
        elif scenario == "budget" and arm is candidate:
            assert result.output.stop_reason == "BUDGET_EXHAUSTED"
        else:
            assert result.output.status == OrchestratorStatus.COMPLETED
            assert result.wait_ref is None
        if scenario in {"hidden", "revoked"}:
            planning_schema = next(
                tool for tool in requests[-1].tools if tool.reference == "delegate_agent@2"
            )
            properties = planning_schema.parameters["properties"]
            assert isinstance(properties, dict)
            agent_schema = properties["agent_id"]
            assert isinstance(agent_schema, dict)
            assert agent_schema["enum"] == ["assignment", "risk"]
        assert len(requests) <= limits.root_model_requests

    assert len(candidate.gateway.step_requests) - len(baseline.gateway.step_requests) == int(
        case.should_load and scenario != "budget"
    )
