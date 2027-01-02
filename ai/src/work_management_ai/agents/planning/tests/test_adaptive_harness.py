from __future__ import annotations

import json
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Literal
from uuid import uuid4

import pytest
from pydantic import BaseModel

from work_management_ai.agents.planning import contracts
from work_management_ai.agents.planning.contracts import PlanningAgentOutput, PlanningOperation
from work_management_ai.agents.planning.exploration import (
    choice_messages,
    exploration_summary,
    remaining_moves_miss_deadline,
)
from work_management_ai.agents.planning.harness import PlanningAgentHarness
from work_management_ai.agents.retrieve.contracts import GroundedSummary
from work_management_ai.agents.retrieve.tests.fixtures import source
from work_management_ai.model_gateway.contracts import (
    StructuredModelRequest,
    StructuredModelResponse,
)
from work_management_ai.model_gateway.mock import MockModelGateway
from work_management_ai.runtime.contracts import (
    AgentHandoffV2,
    AgentRunStatus,
    ContextReference,
    DelegationBrief,
    GoalDirectedAgentResult,
    InteractionOutcome,
    ResolvedActorContext,
)
from work_management_ai.schemas.adaptive_planning import PlanningDraftV2
from work_management_ai.schemas.progressive_planning import DraftBinding
from work_management_ai.tools.planning.exploration import (
    Candidate,
    ExplorationInput,
    ExplorationResult,
    MemberLoad,
    Trial,
)
from work_management_ai.tools.planning.simulation import (
    MoveCheck,
    SimulationInput,
    SimulationResult,
    WeeklyChange,
)
from work_management_ai.workflows.planning.adaptive_materialization import SharedPlanOutline

from .test_harness import (
    RecordingToolExecutor,
    StaticActorResolver,
    _actor,  # pyright: ignore[reportPrivateUsage]
    _handoff,  # pyright: ignore[reportPrivateUsage]
    _output,  # pyright: ignore[reportPrivateUsage]
    _tool_result,  # pyright: ignore[reportPrivateUsage]
)

if TYPE_CHECKING:
    from work_management_ai.runtime.specialist_retrieval import (
        RetrieveEvidenceRequest,
        SpecialistEvidenceResult,
    )


class _AdaptiveApplication:
    def __init__(self, output: PlanningAgentOutput, *, denied: bool = False) -> None:
        self.output = output
        self.denied = denied
        self.reads: list[contracts.AdaptivePlanningGoal] = []
        self.effects: list[contracts.AdaptivePlanningGoal] = []
        self.source_reads: list[AgentHandoffV2] = []
        self.bound: contracts.AdaptivePlanningGoal | None = None
        self.question: str | None = None
        self.source_text = "The Manager's verified original turn."
        self.assessment_outline: SharedPlanOutline | None = None
        self.assessment_brief: str | None = None
        self.edit_base: tuple[DraftBinding, PlanningDraftV2] | None = None
        self.project_facts: contracts.PlanningProjectFacts | None = None
        self.project_context_available = False

    def can_read_project_context(self) -> bool:
        return self.project_context_available

    async def edit_target(
        self, handoff: AgentHandoffV2, goal: contracts.AdaptivePlanningGoal
    ) -> tuple[DraftBinding, PlanningDraftV2]:
        assert goal.target in handoff.context_references and self.edit_base is not None
        return self.edit_base

    async def verify(self, handoff: AgentHandoffV2) -> None:
        if self.denied:
            raise ValueError("DELEGATION_CONTEXT_DENIED")

    async def read(self, handoff: AgentHandoffV2) -> str:
        self.source_reads.append(handoff)
        return self.source_text

    async def bound_goal(self, handoff: AgentHandoffV2) -> contracts.AdaptivePlanningGoal | None:
        return self.bound

    async def explain(
        self, handoff: AgentHandoffV2, goal: contracts.AdaptivePlanningGoal
    ) -> contracts.AdaptivePlanningReceipt:
        self.reads.append(goal)
        assert goal.target is not None
        return contracts.AdaptivePlanningReceipt(
            output=self.output,
            evidence=(goal.target,),
            assessment_outline=self.assessment_outline,
            assessment_brief=self.assessment_brief,
            project_facts=self.project_facts,
        )

    async def execute(
        self, handoff: AgentHandoffV2, goal: contracts.AdaptivePlanningGoal
    ) -> contracts.AdaptivePlanningReceipt:
        if self.question:
            return contracts.AdaptivePlanningReceipt(question=self.question)
        self.effects.append(goal)
        return contracts.AdaptivePlanningReceipt(output=self.output)


def _adaptive_handoff(
    actor: ResolvedActorContext,
    refs: tuple[ContextReference, ...] = (),
    *,
    version: str = "2.0.0",
) -> AgentHandoffV2:
    legacy = _handoff(actor, operation=PlanningOperation.CREATE)
    return AgentHandoffV2.model_validate(
        {
            **legacy.model_dump(
                exclude={"schema_version", "typed_input", "objective", "capability"}
            ),
            "target_agent_version": version,
            "locale": "en",
            "timezone": "UTC",
            "source_turn_ref": uuid4(),
            "context_references": refs,
            "brief": DelegationBrief(
                objective="A model summary", expected_result="Planning result"
            ),
        }
    )


def _adaptive_harness(
    actor: ResolvedActorContext,
    app: _AdaptiveApplication,
    *,
    intent: str,
    target_version: int | None = None,
    edit: dict[str, object] | None = None,
    project: dict[str, object] | None = None,
) -> PlanningAgentHarness:
    return PlanningAgentHarness(
        model_gateway=MockModelGateway(
            fixtures={
                "planning_agent.en.adaptive_goal_intake": {
                    "operation": intent,
                    **({"target_version": target_version} if target_version is not None else {}),
                    **({"read_project_context": project} if project is not None else {}),
                },
                **({"planning_agent.en.adaptive_edit_scope": edit} if edit is not None else {}),
            }
        ),
        tool_executor=RecordingToolExecutor(_tool_result(_output(PlanningOperation.CREATE))),
        actor_resolver=StaticActorResolver(actor),
        goal_access=app,
        source_turns=app,
        adaptive_planning=app,
    )


def _planning_ref(actor: ResolvedActorContext, kind: str, version: int) -> ContextReference:
    return ContextReference(
        reference_id=uuid4(),
        organization_id=actor.organization_id,
        resource_type=kind,
        resource_id=uuid4(),
        version=version,
        observed_at=datetime.now(UTC),
        freshness_required=False,
    )


def _queued_output(operation: PlanningOperation) -> PlanningAgentOutput:
    return PlanningAgentOutput(
        operation=operation,
        workflow_run_id=uuid4(),
        workflow_status="QUEUED",
        proposal_id=None,
        approval_id=None,
        awaiting="NONE",
        public_summary="Planning is queued.",
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["legacy", "bound", "limited"])
async def test_adaptive_read_explains_exact_history_without_mutating(mode: str) -> None:
    actor = _actor()
    old = _planning_ref(actor, "planning_proposal", 2)
    app = _AdaptiveApplication(
        PlanningAgentOutput(
            operation=PlanningOperation.EXPLAIN,
            workflow_run_id=uuid4(),
            workflow_status="WAITING_FOR_DECISION",
            proposal_id=old.resource_id,
            proposal_version=2,
            approval_id=None,
            awaiting="NONE",
            public_summary="Proposal version 2 retained the original pilot date.",
        )
    )

    latest = old.model_copy(update={"reference_id": uuid4(), "version": 3})
    if mode == "legacy":
        result = await _adaptive_harness(actor, app, intent="EXPLAIN", target_version=2).run(
            _adaptive_handoff(actor, (latest, old))
        )
    else:
        handoff = _adaptive_handoff(actor, (latest, old), version="2.5.0")
        research = _PlanningResearch(actor)
        if mode == "bound":
            app.bound = contracts.AdaptivePlanningGoal(
                operation=PlanningOperation.EXPLAIN, target=old, source_text="Explain version 2"
            )
        handoff = handoff.model_copy(
            update={
                "budget": handoff.budget.model_copy(
                    update={"max_tool_calls": 1, "max_model_attempts": 1}
                )
            }
        )
        gateway = _PlanningResearchModel(
            {
                "planning_agent.en.adaptive_goal_intake": {
                    "operation": "CREATE" if mode == "bound" else "EXPLAIN",
                    "target_version": 2,
                }
            }
        )
        result = await _research_harness(actor, app, research, gateway).run(handoff)
        assert not research.reads and not research.publications
        assert result.tool_calls_used == 1
        assert len(gateway.requests) == int(mode == "limited")
        assert not any(offers_web for _, offers_web, _ in gateway.requests)

    assert isinstance(result, GoalDirectedAgentResult)
    assert result.resolved_action == "planning.explain"
    assert result.interaction_outcome is InteractionOutcome.RESULT_READY
    assert result.typed_output["proposal_version"] == 2
    assert result.evidence == (old,)
    assert app.reads[0].target == old
    assert not app.effects


@pytest.mark.asyncio
async def test_adaptive_ambiguous_draft_selection_asks_once_without_mutating() -> None:
    actor = _actor()
    refs = tuple(_planning_ref(actor, "planning_draft", 1) for _ in range(2))
    app = _AdaptiveApplication(_queued_output(PlanningOperation.UPDATE_DRAFT))

    result = await _adaptive_harness(actor, app, intent="UPDATE_DRAFT").run(
        _adaptive_handoff(actor, refs)
    )

    assert result.interaction_outcome is InteractionOutcome.NEEDS_INPUT
    question = result.typed_output["question"]
    assert isinstance(question, str) and question.count("?") == 1
    assert not app.effects
    assert not app.reads


@pytest.mark.asyncio
async def test_adaptive_create_passes_original_turn_to_worker() -> None:
    actor = _actor()
    handoff = _adaptive_handoff(actor)
    handoff = handoff.model_copy(
        update={
            "budget": handoff.budget.model_copy(
                update={"max_input_tokens": 0, "max_output_tokens": 0}
            )
        }
    )
    app = _AdaptiveApplication(_queued_output(PlanningOperation.CREATE))

    result = await _adaptive_harness(actor, app, intent="CREATE").run(handoff)

    assert isinstance(result, GoalDirectedAgentResult)
    assert result.status is AgentRunStatus.QUEUED
    assert result.resolved_action == "planning.create"
    assert app.source_reads == [handoff]
    assert len(app.effects) == 1
    assert app.effects[0].source_text == "The Manager's verified original turn."


@pytest.mark.asyncio
async def test_adaptive_create_can_request_verified_project_capacity() -> None:
    actor = _actor()
    ref = _planning_ref(actor, "project", 3)
    app = _AdaptiveApplication(_queued_output(PlanningOperation.CREATE))
    app.project_context_available = True
    result = await _adaptive_harness(
        actor,
        app,
        intent="CREATE",
        project={
            "project_reference_id": str(ref.reference_id),
            "include_team": True,
        },
    ).run(_adaptive_handoff(actor, (ref,)))
    assert result.status is AgentRunStatus.QUEUED
    assert app.effects[0].project_context == contracts.PlanningProjectRequest(
        project_reference_id=ref.reference_id, include_team=True
    )


@pytest.mark.asyncio
async def test_adaptive_create_reads_unique_project_team_context_by_default() -> None:
    actor = _actor()
    ref = _planning_ref(actor, "project", 3)
    app = _AdaptiveApplication(_queued_output(PlanningOperation.CREATE))
    app.project_context_available = True

    result = await _adaptive_harness(actor, app, intent="CREATE").run(
        _adaptive_handoff(actor, (ref,))
    )

    assert result.status is AgentRunStatus.QUEUED
    assert app.effects[0].project_context == contracts.PlanningProjectRequest(
        project_reference_id=ref.reference_id, include_team=True
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", [PlanningOperation.UPDATE_DRAFT, PlanningOperation.REVISE])
@pytest.mark.parametrize("in_scope", [True, False])
async def test_adaptive_chat_edit_is_bound_to_current_draft_scope(
    operation: PlanningOperation, in_scope: bool
) -> None:
    actor = _actor()
    is_draft = operation is PlanningOperation.UPDATE_DRAFT
    ref = _planning_ref(actor, "planning_draft" if is_draft else "planning_proposal", 2)
    binding = DraftBinding(
        draft_id=ref.resource_id if is_draft else uuid4(), draft_version=2, fingerprint="a" * 64
    )
    app = _AdaptiveApplication(_queued_output(operation))
    app.source_text = "Change the draft objective to a two-week pilot."
    app.edit_base = (
        binding,
        PlanningDraftV2.model_validate(
            {
                "schema_version": "planning-draft.v2",
                "objective": {
                    "value": "One-week pilot",
                    "status": "USER_STATED",
                    "source_refs": ["brief:1"],
                },
            }
        ),
    )
    chosen = str(binding.draft_id if in_scope else uuid4())
    result = await _adaptive_harness(
        actor,
        app,
        intent=operation.value,
        edit={
            "scope": {
                "target_ids": [chosen],
                "operations": ["update_objective"],
                "field_masks": {chosen: ["objective"]},
            },
        },
    ).run(_adaptive_handoff(actor, (ref,)))
    if in_scope:
        assert result.status is AgentRunStatus.QUEUED
        (goal,) = app.effects
        assert goal.source_text == app.source_text and goal.target == ref
        assert goal.edit_scope is not None and goal.edit_scope.target_ids == (binding.draft_id,)
    else:
        assert result.interaction_outcome is InteractionOutcome.NEEDS_INPUT
        assert not app.effects


@pytest.mark.asyncio
@pytest.mark.parametrize(("role", "denied"), [("EMPLOYEE", False), ("MANAGER", True)])
async def test_adaptive_rejects_revoked_actor_or_unverified_reference(
    role: Literal["EMPLOYEE", "MANAGER"], denied: bool
) -> None:
    actor = _actor(role)
    draft = _planning_ref(actor, "planning_draft", 1)
    app = _AdaptiveApplication(_queued_output(PlanningOperation.UPDATE_DRAFT), denied=denied)

    result = await _adaptive_harness(actor, app, intent="UPDATE_DRAFT").run(
        _adaptive_handoff(actor, (draft,))
    )

    assert result.status is AgentRunStatus.FAILED
    assert not app.source_reads
    assert not app.effects


@pytest.mark.asyncio
@pytest.mark.parametrize("granted", [True, False])
async def test_adaptive_card_uses_only_its_verified_binding(granted: bool) -> None:
    actor = _actor()
    old = _planning_ref(actor, "draft", 1)
    other = _planning_ref(actor, "draft", 3)
    handoff = _adaptive_handoff(actor, (old, other) if granted else (other,))
    app = _AdaptiveApplication(_queued_output(PlanningOperation.UPDATE_DRAFT))
    app.bound = contracts.AdaptivePlanningGoal(
        operation=PlanningOperation.UPDATE_DRAFT,
        target=old,
        source_text="Update this draft only.",
    )

    result = await _adaptive_harness(actor, app, intent="CREATE").run(handoff)

    assert isinstance(result, GoalDirectedAgentResult)
    assert result.model_attempts_used == 0
    assert not app.source_reads
    if granted:
        assert result.resolved_action == "planning.resume"
        assert app.effects == [app.bound]
    else:
        assert result.status is AgentRunStatus.FAILED
        assert not app.effects


@pytest.mark.asyncio
async def test_adaptive_application_question_has_no_workflow_wait() -> None:
    actor = _actor()
    draft = _planning_ref(actor, "draft", 1)
    app = _AdaptiveApplication(_queued_output(PlanningOperation.UPDATE_DRAFT))
    app.question = "Which fields should this change affect?"

    result = await _adaptive_harness(actor, app, intent="RESUME_INPUT").run(
        _adaptive_handoff(actor, (draft,))
    )

    assert result.interaction_outcome is InteractionOutcome.NEEDS_INPUT
    assert result.typed_output == {"question": app.question}
    assert not app.effects


@pytest.mark.asyncio
@pytest.mark.parametrize("assess", [True, False])
async def test_only_a_plan_assessment_uses_the_evaluate_skill(assess: bool) -> None:
    class AssessmentGateway(MockModelGateway):
        async def generate_structured[T: BaseModel](
            self, request: StructuredModelRequest[T]
        ) -> StructuredModelResponse[T]:
            if request.invocation_key.endswith(".assess_plan"):
                context = json.loads(request.messages[-1].content)
                assert context.get("original_brief") == original_brief
                assert context["request"] != original_brief
                assert context["outline"]["objective"] == "Publish the pilot"
                assert context["workspace_context"]["team"]["residual_hours"] == 18
            return await super().generate_structured(request)

    original_brief = "Run a pilot with 10 volunteers before publishing the course."
    actor = _actor()
    ref = _planning_ref(actor, "planning_draft", 2)
    app = _AdaptiveApplication(
        PlanningAgentOutput(
            operation=PlanningOperation.EXPLAIN,
            workflow_run_id=uuid4(),
            workflow_status="DRAFT_AVAILABLE",
            proposal_id=None,
            approval_id=None,
            awaiting="NONE",
            public_summary="Draft v2",
            draft_id=ref.resource_id,
            draft_version=2,
        )
    )
    app.assessment_outline = SharedPlanOutline(
        objective="Publish the pilot",
        scope_in=(),
        scope_out=(),
        success_criteria=(),
        deliverables=(),
        work_items=(),
        milestones=(),
        dependencies=(),
        review_checkpoints=(),
    )
    app.assessment_brief = original_brief
    app.project_context_available = True
    app.project_facts = contracts.PlanningProjectFacts(
        project_id=uuid4(),
        name="Course pilot",
        description=None,
        version=2,
        observed_at=datetime.now(UTC),
        team=contracts.PlanningTeamFacts(
            active_members=2,
            sampled_members=2,
            observed_skills=("Testing",),
            capacity_members=2,
            effective_hours=32,
            allocated_hours=14,
            residual_hours=18,
        ),
    )
    gateway = AssessmentGateway(
        fixtures={
            "planning_agent.en.adaptive_goal_intake": {"operation": "EXPLAIN", "assess": assess},
            **(
                {
                    "planning_agent.en.assess_plan": {
                        "summary": "The acceptance evidence is missing."
                    }
                }
                if assess
                else {}
            ),
        }
    )
    harness = PlanningAgentHarness(
        model_gateway=gateway,
        tool_executor=RecordingToolExecutor(_tool_result(_output(PlanningOperation.CREATE))),
        actor_resolver=StaticActorResolver(actor),
        goal_access=app,
        source_turns=app,
        adaptive_planning=app,
    )
    result = await harness.run(_adaptive_handoff(actor, (ref,), version="2.1.0"))

    assert isinstance(result, GoalDirectedAgentResult)
    assert result.typed_output["public_summary"] == (
        "The acceptance evidence is missing." if assess else "Draft v2"
    )
    assert result.model_attempts_used == (2 if assess else 1)
    assert result.evidence == (ref,) and not app.effects
    gateway.assert_complete()


_PUBLIC_TOPIC = "public accessibility checklist for course pilots"
_RESEARCH_CLAIM = "Schedule an accessibility review before the course pilot."


class _PlanningResearch:
    def __init__(
        self,
        actor: ResolvedActorContext,
        *,
        status: Literal["READY", "NOT_FOUND", "SCOPE_REQUIRED", "UNAVAILABLE"] = "READY",
        ready: bool = True,
        method: Literal["PAGE_CONTENT", "SEARCH_SNIPPET"] = "PAGE_CONTENT",
    ) -> None:
        background = "General background information. " * 100 if method == "SEARCH_SNIPPET" else ""
        self.source = source(background + _RESEARCH_CLAIM, method=method)
        self.reference = ContextReference(
            reference_id=uuid4(),
            organization_id=actor.organization_id,
            resource_type="WEB_SOURCE_SNAPSHOT",
            resource_id=self.source.evidence_id,
            version=1,
            fingerprint=self.source.fingerprint,
            observed_at=self.source.observed_at,
        )
        self.run_id = uuid4()
        self.status: Literal["READY", "NOT_FOUND", "SCOPE_REQUIRED", "UNAVAILABLE"] = status
        self.ready = ready
        self.publication_fails = False
        self.reads: list[tuple[AgentHandoffV2, str]] = []
        self.publications: list[
            tuple[AgentHandoffV2, SpecialistEvidenceResult, GroundedSummary]
        ] = []

    async def available(self, handoff: AgentHandoffV2) -> bool:
        return self.ready

    async def retrieve_evidence(
        self, handoff: AgentHandoffV2, request: RetrieveEvidenceRequest
    ) -> SpecialistEvidenceResult:
        from work_management_ai.runtime.specialist_retrieval import SpecialistEvidenceResult

        self.reads.append((handoff, request.public_topic))
        if self.status != "READY":
            return SpecialistEvidenceResult(
                status=self.status, tool_calls_used=0 if self.status == "SCOPE_REQUIRED" else 1
            )
        return SpecialistEvidenceResult(
            status="READY",
            run_id=self.run_id,
            evidence=(self.reference,),
            sources=(self.source,),
            tool_calls_used=2,
        )

    async def publish(
        self,
        handoff: AgentHandoffV2,
        result: SpecialistEvidenceResult,
        summary: GroundedSummary | None,
    ) -> None:
        if self.publication_fails:
            raise ValueError("RETRIEVAL_SOURCE_UNAVAILABLE")
        assert summary is not None
        self.publications.append((handoff, result, summary))


class _PlanningResearchModel(MockModelGateway):
    def __init__(self, fixtures: dict[str, object]) -> None:
        super().__init__(fixtures=fixtures)
        self.requests: list[tuple[str, bool, str]] = []
        self.policies: list[str | None] = []
        self.simulation_offered = False

    async def generate_structured[T: BaseModel](
        self, request: StructuredModelRequest[T]
    ) -> StructuredModelResponse[T]:
        self.simulation_offered = (
            "simulate_week_moves" in request.output_schema.model_json_schema()["properties"]
        )
        self.policies.append(request.model_policy)
        self.requests.append(
            (
                request.invocation_key,
                "retrieve_evidence" in request.output_schema.model_json_schema()["properties"],
                request.messages[-1].content,
            )
        )
        return await super().generate_structured(request)


def _research_harness(
    actor: ResolvedActorContext,
    app: _AdaptiveApplication,
    research: _PlanningResearch,
    gateway: _PlanningResearchModel,
) -> PlanningAgentHarness:
    return PlanningAgentHarness(
        model_gateway=gateway,
        tool_executor=RecordingToolExecutor(_tool_result(_output(PlanningOperation.CREATE))),
        actor_resolver=StaticActorResolver(actor),
        goal_access=app,
        source_turns=app,
        adaptive_planning=app,
        specialist_retrieval=research,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["PAGE_CONTENT", "SEARCH_SNIPPET"])
async def test_adaptive_research_previews_cited_findings_and_queues_original_turn(
    method: Literal["PAGE_CONTENT", "SEARCH_SNIPPET"],
) -> None:
    actor = _actor()
    research = _PlanningResearch(actor, method=method)
    handoff = _adaptive_handoff(actor, version="2.3.0")
    claim = {"text": _RESEARCH_CLAIM, "evidence_ids": [str(research.source.evidence_id)]}
    gateway = _PlanningResearchModel(
        {
            "planning_agent.en.adaptive_goal_intake": {
                "operation": "CREATE",
                "retrieve_evidence": {"public_topic": _PUBLIC_TOPIC},
            },
            "planning_agent.en.adaptive_research_followup": {"summary": {"claims": [claim]}},
        }
    )
    app = _AdaptiveApplication(_queued_output(PlanningOperation.CREATE))
    app.source_text = f'Plan a course pilot. Search the web for "{_PUBLIC_TOPIC}".'

    result = await _research_harness(actor, app, research, gateway).run(handoff)

    assert result.status is AgentRunStatus.QUEUED
    assert result.model_attempts_used == 2
    assert result.tool_calls_used == 3
    assert not result.evidence
    assert _RESEARCH_CLAIM not in str(result.typed_output)
    assert research.reads == [(handoff, _PUBLIC_TOPIC)]
    assert len(research.publications) == 1
    preview_handoff, lookup, summary = research.publications[0]
    assert preview_handoff == handoff and lookup.run_id == research.run_id
    assert summary.claims[0].text == _RESEARCH_CLAIM
    assert summary.claims[0].evidence_ids == (research.source.evidence_id,)
    assert len(app.effects) == 1
    assert app.effects[0].source_text == app.source_text
    assert app.effects[0].public_research is not None
    assert app.effects[0].public_research.run_id == research.run_id
    assert app.effects[0].public_research.summary.claims == summary.claims
    assert len(gateway.requests) == 2
    assert gateway.policies == ["structured_proposal_only"] * 2
    assert gateway.requests[0][1]
    assert _RESEARCH_CLAIM not in gateway.requests[0][2]
    assert _RESEARCH_CLAIM in gateway.requests[1][2]
    assert "General background information. " * 100 not in gateway.requests[1][2]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("version", "ready", "max_model_attempts", "max_tool_calls"),
    [
        ("2.2.0", True, 3, 12),
        ("2.3.0", False, 3, 12),
        ("2.3.0", True, 1, 12),
        ("2.3.0", True, 3, 2),
    ],
)
async def test_adaptive_intake_keeps_ordinary_schema_without_eligible_research(
    version: str, ready: bool, max_model_attempts: int, max_tool_calls: int
) -> None:
    actor = _actor()
    research = _PlanningResearch(actor, ready=ready)
    handoff = _adaptive_handoff(actor, version=version)
    handoff = handoff.model_copy(
        update={
            "budget": handoff.budget.model_copy(
                update={"max_model_attempts": max_model_attempts, "max_tool_calls": max_tool_calls}
            )
        }
    )
    gateway = _PlanningResearchModel(
        {"planning_agent.en.adaptive_goal_intake": {"operation": "CREATE"}}
    )
    app = _AdaptiveApplication(_queued_output(PlanningOperation.CREATE))

    result = await _research_harness(actor, app, research, gateway).run(handoff)

    assert result.status is AgentRunStatus.QUEUED
    assert result.model_attempts_used == result.tool_calls_used == len(gateway.requests) == 1
    assert not gateway.requests[0][1]
    assert not research.reads and not research.publications


@pytest.mark.asyncio
async def test_adaptive_research_can_ask_a_clarifying_question_with_cited_context() -> None:
    actor = _actor()
    research = _PlanningResearch(actor)
    question = "Who will review accessibility before the pilot opens?"
    gateway = _PlanningResearchModel(
        {
            "planning_agent.en.adaptive_goal_intake": {
                "operation": "CREATE",
                "retrieve_evidence": {"public_topic": _PUBLIC_TOPIC},
            },
            "planning_agent.en.adaptive_research_followup": {
                "summary": {
                    "claims": [
                        {
                            "text": _RESEARCH_CLAIM,
                            "evidence_ids": [str(research.source.evidence_id)],
                        }
                    ]
                },
                "question": question,
            },
        }
    )
    app = _AdaptiveApplication(_queued_output(PlanningOperation.CREATE))

    result = await _research_harness(actor, app, research, gateway).run(
        _adaptive_handoff(actor, version="2.3.0")
    )

    assert result.interaction_outcome is InteractionOutcome.NEEDS_INPUT
    assert result.typed_output == {"question": question, "public_summary": _RESEARCH_CLAIM}
    assert result.evidence == (research.reference,)
    assert result.tool_calls_used == 2
    assert not app.effects


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("failure", "status", "attempts", "calls"),
    [
        ("scope", "SCOPE_REQUIRED", 1, 0),
        ("no evidence", "NOT_FOUND", 1, 1),
        ("provider", "UNAVAILABLE", 1, 1),
        ("citation", "UNAVAILABLE", 2, 2),
        ("quote", "UNAVAILABLE", 2, 2),
        ("publication", "UNAVAILABLE", 2, 2),
    ],
)
async def test_adaptive_research_clarifies_when_sources_cannot_support_a_note(
    failure: str, status: str, attempts: int, calls: int
) -> None:
    actor = _actor()
    lookup_status: Literal["READY", "NOT_FOUND", "SCOPE_REQUIRED", "UNAVAILABLE"] = "READY"
    if failure == "scope":
        lookup_status = "SCOPE_REQUIRED"
    elif failure == "no evidence":
        lookup_status = "NOT_FOUND"
    elif failure == "provider":
        lookup_status = "UNAVAILABLE"
    research = _PlanningResearch(actor, status=lookup_status)
    research.publication_fails = failure == "publication"
    claim = {
        "text": _RESEARCH_CLAIM,
        "evidence_ids": [str(uuid4() if failure == "citation" else research.source.evidence_id)],
        **(
            {
                "quote": {
                    "evidence_id": str(research.source.evidence_id),
                    "fingerprint": research.source.fingerprint,
                    "start": 0,
                    "end": 5,
                    "text": "Other",
                }
            }
            if failure == "quote"
            else {}
        ),
    }
    gateway = _PlanningResearchModel(
        {
            "planning_agent.en.adaptive_goal_intake": {
                "operation": "CREATE",
                "retrieve_evidence": {"public_topic": _PUBLIC_TOPIC},
            },
            "planning_agent.en.adaptive_research_followup": {"summary": {"claims": [claim]}},
        }
    )
    app = _AdaptiveApplication(_queued_output(PlanningOperation.CREATE))

    result = await _research_harness(actor, app, research, gateway).run(
        _adaptive_handoff(actor, version="2.3.0")
    )

    assert result.interaction_outcome is InteractionOutcome.NEEDS_INPUT
    assert isinstance(result.typed_output["question"], str)
    assert result.typed_output["research_status"] == status
    assert result.tool_calls_used == calls
    assert result.model_attempts_used == len(gateway.requests) == attempts
    assert not app.effects and not research.publications and not result.evidence


class _SimulationApp(_AdaptiveApplication):
    def __init__(self) -> None:
        super().__init__(_queued_output(PlanningOperation.CREATE))
        self.project_context_available = True
        self.simulations: list[SimulationInput] = []
        self.unavailable = False

    def can_simulate(self) -> bool:
        return True

    async def simulate(
        self, ref: ContextReference, request: SimulationInput
    ) -> SimulationResult | None:
        assert ref.reference_id == request.project_ref
        self.simulations.append(request)
        if self.unavailable:
            return None
        member = uuid4()
        return SimulationResult(
            observed_at=datetime.now(UTC),
            baseline_fingerprint="a" * 64,
            changes=tuple(
                WeeklyChange(
                    membership_id=member,
                    week_id=uuid4(),
                    week_number=i,
                    move_indices=(0,),
                    capacity=32,
                    before=a,
                    after=b,
                    unknown_before=0,
                    unknown_after=0,
                    overload_before=max(0, a - 32),
                    overload_after=max(0, b - 32),
                )
                for i, a, b in ((1, 36, 30), (2, 30, 36))
            ),
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case",
    [
        "compare",
        "local",
        "skip",
        "legacy",
        "no_ref",
        "foreign",
        "stale",
        "unavailable",
        "denied",
        "budget",
    ],
)
async def test_planning_can_compare_without_drafting(case: str) -> None:
    actor = _actor()
    app = _SimulationApp()
    app.unavailable = case == "unavailable"
    app.denied = case == "denied"
    app.source_text = "What happens to workload if Review moves to week 2?"
    project = _planning_ref(actor, "project", 3)
    version = {"legacy": "2.5.0", "local": "2.6.1"}.get(case, "2.6.0")
    handoff = _adaptive_handoff(actor, () if case == "no_ref" else (project,), version=version)
    if case == "budget":
        handoff = handoff.model_copy(
            update={"budget": handoff.budget.model_copy(update={"max_tool_calls": 0})}
        )
    fixture: dict[str, object] = {"operation": None}
    if case not in ("skip", "legacy", "no_ref"):
        fixture["simulate_week_moves"] = {
            "project_ref": str(uuid4() if case == "foreign" else project.reference_id),
            "baseline_version": 2 if case == "stale" else 3,
            "moves": [{"task_title": "Review", "target_week": 2}],
        }
    gateway = _PlanningResearchModel({"planning_agent.en.adaptive_goal_intake": fixture})
    research = _PlanningResearch(actor)
    result = await _research_harness(actor, app, research, gateway).run(handoff)
    assert not app.effects and not app.reads and not research.reads and not result.proposed_actions
    assert gateway.simulation_offered == (case not in ("legacy", "no_ref", "denied", "budget"))
    assert (
        len(app.simulations)
        == result.tool_calls_used
        == int(case in ("compare", "local", "unavailable"))
    )
    if case in ("compare", "local"):
        assert result.status == AgentRunStatus.COMPLETED
        assert result.evidence == (project,)
        assert isinstance(result, GoalDirectedAgentResult)
        assert result.resolved_action == "planning.explain"
        assert "36/32 → 30/32" in str(result.typed_output["public_summary"])
        assert "4 → 4" in str(result.typed_output["public_summary"])
        assert result.model_attempts_used == 1
    elif case in ("foreign", "stale", "denied", "budget"):
        assert result.status == AgentRunStatus.FAILED
    else:
        assert result.interaction_outcome == InteractionOutcome.NEEDS_INPUT


@pytest.mark.parametrize("conflict", ["draft", "research", "extra", "week", "empty"])
def test_simulation_contract_rejects_unsafe_or_incomplete_requests(conflict: str) -> None:
    from pydantic import ValidationError

    move = {"task_title": "Review", "target_week": True if conflict == "week" else 2}
    with pytest.raises(ValidationError):
        contracts.SimulationResearchIntent.model_validate(
            {
                "operation": "CREATE" if conflict == "draft" else None,
                "simulate_week_moves": {
                    "project_ref": uuid4(),
                    "baseline_version": 1,
                    "moves": [] if conflict == "empty" else [move],
                    **({"membership_id": uuid4()} if conflict == "extra" else {}),
                },
                "retrieve_evidence": {"public_topic": "example"}
                if conflict == "research"
                else None,
            }
        )


@pytest.mark.parametrize("vi", [True, False])
def test_mixed_deadlines_distinguish_unverified_finish_from_late_move(vi: bool) -> None:
    within = MoveCheck(
        due=date(2027, 1, 27),
        start=date(2027, 1, 25),
        end=date(2027, 1, 31),
        deadline="WITHIN_WEEK",
        blocked_by=0,
        blocks=0,
        uncertain_links=0,
        checked_links=0,
    )
    late = within.model_copy(update={"due": date(2027, 1, 24), "deadline": "LATE"})
    checks = (late, within)
    baseline = ExplorationResult(
        observed_at=datetime.now(UTC),
        baseline_fingerprint="a" * 64,
        source_week=4,
        target_week=5,
        incomplete=False,
        loads=(MemberLoad(member=1, source=64, source_capacity=40, target=28, target_capacity=40),),
        candidates=tuple(
            Candidate(index=i, title=f"Task {i}", member=1, hours=8, due=c.due)
            for i, c in enumerate(checks, 1)
        ),
        trials=(),
    )
    trials = [
        Trial(
            indices=(i,),
            checks=(c,),
            overload_before=24,
            overload_after=16,
            moved_hours=8,
            new_target_overload=0,
        )
        for i, c in enumerate(checks, 1)
    ]
    assert not any(t.eligible for t in trials)
    assert "Include [2]" in choice_messages("compare", baseline, [])[0].content
    assert "Include [2]" not in choice_messages("compare", baseline, trials)[0].content
    assert remaining_moves_miss_deadline(baseline, trials[1:])
    assert not remaining_moves_miss_deadline(baseline, trials[:1])
    for due in (None, date(2027, 1, 25)):
        other = baseline.candidates[0].model_copy(update={"due": due})
        changed = baseline.model_copy(update={"candidates": (other, baseline.candidates[1])})
        assert not remaining_moves_miss_deadline(changed, trials[1:])
    early = baseline.model_copy(
        update={
            "candidates": tuple(c.model_copy(update={"due": late.due}) for c in baseline.candidates)
        }
    )
    assert remaining_moves_miss_deadline(early, trials[:1])
    assert not remaining_moves_miss_deadline(early, [])
    assert not remaining_moves_miss_deadline(
        early.model_copy(update={"incomplete": True}), trials[:1]
    )
    assert not remaining_moves_miss_deadline(early, trials)
    assert not remaining_moves_miss_deadline(early, [trials[0].model_copy(update={"checks": ()})])
    reason = exploration_summary(early, trials[:1], vi, limited=False).splitlines()[1]
    assert ("có hạn trước ngày 25/01/2027" if vi else "due before 2027-01-25") in reason
    summary = exploration_summary(baseline, trials, vi, limited=False)
    assert ("trễ hạn" if vi else "past deadline") in summary
    assert ("2027-01-27 nằm trong tuần" if vi else "2027-01-27 falls within") in summary
    assert ("kiểm tra ngày hoàn thành" if vi else "verify completion day") in summary
    assert ("chưa đủ dữ liệu" if vi else "unconfirmed") in summary.splitlines()[1]
    assert ("nằm trong tuần" if vi else "falls within") not in late.summary(vi)


class _ExplorationApp(_SimulationApp):
    def __init__(self, case: str) -> None:
        super().__init__()
        self.case = case
        self.queries: list[ExplorationInput] = []

    async def explore(
        self, ref: ContextReference, request: ExplorationInput
    ) -> ExplorationResult | None:
        assert request.scope.project_ref == ref.reference_id
        self.queries.append(request)
        early_due = date(2027, 1, 3) if self.case == "all_late" else None
        if request.options:
            assert request.baseline_fingerprint == "a" * 64
            if self.case == "stale":
                return None
        return ExplorationResult(
            observed_at=datetime.now(UTC),
            baseline_fingerprint="a" * 64,
            source_week=1,
            target_week=2,
            incomplete=self.case == "unknown",
            loads=(
                MemberLoad(member=1, source=48, source_capacity=40, target=8, target_capacity=40),
            ),
            candidates=()
            if self.case == "unknown"
            else (
                Candidate(index=1, title="Small", member=1, hours=4, due=early_due),
                Candidate(index=2, title="Review", member=1, hours=8, due=early_due),
            ),
            trials=tuple(
                Trial(
                    indices=o,
                    checks=tuple(
                        MoveCheck(
                            due=None
                            if self.case == "undated"
                            else early_due
                            or date(2027, 1, 3 if self.case == "late" and i == 1 else 10),
                            start=date(2027, 1, 4),
                            end=date(2027, 1, 10),
                            deadline="UNKNOWN"
                            if self.case == "undated"
                            else "LATE"
                            if early_due or (self.case == "late" and i == 1)
                            else "CLEAR",
                            blocked_by=0,
                            blocks=int(
                                self.case == "blocked" or (self.case == "alternative" and i == 1)
                            ),
                            uncertain_links=0,
                            checked_links=1,
                        )
                        for i in o
                    ),
                    overload_before=8,
                    overload_after=4 if o == (1,) else 0,
                    moved_hours=4 if o == (1,) else 8,
                    new_target_overload=0,
                )
                for o in request.options
            ),
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case",
    [
        "continue",
        "blocked",
        "late",
        "all_late",
        "undated",
        "alternative",
        "preference",
        "stop",
        "repeat",
        "invalid",
        "stale",
        "unknown",
        "budget",
        "legacy",
        "local",
        "foreign",
    ],
)
async def test_explore_uses_observations_and_never_writes(case: str) -> None:
    actor = _actor()
    project = _planning_ref(actor, "project", 3)
    version = {"legacy": "2.6.0", "local": "2.7.1"}.get(case, "2.7.0")
    handoff = _adaptive_handoff(actor, (project,), version=version)
    if case == "budget":
        handoff = handoff.model_copy(
            update={"budget": handoff.budget.model_copy(update={"max_model_attempts": 2})}
        )
    app = _ExplorationApp(case)
    app.source_text = "How can I reduce week one overload?"
    gateway = _PlanningResearchModel(
        {
            "planning_agent.en.adaptive_goal_intake": {
                "operation": None,
                "explore_week_moves": {
                    "project_ref": str(uuid4() if case == "foreign" else project.reference_id),
                    "baseline_version": 3,
                    "source_week": 1,
                },
            },
            "planning_agent.en.explore_options_1": {
                "options": [[3]]
                if case == "invalid"
                else [[1], [2]]
                if case == "preference"
                else [[1], [1]]
            },
            "planning_agent.en.explore_options_2": {
                "options": {"stop": [], "repeat": [[1]], "preference": []}.get(case, [[2]]),
                "preferred": [1]
                if case in ("preference", "alternative", "blocked", "late", "undated")
                else None,
            },
        }
    )
    result = await _research_harness(actor, app, _PlanningResearch(actor), gateway).run(handoff)
    assert not app.effects and not app.reads and not result.proposed_actions and not app.simulations
    assert result.model_attempts_used == len(gateway.requests)
    assert result.tool_calls_used == len(app.queries)
    if case in ("legacy", "foreign", "invalid"):
        assert result.status == AgentRunStatus.FAILED and len(app.queries) == int(case == "invalid")
        return
    if case == "stale":
        assert (
            result.interaction_outcome == InteractionOutcome.NEEDS_INPUT and len(app.queries) == 2
        )
        return
    assert result.evidence == (project,)
    summary = str(result.typed_output["public_summary"])
    assert "cannot apply week moves" in summary
    assert "Initial load · week 1 = 48/40 h, week 2 = 8/40 h" in summary
    if case == "unknown":
        assert len(app.queries) == 1 and "Prefer" not in summary
        return
    if case == "preference":
        assert result.typed_output["recommended_indices"] == [1]
        return
    if case == "all_late":
        assert result.model_attempts_used == result.tool_calls_used == 2
        assert result.typed_output["recommended_indices"] is None
        assert "would be past deadline if moved" in summary
        assert "Exploration limit reached" not in summary
        return
    if case == "late":
        assert result.typed_output["recommended_indices"] == [2]
        assert "past deadline" in summary
        assert (
            json.loads(gateway.requests[2][-1])["previous_trials"][0]["checks"][0]["deadline"]
            == "LATE"
        )
    if case == "undated":
        assert result.typed_output["recommended_indices"] is None
        assert "deadline unknown" in summary and "No tested move" in summary
        return
    if case == "blocked":
        assert result.typed_output["recommended_indices"] is None
        assert "No tested move" in summary and "successors at risk" in summary
        return
    if case == "alternative":
        assert result.typed_output["recommended_indices"] == [2]
        assert json.loads(gateway.requests[2][-1])["previous_trials"][0]["checks"][0]["blocks"] == 1
    assert app.queries[1].options == ((1,),)
    assert "8 → 4" in summary and "44/40 h" in summary and "12/40 h" in summary
    if case == "budget":
        assert len(gateway.requests) == 2 and result.typed_output["limited"]
        return
    assert json.loads(gateway.requests[2][-1])["previous_trials"][0]["overload_after"] == 4
    if case in ("stop", "repeat"):
        assert len(app.queries) == 2
    else:
        assert app.queries[2].options == ((2,),)
        assert 'Prefer "Review" (8 h)' in summary
        assert ExplorationResult.model_validate(result.typed_output["exploration"]).trials[
            0
        ].indices == (2,)
        assert summary.index("Review") < summary.index("Small") and "8 → 0" in summary


@pytest.mark.parametrize("field", ["operation", "simulate_week_moves", "assess", "target_version"])
def test_exploration_excludes_other_intents(field: str) -> None:
    scope = {"project_ref": uuid4(), "baseline_version": 3, "source_week": 1}
    value = {
        "operation": "CREATE",
        "simulate_week_moves": {
            "project_ref": scope["project_ref"],
            "baseline_version": 3,
            "moves": [{"task_title": "Review", "target_week": 2}],
        },
        "assess": True,
        "target_version": 2,
    }[field]
    with pytest.raises(ValueError):
        contracts.ExplorationIntent.model_validate(
            {"operation": None, "explore_week_moves": scope, field: value}
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid_target", [False, True, None])
@pytest.mark.parametrize("budget,valid_repair", [(3, True), (3, False), (2, True)])
async def test_exploration_repairs_invalid_intake_within_budget(
    budget: int, valid_repair: bool, invalid_target: bool | None
) -> None:
    actor = _actor()
    project = _planning_ref(actor, "project", 3)
    handoff = _adaptive_handoff(actor, (project,), version="2.7.0")
    handoff = handoff.model_copy(
        update={"budget": handoff.budget.model_copy(update={"max_model_attempts": budget})}
    )
    app = _ExplorationApp("continue")
    app.source_text = "How can I reduce week one overload?"
    intent = {
        "operation": None,
        "explore_week_moves": {
            "project_ref": str(project.reference_id),
            "baseline_version": 3,
            "source_week": 1,
        },
    }
    conflict = {**intent, "assess": True}
    if invalid_target is None:
        handoff = handoff.model_copy(update={"simulation_only": True})
        conflict = {"operation": None}
    elif invalid_target:
        conflict = {
            "operation": None,
            "explore_week_moves": {
                "project_ref": str(project.reference_id),
                "baseline_version": 4,
                "source_week": 1,
            },
        }
    gateway = _PlanningResearchModel(
        {
            "planning_agent.en.adaptive_goal_intake": conflict,
            "planning_agent.en.adaptive_goal_intake_repair": intent if valid_repair else conflict,
            "planning_agent.en.explore_options_1": {"options": [[2]]},
        }
    )
    result = await _research_harness(actor, app, _PlanningResearch(actor), gateway).run(handoff)
    assert result.model_attempts_used == result.iterations_used == len(gateway.requests) <= budget
    assert not app.effects and not app.reads and not result.proposed_actions
    if valid_repair and budget == 3:
        assert result.status == AgentRunStatus.COMPLETED
        assert result.tool_calls_used == len(app.queries) == 2
        assert "8 → 0" in str(result.typed_output["public_summary"])
    else:
        assert result.interaction_outcome == InteractionOutcome.NEEDS_INPUT
        assert len(gateway.requests) == budget - 1
        assert not app.queries


@pytest.mark.asyncio
@pytest.mark.parametrize(("review", "eligible"), [(True, True), (False, True), (True, False)])
async def test_week_change_requires_review_intent_and_verified_preview(
    review: bool, eligible: bool
) -> None:
    from work_management_ai.tools.planning.week_move import WeekMovePlan

    actor = _actor()
    project = _planning_ref(actor, "project", 3)
    handoff = _adaptive_handoff(actor, (project,), version="2.8.0")
    preview = WeekMovePlan(
        project_id=project.resource_id,
        project_version=3,
        project_name="Launch",
        task_id=uuid4(),
        task_version=1,
        task_title="Review",
        source_id=uuid4(),
        target_id=uuid4(),
        source_week=1,
        target_week=2,
        start=date(2027, 1, 4),
        end=date(2027, 1, 10),
        due=None,
        hours=6,
        source_before=36,
        target_before=10,
        source_capacity=32,
        target_capacity=32,
        baseline_fingerprint="a" * 64,
    )

    class ReviewApp(_ExplorationApp):
        async def simulate(
            self, ref: ContextReference, request: SimulationInput
        ) -> SimulationResult | None:
            result = await super().simulate(ref, request)
            assert result
            return result.model_copy(update={"review": preview if eligible else None})

    app = ReviewApp("review")
    app.source_text = "Move Review to week 2." if review else "What if Review moves to week 2?"
    gateway = _PlanningResearchModel(
        {
            "planning_agent.en.adaptive_goal_intake": {
                "operation": None,
                "request_week_move_review": review,
                "simulate_week_moves": {
                    "project_ref": str(project.reference_id),
                    "baseline_version": 3,
                    "moves": [{"task_title": "Review", "target_week": 2}],
                },
            }
        }
    )
    result = await _research_harness(actor, app, _PlanningResearch(actor), gateway).run(handoff)
    assert result.status == AgentRunStatus.COMPLETED
    assert not app.effects and not result.proposed_actions
    assert result.typed_output.get("week_move_review") == (
        preview.model_dump(mode="json") if review and eligible else None
    )
    assert "review" not in str(result.typed_output["simulation"])
    if review and not eligible:
        assert "No approval card" in str(result.typed_output["public_summary"])
