from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Literal
from uuid import uuid4

import pytest
from pydantic import BaseModel

from work_management_ai.agents.planning import contracts
from work_management_ai.agents.planning.contracts import PlanningAgentOutput, PlanningOperation
from work_management_ai.agents.planning.harness import PlanningAgentHarness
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
from work_management_ai.workflows.planning.adaptive_materialization import SharedPlanOutline

from .test_harness import (
    RecordingToolExecutor,
    StaticActorResolver,
    _actor,  # pyright: ignore[reportPrivateUsage]
    _handoff,  # pyright: ignore[reportPrivateUsage]
    _output,  # pyright: ignore[reportPrivateUsage]
    _tool_result,  # pyright: ignore[reportPrivateUsage]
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
        self.assessment_outline: SharedPlanOutline | None = None
        self.assessment_brief: str | None = None

    async def verify(self, handoff: AgentHandoffV2) -> None:
        if self.denied:
            raise ValueError("DELEGATION_CONTEXT_DENIED")

    async def read(self, handoff: AgentHandoffV2) -> str:
        self.source_reads.append(handoff)
        return "The Manager's verified original turn."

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
) -> PlanningAgentHarness:
    return PlanningAgentHarness(
        model_gateway=MockModelGateway(
            fixtures={
                "planning_agent.en.adaptive_goal_intake": {
                    "operation": intent,
                    **({"target_version": target_version} if target_version is not None else {}),
                }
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
async def test_adaptive_read_explains_exact_history_without_mutating() -> None:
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
    result = await _adaptive_harness(actor, app, intent="EXPLAIN", target_version=2).run(
        _adaptive_handoff(actor, (latest, old))
    )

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

    result = await _adaptive_harness(actor, app, intent="UPDATE_DRAFT").run(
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
