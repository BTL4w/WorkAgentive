"""Goal-directed declarations and exact version compatibility."""

import json
from datetime import UTC, datetime
from typing import Literal
from unittest.mock import AsyncMock, Mock, patch
from uuid import UUID, uuid4

import pytest
from pydantic import BaseModel, ValidationError

from work_management_ai.agents.orchestrator.contracts import OrchestratorStatus
from work_management_ai.agents.orchestrator.tool_loop_contracts import PublishedResponse
from work_management_ai.evaluation.tool_loop_harness import (
    FIXTURE_TIME,
    FixtureToolBackend,
    make_harness,
)
from work_management_ai.evaluation.work_observation import (
    verified_work_observation,
    work_observation,
)
from work_management_ai.runtime.activation import ActivationContext
from work_management_ai.runtime.agent_registry import AgentRegistry, RegisteredAgent
from work_management_ai.runtime.contracts import (
    ActorReference,
    AgentBudget,
    AgentHandoffV2,
    AgentId,
    AgentRunStatus,
    ContextReference,
    DelegationBrief,
    GoalDirectedAgentResult,
    InteractionOutcome,
    JsonValue,
    ResolvedActorContext,
    RiskLevel,
    TextResponseBlock,
    VerifierResult,
)
from work_management_ai.runtime.delegation import (
    CanonicalWorkflowState,
    DelegationAdapterV2,
    DelegationError,
    VerifiedDelegationReferences,
    _compact_work_references,  # pyright: ignore[reportPrivateUsage]
    _normalize_to_parts,  # pyright: ignore[reportPrivateUsage]
    filtered_delegate_v2_tool_schema,
)
from work_management_ai.runtime.manifests import (
    GoalDirectedAgentManifest,
    load_agent_manifest_resource,
    load_tool_manifest_resource,
)
from work_management_ai.runtime.policy_guard import AgentPolicyError, PolicyGuard
from work_management_ai.runtime.run_budget import (
    CandidateBudget,
    candidate_budget,
    current_candidate_budget,
)
from work_management_ai.runtime.session_history import PriorTurn
from work_management_ai.runtime.tool_loop_contracts import (
    BackendToolResult,
    RunScope,
    ToolInvocationContext,
    VersionPin,
)
from work_management_ai.runtime.tool_pipeline import ToolPolicyError
from work_management_ai.runtime.tool_registry import ToolRegistry
from work_management_ai.schemas.workload_layout import WorkloadLayout
from work_management_ai.tools.context.contracts import ContextReadObservation
from work_management_ai.tools.delegation.contracts import (
    DelegateAgentInputV2,
    DelegateAgentOutputV2,
)

from .test_delegate_agent import (
    _agent_registry,  # pyright: ignore[reportPrivateUsage]
    _context,  # pyright: ignore[reportPrivateUsage]
    _FakeBudget,  # pyright: ignore[reportPrivateUsage]
    _scope,  # pyright: ignore[reportPrivateUsage]
)


def test_delegate_v2_exports_flat_scoped_schema():
    registry = ToolRegistry.from_resources(
        (("work_management_ai.tools.delegation", "delegate.v2.yaml"),)
    )
    (base,) = registry.candidate_schemas(("delegate_agent@2",))
    schema = filtered_delegate_v2_tool_schema(
        base,
        allowed_specialists=(
            (AgentId.RISK, "Explain persisted risk with evidence."),
            (AgentId.WORK_INTELLIGENCE, "Answer authorized work questions."),
        ),
    )
    properties = schema.parameters["properties"]
    assert isinstance(properties, dict)
    assert set(properties) == {
        "agent_id",
        "objective",
        "context_ref_ids",
        "evidence_set_ref",
        "constraints",
        "expected_result",
    }
    field = properties["evidence_set_ref"]
    assert isinstance(field, dict) and field["anyOf"] == [
        {"type": "string", "format": "uuid"},
        {"type": "null"},
    ]
    legacy = filtered_delegate_v2_tool_schema(
        base, allowed_specialists=((AgentId.WORK_INTELLIGENCE, "Work"),), allow_evidence_sets=False
    )
    assert "evidence_set_ref" not in json.dumps(legacy.parameters)
    assert "anyOf" not in json.dumps(legacy.parameters)
    assert "Explain persisted risk" in schema.description
    assert "planning" not in schema.description
    assert schema.input_contract is not None
    with pytest.raises(ValidationError):
        schema.input_contract.model_validate(
            {"agent_id": "planning", "objective": "Plan", "expected_result": "Draft"}
        )


def test_reassignment_review_requires_an_explicit_assignment_scope() -> None:
    registry = ToolRegistry.from_resources(
        (("work_management_ai.tools.delegation", "delegate.v2.yaml"),)
    )
    (base,) = registry.candidate_schemas(("delegate_agent@2",))
    schema = filtered_delegate_v2_tool_schema(
        base, allowed_specialists=((AgentId.ASSIGNMENT, "Compare transfers"),)
    )
    properties = schema.parameters["properties"]
    assert isinstance(properties, dict) and "reassignment_review_requested" in properties
    args = {"agent_id": "assignment", "objective": "Compare", "expected_result": "Options"}
    read = DelegateAgentInputV2.model_validate(args)
    assert not read.reassignment_review_requested
    assert "reassignment_review_requested" not in read.model_dump()
    proposal = {**args, "reassignment_review_requested": True}
    assert schema.input_contract is not None
    assert (
        schema.input_contract.model_validate(proposal).model_dump()["reassignment_review_requested"]
        is True
    )
    with pytest.raises(ValidationError, match="REASSIGNMENT_REVIEW_TARGET_INVALID"):
        DelegateAgentInputV2.model_validate({**proposal, "agent_id": "risk"})
    with pytest.raises(ValidationError):
        DelegateAgentInputV2.model_validate({**args, "reassignment_review_requested": "true"})


def test_delegate_v2_rejects_self_and_forged_source_turn():
    with pytest.raises(ValidationError, match="DELEGATION_SELF_FORBIDDEN"):
        DelegateAgentInputV2(
            agent_id=AgentId.ORCHESTRATOR, objective="Loop", expected_result="Loop"
        )
    with pytest.raises(ValidationError, match="source_turn_ref"):
        DelegateAgentInputV2.model_validate(
            {
                "agent_id": "risk",
                "objective": "Review",
                "expected_result": "Evidence",
                "source_turn_ref": "forged",
            }
        )


@pytest.mark.parametrize("agent", [agent for agent in AgentId if agent is not AgentId.ORCHESTRATOR])
def test_exact_legacy_specialist_pin_resolves_after_registering_v2(agent: AgentId):
    registry = _agent_registry(enable_retrieve=True)
    activation = ActivationContext(
        core_exit_verified=True,
        active_tracks=frozenset({"I3"}),
        provider_ready=True,
    )
    previous = registry.resolve(agent, "1.0.0", activation=activation)
    current = registry.register_resource(
        f"work_management_ai.agents.{agent.value}", "agent.v2.yaml"
    )
    assert current.manifest.agent.version == ("1.2.0" if agent is AgentId.RETRIEVE else "1.1.0")
    assert current.manifest.permissions == previous.manifest.permissions
    assert current.manifest.capabilities == previous.manifest.capabilities
    assert current.fingerprint != previous.fingerprint
    assert registry.resolve(agent, "1.0.0", activation=activation) == previous
    assert all(
        entry["agent_version"] == "1.0.0"
        for entry in registry.planning_catalog(role="MANAGER", activation=activation)
    )


def test_saved_retrieve_goal_pin_retains_its_published_fingerprint():
    registry = _agent_registry(enable_retrieve=True)
    package = "work_management_ai.agents.retrieve"
    registry.register_resource(package, "agent.v1_1.yaml")
    registry.register_resource(package, "agent.v2.yaml")
    (legacy,) = registry.specialist_pins(goal_directed=True, versions={AgentId.RETRIEVE: "1.1.0"})
    (native,) = registry.specialist_pins(goal_directed=True, versions={AgentId.RETRIEVE: "1.2.0"})
    assert legacy.version == "1.1.0"
    assert legacy.fingerprint == "cfa859c94d2a6a03d3949ebbc93feddd2075c432718f041b5c9896342456d0dd"
    assert native.version == "1.2.0"
    assert native.fingerprint != legacy.fingerprint


def test_goal_handoff_policy_checks_selected_operation_and_risk_before_tool():
    registry = _agent_registry()
    manifest = registry.register_resource(
        "work_management_ai.agents.work_intelligence", "agent.v2.yaml"
    ).manifest
    actor = ResolvedActorContext(
        organization_id=uuid4(), membership_id=uuid4(), role="EMPLOYEE", is_active=True
    )
    handoff = AgentHandoffV2(
        orchestration_run_id=uuid4(),
        parent_agent_run_id=uuid4(),
        target_agent_id=AgentId.WORK_INTELLIGENCE,
        target_agent_version="1.1.0",
        brief=DelegationBrief(objective="Read tasks", expected_result="Task status"),
        context_references=(),
        actor=ActorReference(
            organization_id=actor.organization_id, membership_id=actor.membership_id
        ),
        source_turn_ref=uuid4(),
        locale="en",
        timezone="UTC",
        budget=AgentBudget(max_iterations=1, max_tool_calls=1, timeout_seconds=1),
        step_id="child",
        idempotency_key="child",
    )

    def authorize(action: str, risk: RiskLevel) -> None:
        PolicyGuard().authorize_goal_action(
            current_actor=actor,
            handoff=handoff,
            manifest=manifest,
            resolved_action=action,
            action_risk=risk,
        )

    authorize("work.answer_question", RiskLevel.READ_ONLY)
    with pytest.raises(AgentPolicyError, match="CAPABILITY_NOT_ALLOWED"):
        authorize("assignment.assign_task_explicitly", RiskLevel.READ_ONLY)
    with pytest.raises(AgentPolicyError, match="ACTION_RISK_EXCEEDED"):
        authorize("work.answer_question", RiskLevel.PROPOSAL_ONLY)
    with pytest.raises(AgentPolicyError, match="SKILL_NOT_ALLOWED"):
        PolicyGuard().authorize_goal_action(
            current_actor=actor,
            handoff=handoff,
            manifest=manifest,
            resolved_action="work.answer_question",
            action_risk=RiskLevel.READ_ONLY,
            requested_skill_ids=("unregistered@1",),
        )
    valid = handoff.model_dump()
    assert AgentHandoffV2.model_validate({**valid, "timezone": "Asia/Ho_Chi_Minh"})
    with pytest.raises(ValidationError, match="TIMEZONE_INVALID"):
        AgentHandoffV2.model_validate({**valid, "timezone": "Asia/Unknown_City"})


@pytest.mark.asyncio
@pytest.mark.parametrize("tool_version", ["2.0.0", "2.0.1"])
@pytest.mark.parametrize(
    ("adaptive", "total", "reserved"), [(False, 3, 0), (True, 3, 1), (True, 4, 2)]
)
async def test_v2_handoff_is_server_bound_and_only_ready_specialists_dispatch(
    tool_version: str, adaptive: bool, total: int, reserved: int
):
    registry = _agent_registry()
    registry.register_resource("work_management_ai.agents.work_intelligence", "agent.v2.yaml")
    registry.register_resource("work_management_ai.agents.risk", "agent.v2.yaml")
    seen: list[AgentHandoffV2] = []
    child_run_id = uuid4()

    class Runner:
        async def run(self, handoff: AgentHandoffV2):
            active = current_candidate_budget()
            assert active and active.allowance and active.allowance.total_tool_calls == 1
            assert handoff.budget.max_tool_calls > 1
            assert active.allowance.total_model_requests == min(
                handoff.budget.max_model_attempts, total - reserved
            )
            seen.append(handoff)
            return child_run_id, GoalDirectedAgentResult(
                agent_id=handoff.target_agent_id,
                agent_version=handoff.target_agent_version,
                status=AgentRunStatus.COMPLETED,
                interaction_outcome=InteractionOutcome.RESULT_READY,
                typed_output={"summary": "Task status"},
                resolved_action="work.answer_question",
                stop_reason="VERIFIED",
            )

        async def reconcile(self, handoff: AgentHandoffV2):
            return None

    class AmbiguousContext:
        async def resolve(
            self, scope: RunScope, reference_ids: tuple[UUID, ...]
        ) -> tuple[ContextReference, ...]:
            raise DelegationError("DELEGATION_CLARIFICATION_REQUIRED")

        def recorded(
            self, scope: RunScope, reference_ids: tuple[UUID, ...]
        ) -> tuple[ContextReference, ...]:
            raise AssertionError("Admission must resolve current references before dispatch")

        async def revalidate(self, scope: RunScope, refs: tuple[ContextReference, ...]) -> None:
            return None

    scope = _scope()
    parent_id = uuid4()
    tool_manifest = load_tool_manifest_resource(
        "work_management_ai.tools.delegation", "delegate.v2.yaml"
    ).model_copy(update={"version": tool_version})
    adapter = DelegationAdapterV2(
        scope=scope,
        parent_agent_run_id=parent_id,
        actor_role="EMPLOYEE",
        locale="en",
        timezone="UTC",
        agent_registry=registry,
        specialist_pins=registry.specialist_pins(goal_directed=True),
        runners={AgentId.WORK_INTELLIGENCE: Runner()},
        tool_registry=ToolRegistry([tool_manifest]),
        references=AmbiguousContext(),
    )
    args = DelegateAgentInputV2(
        agent_id=AgentId.WORK_INTELLIGENCE, objective="Read tasks", expected_result="Status"
    )
    context = _context(scope, args).model_copy(
        update={"tool_reference": "delegate_agent@2", "tool_version": tool_version}
    )
    budget = _FakeBudget(total_tools_available=1, total_model_available=total)
    binding = CandidateBudget(
        scope=scope,
        lease=context.lease,
        store=budget,
        interval_id=uuid4(),
        reserve_final_request=adaptive,
    )
    with candidate_budget(binding):
        result = await adapter.execute(context, args)
        assert result.output is not None
        assert result.output.model_dump()["child_agent_run_id"] == child_run_id
        with pytest.raises(ToolPolicyError, match="DELEGATION_VERSION_CONFLICT"):
            await adapter.execute(context.model_copy(update={"tool_version": "2.0.9"}), args)
        unavailable = args.model_copy(update={"agent_id": AgentId.RISK})
        with pytest.raises(ToolPolicyError, match="DELEGATION_TARGET_UNAVAILABLE"):
            await adapter.execute(
                context.model_copy(update={"canonical_arguments": unavailable}), unavailable
            )
        ambiguous = args.model_copy(update={"context_ref_ids": (uuid4(),)})
        with pytest.raises(DelegationError, match="DELEGATION_CLARIFICATION_REQUIRED") as error:
            await adapter.execute(
                context.model_copy(update={"canonical_arguments": ambiguous}), ambiguous
            )
        assert error.value.terminal and not error.value.stop_segment
        if adaptive:
            # Recheck a balance that changed since the model saw the catalog.
            budget.total_model_available = 2
            with pytest.raises(DelegationError, match="DELEGATION_BUDGET_EXHAUSTED"):
                await adapter.execute(context.model_copy(update={"receipt_id": uuid4()}), args)
            assert len(budget.allocations) == 1
    assert len(seen) == 1
    assert seen[0].source_turn_ref == scope.turn_id
    assert seen[0].parent_agent_run_id == parent_id
    assert seen[0].target_agent_version == "1.1.0"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("agent", "action", "data"),
    [
        (AgentId.REPORTING, None, {"question": "Which project should the report cover?"}),
        (AgentId.ASSIGNMENT, None, {"question": "Who should be assigned to the task?"}),
        (AgentId.RETRIEVE, "retrieval.summarize_web", {"question": "Which sources should I use?"}),
        (AgentId.DAILY_UPDATE, None, {"question_key": "dailyUpdate.chat.clarify"}),
    ],
)
async def test_specialist_clarification_is_replayable_without_a_wait(
    agent: AgentId, action: str | None, data: dict[str, JsonValue]
) -> None:
    registry = _agent_registry(enable_retrieve=True)
    registry.register_resource(f"work_management_ai.agents.{agent}", "agent.v2.yaml")
    scope, child_id = _scope(), uuid4()

    class Runner:
        calls = 0

        async def run(self, handoff: AgentHandoffV2) -> tuple[UUID, GoalDirectedAgentResult]:
            assert not handoff.simulation_only
            if agent == AgentId.ASSIGNMENT:
                assert handoff.workload_layout and handoff.workload_layout.blocks == ("bars",)
            else:
                assert handoff.workload_layout is None
            self.calls += 1
            return await self.reconcile(handoff)

        async def reconcile(self, handoff: AgentHandoffV2) -> tuple[UUID, GoalDirectedAgentResult]:
            return child_id, GoalDirectedAgentResult(
                agent_id=agent,
                agent_version=handoff.target_agent_version,
                status=AgentRunStatus.AWAITING_INPUT,
                interaction_outcome=InteractionOutcome.NEEDS_INPUT,
                typed_output=data,
                stop_reason="CHILD_CONTEXT_REQUIRED",
                resolved_action=action,
            )

    class NoDraft:
        async def recover_goal_draft(
            self,
            scope: RunScope,
            *,
            receipt_id: UUID,
            task_id: UUID | None,
            task_version: int | None,
        ) -> None:
            raise AssertionError("A clarification does not create a Daily Update draft")

    runner = Runner()
    adapter = DelegationAdapterV2(
        scope=scope,
        parent_agent_run_id=uuid4(),
        actor_role="MANAGER",
        locale="en",
        timezone="UTC",
        agent_registry=registry,
        specialist_pins=registry.specialist_pins(goal_directed=True),
        runners={agent: runner},
        activation=ActivationContext(
            core_exit_verified=True, active_tracks=frozenset({"I3"}), provider_ready=True
        ),
        daily_update_goal_receipts=NoDraft(),
    )
    arguments = DelegateAgentInputV2(
        workload_layout=WorkloadLayout(blocks=("bars",)),
        agent_id=agent,
        objective="Address the user's request",
        expected_result="Result",
    )
    context = _context(scope, arguments, version="2.0.0").model_copy(
        update={"tool_reference": "delegate_agent@2"}
    )
    context = context.model_copy(
        update={"limits": context.limits.model_copy(update={"segment_seconds": 90})}
    )
    binding = CandidateBudget(
        scope=scope, lease=context.lease, store=_FakeBudget(), interval_id=uuid4()
    )
    with candidate_budget(binding):
        result = await adapter.execute(context, arguments)
        assert result.wait_ref is None
        assert result.output is not None
        assert result.output.model_dump()["typed_output"] == data
        assert result.output.model_dump()["interaction_outcome"] is InteractionOutcome.NEEDS_INPUT
        await adapter.revalidate_result(context, result)
        assert await adapter.reconcile(context, arguments) == result
    assert runner.calls == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("read_more", [False, True], ids=["specific-question", "context-read"])
async def test_orchestrator_reassesses_a_risk_specialists_question(read_more: bool) -> None:
    registry = _agent_registry()
    registry.register_resource("work_management_ai.agents.risk", "agent.v2.yaml")
    question = "Which task should I assess for risk?"
    answer = "I checked the available context." if read_more else question
    child_id = uuid4()

    class Runner:
        async def run(self, handoff: AgentHandoffV2) -> tuple[UUID, GoalDirectedAgentResult]:
            return await self.reconcile(handoff)

        async def reconcile(self, handoff: AgentHandoffV2) -> tuple[UUID, GoalDirectedAgentResult]:
            return child_id, GoalDirectedAgentResult(
                agent_id=AgentId.RISK,
                agent_version=handoff.target_agent_version,
                status=AgentRunStatus.AWAITING_INPUT,
                interaction_outcome=InteractionOutcome.NEEDS_INPUT,
                typed_output={"question": question},
                stop_reason="RISK_TASK_REQUIRED",
            )

    async def read(ctx: ToolInvocationContext, _args: BaseModel) -> BackendToolResult:
        return BackendToolResult(
            output=ContextReadObservation(
                scope=ctx.scope,
                objective_ref=ctx.scope.turn_id,
                invocation_id=ctx.invocation_id,
                tool_reference="read_actor_context@1",
                tool_version=ctx.tool_version,
                observed_at=FIXTURE_TIME,
                outcome="OK",
            )
        )

    handoff = {
        "tool_call": {
            "call_id": "ask-risk",
            "name": "delegate_agent",
            "arguments": {
                "agent_id": "risk",
                "objective": "Explain risk for the user's task",
                "expected_result": "Risk explanation",
            },
        }
    }
    context_call = {
        "tool_call": {
            "call_id": "read-context",
            "name": "read_actor_context",
            "arguments": {"sections": ["identity"]},
        }
    }
    responses = (
        (handoff, context_call, {"final": answer}) if read_more else (handoff, {"final": answer})
    )
    backend = FixtureToolBackend(read)
    orch, value, scope, lease, gateway, store, _, _ = make_harness(
        responses=responses,
        specialists=((AgentId.RISK, "Explains verified risks."),),
        backends={"read_actor_context@1": backend},
        message="Check the risk for my task",
        locale="en",
    )
    orch.pipeline.backends["delegate_agent@2"] = DelegationAdapterV2(
        scope=scope,
        parent_agent_run_id=uuid4(),
        actor_role="MANAGER",
        locale="en",
        timezone="UTC",
        agent_registry=registry,
        specialist_pins=registry.specialist_pins(goal_directed=True),
        runners={AgentId.RISK: Runner()},
    )

    result = await orch.run_segment(value, scope=scope, checkpoint=None, lease=lease)

    assert isinstance(result, PublishedResponse)
    assert result.output.status is OrchestratorStatus.COMPLETED
    assert result.output.blocks == (TextResponseBlock(text=answer),)
    assert len(backend.calls) == int(read_more)
    assert not any(record.kind == "run.waiting" for record in store.records)
    gateway.assert_complete()
    item = gateway.step_requests[1].items[-1]
    assert item.kind == "tool_result" and item.call_id == "ask-risk"
    assert isinstance(item.content, dict)
    assert item.content["interaction_outcome"] == "NEEDS_INPUT"
    assert item.content["typed_output"] == {"question": question}


@pytest.mark.asyncio
async def test_workflow_result_reconcile_does_not_close_async_child_allocation():
    scope = _scope()
    registry = _agent_registry()
    registry.register_resource("work_management_ai.agents.planning", "agent.v2.yaml")
    workflow_id = uuid4()
    child_id = uuid4()

    class Runner:
        async def run(self, handoff: AgentHandoffV2):
            raise AssertionError("recovery must reuse the committed child")

        async def reconcile(self, handoff: AgentHandoffV2):
            return child_id, GoalDirectedAgentResult(
                agent_id=handoff.target_agent_id,
                agent_version=handoff.target_agent_version,
                status=AgentRunStatus.AWAITING_HUMAN,
                typed_output={"workflow_run_id": str(workflow_id)},
                resolved_action="planning.create",
                stop_reason="WORKFLOW_QUEUED",
            )

    class Workflows:
        async def verify_workflow(self, scope: RunScope, workflow_run_id: UUID):
            return CanonicalWorkflowState(workflow_run_id=workflow_run_id, status="RUNNING")

        async def find_committed_planning_create(
            self, scope: RunScope, *, child_run_id: UUID, receipt_id: UUID, call_id: str
        ):
            return None

    adapter = DelegationAdapterV2(
        scope=scope,
        parent_agent_run_id=uuid4(),
        actor_role="MANAGER",
        locale="en",
        timezone="UTC",
        agent_registry=registry,
        specialist_pins=registry.specialist_pins(goal_directed=True),
        runners={AgentId.PLANNING: Runner()},
        workflow_verifier=Workflows(),
    )
    args = DelegateAgentInputV2(
        agent_id=AgentId.PLANNING, objective="Draft a plan", expected_result="Proposal"
    )
    context = _context(scope, args).model_copy(
        update={"tool_reference": "delegate_agent@2", "tool_version": "2.0.0"}
    )
    budget = _FakeBudget()
    binding = CandidateBudget(scope=scope, lease=context.lease, store=budget, interval_id=uuid4())
    with candidate_budget(binding):
        recovered = await adapter.reconcile(context, args)
        assert recovered is not None and recovered.wait_ref is not None
        assert recovered.wait_ref.kind == "WORKFLOW_RESULT"
        await adapter.revalidate_wait(context, recovered.wait_ref)
    assert not budget.closed_allocations


@pytest.mark.asyncio
async def test_verified_reference_lookup_rechecks_every_source_and_scope():
    scope = _scope()
    refs = tuple(
        ContextReference(
            reference_id=uuid4(),
            organization_id=scope.organization_id,
            resource_type=resource,
            resource_id=uuid4(),
            version=1,
            observed_at=datetime.now(UTC),
        )
        for resource in ("project", "proposal", "task")
    )
    checked: list[tuple[ContextReference, ...]] = []

    async def recheck(current: RunScope, candidates: tuple[ContextReference, ...]) -> None:
        assert current == scope
        checked.append(candidates)
        if len(checked) > 1:
            raise ToolPolicyError("CONTEXT_STALE", stop_segment=True)

    lookup = VerifiedDelegationReferences(
        scope=scope,
        exploration=refs[:1],
        active_context=refs[1:2],
        completed_specialists=refs[2:],
        recheck=recheck,
    )
    supplied = tuple(ref.reference_id for ref in refs)
    assert await lookup.resolve(scope, supplied) == refs
    with pytest.raises(ToolPolicyError, match="CONTEXT_STALE"):
        await lookup.resolve(scope, supplied)
    with pytest.raises(ToolPolicyError, match="DELEGATION_CONTEXT_DENIED"):
        await lookup.resolve(_scope(), supplied)
    assert checked == [refs, refs]


def test_reference_overlap_requires_same_provenance():
    scope = _scope()
    ref = ContextReference(
        reference_id=uuid4(),
        organization_id=scope.organization_id,
        resource_type="task",
        resource_id=uuid4(),
        version=1,
        observed_at=datetime.now(UTC),
        fingerprint="a" * 64,
    )

    async def recheck(current: RunScope, refs: tuple[ContextReference, ...]) -> None:
        del current, refs

    VerifiedDelegationReferences(
        scope=scope,
        exploration=(ref,),
        active_context=(ref,),
        completed_specialists=(ref,),
        recheck=recheck,
    )
    for mismatch in ({"freshness_required": False}, {"fingerprint": "b" * 64}):
        with pytest.raises(ToolPolicyError, match="DELEGATION_CONTEXT_DENIED"):
            VerifiedDelegationReferences(
                scope=scope,
                exploration=(ref,),
                active_context=(),
                completed_specialists=(ref.model_copy(update=mismatch),),
                recheck=recheck,
            )


def test_adaptive_planning_admission_selects_new_pin_and_resolves_previous_pin() -> None:
    registry = _agent_registry()
    package = "work_management_ai.agents.planning"
    legacy = registry.register_resource(package, "agent.v2.yaml")
    before = registry.specialist_pins(goal_directed=True)
    adaptive = registry.register_resource(package, "agent.adaptive.yaml")

    (pin,) = registry.specialist_pins(
        goal_directed=True, versions={AgentId.PLANNING: adaptive.manifest.agent.version}
    )

    assert (pin.reference, pin.version, pin.fingerprint) == (
        "planning",
        "2.0.0",
        adaptive.fingerprint,
    )
    assert adaptive.manifest.capabilities == legacy.manifest.capabilities
    assert registry.resolve(AgentId.PLANNING, before[0].version) == legacy


@pytest.mark.asyncio
@pytest.mark.parametrize("clarify", [False, True], ids=["historical-read", "clarification"])
async def test_adaptive_non_mutating_results_are_replayable_observations(
    clarify: bool,
) -> None:
    scope = _scope()
    registry = _agent_registry()
    registry.register_resource("work_management_ai.agents.planning", "agent.adaptive.yaml")
    workflow_id = uuid4()
    proposal_id = uuid4()

    saved: list[tuple[UUID, GoalDirectedAgentResult]] = []
    question = "Which proposal version should I use?"

    class Runner:
        async def run(self, handoff: AgentHandoffV2):
            result = GoalDirectedAgentResult(
                agent_id=handoff.target_agent_id,
                agent_version=handoff.target_agent_version,
                status=AgentRunStatus.COMPLETED,
                interaction_outcome=InteractionOutcome.RESULT_READY,
                typed_output={
                    "workflow_run_id": str(workflow_id),
                    "proposal_id": str(proposal_id),
                    "proposal_version": 2,
                    "public_summary": "Historical proposal version 2.",
                },
                resolved_action="planning.explain",
                stop_reason="COMPLETED",
            )
            if clarify:
                result = result.model_copy(
                    update={
                        "status": AgentRunStatus.AWAITING_INPUT,
                        "interaction_outcome": InteractionOutcome.NEEDS_INPUT,
                        "typed_output": {"question": question},
                        "resolved_action": None,
                        "stop_reason": "PLANNING_GOAL_NEEDS_INPUT",
                    }
                )
            saved.append((uuid4(), result))
            return saved[0]

        async def reconcile(self, handoff: AgentHandoffV2):
            return saved[0] if saved else None

    class Workflows:
        async def verify_workflow(self, scope: RunScope, workflow_run_id: UUID):
            return CanonicalWorkflowState(workflow_run_id=workflow_run_id, status="RUNNING")

        async def find_committed_planning_create(
            self, scope: RunScope, *, child_run_id: UUID, receipt_id: UUID, call_id: str
        ):
            return None

    adapter = DelegationAdapterV2(
        scope=scope,
        parent_agent_run_id=uuid4(),
        actor_role="MANAGER",
        locale="en",
        timezone="UTC",
        agent_registry=registry,
        specialist_pins=registry.specialist_pins(goal_directed=True),
        runners={AgentId.PLANNING: Runner()},
        workflow_verifier=Workflows(),
    )
    args = DelegateAgentInputV2(
        agent_id=AgentId.PLANNING,
        objective="Explain the historical proposal",
        expected_result="A read-only answer",
    )
    context = _context(scope, args).model_copy(
        update={"tool_reference": "delegate_agent@2", "tool_version": "2.0.0"}
    )
    context = context.model_copy(
        update={"limits": context.limits.model_copy(update={"segment_seconds": 90})}
    )
    budget = _FakeBudget()
    binding = CandidateBudget(scope=scope, lease=context.lease, store=budget, interval_id=uuid4())
    with candidate_budget(binding):
        result = await adapter.execute(context, args)
        await adapter.revalidate_result(context, result)
        assert await adapter.reconcile(context, args) == result

    assert result.wait_ref is None
    assert result.output is not None
    payload = result.output.model_dump()
    if clarify:
        assert payload["interaction_outcome"] is InteractionOutcome.NEEDS_INPUT
        assert payload["typed_output"] == {"question": question}
    else:
        assert payload["proposal_version"] == 2


@pytest.mark.parametrize("status", ["NEEDS_INPUT", "DRAFT_AVAILABLE"])
def test_already_finished_adaptive_job_waits_for_its_committed_card_event(
    status: Literal["NEEDS_INPUT", "DRAFT_AVAILABLE"],
) -> None:
    workflow_id = uuid4()
    result = GoalDirectedAgentResult(
        agent_id=AgentId.PLANNING,
        agent_version="2.0.0",
        status=AgentRunStatus.QUEUED,
        typed_output={"workflow_run_id": str(workflow_id)},
        resolved_action="planning.create",
        model_attempts_used=1,
        iterations_used=1,
        tool_calls_used=1,
        stop_reason="QUEUED",
    )
    output, wait, failure = _normalize_to_parts(
        _scope(),
        result,
        invocation_id=uuid4(),
        capability="planning.create",
        child_run_id=uuid4(),
        workflow_state=CanonicalWorkflowState(
            workflow_run_id=workflow_id,
            status=status,
            version=3,
            draft_id=uuid4() if status == "DRAFT_AVAILABLE" else None,
            draft_version=1 if status == "DRAFT_AVAILABLE" else None,
        ),
    )

    assert output is None and failure is None
    assert wait is not None and wait.kind == "WORKFLOW_RESULT"
    assert wait.resource_id == workflow_id and wait.resource_version == 3


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("size", "handoff"),
    [(16_383, False), (16_384, False), (16_385, False), (16_683, False), (32_769, True)],
)
async def test_work_output_byte_boundary(size: int, handoff: bool) -> None:
    from work_management_ai.runtime.contracts import RequestedHandoff
    from work_management_ai.runtime.tool_pipeline import tool_output_limit, tool_output_size_bytes

    scope = _scope()
    original = work_observation(scope, size)
    if handoff:
        original = original.model_copy(
            update={
                "agent_version": "1.5.0",
                "requested_handoff": RequestedHandoff(
                    target_capability="risk.explain", objective="Explain risk", typed_input={}
                ),
                "stop_reason": "REQUESTED_HANDOFF",
                "summary": "REQUESTED_HANDOFF",
            }
        )
    manifest = load_agent_manifest_resource(
        "work_management_ai.agents.work_intelligence",
        "agent.v1_5.yaml" if handoff else "agent.v1_2.yaml",
    )
    assert isinstance(manifest, GoalDirectedAgentManifest)
    child = GoalDirectedAgentResult(
        agent_id=original.agent_id,
        agent_version=original.agent_version,
        status=original.status,
        resolved_action=original.resolved_action,
        typed_output=original.typed_output,
        evidence=original.evidence,
        requested_handoff=original.requested_handoff,
        stop_reason=original.stop_reason,
    )
    adapter = DelegationAdapterV2(
        scope=scope,
        parent_agent_run_id=uuid4(),
        actor_role="MANAGER",
        locale="vi",
        timezone="UTC",
        agent_registry=_agent_registry(),
        specialist_pins=(),
        runners={},
    )
    args = DelegateAgentInputV2(
        agent_id=original.agent_id, objective="Investigate", expected_result="Evidence"
    )
    context = _context(scope, args, version="2.0.0").model_copy(
        update={"tool_reference": "delegate_agent@2"}
    )
    result = await adapter._normalize(  # pyright: ignore[reportPrivateUsage]
        context, manifest, (original.child_agent_run_id, child)
    )
    assert isinstance(result.output, DelegateAgentOutputV2)
    assert result.evidence == original.evidence
    assert tool_output_size_bytes(result.output) <= tool_output_limit(result.output)
    if handoff:
        assert tool_output_size_bytes(original) > tool_output_limit(original)
    expected = original if size <= 16_384 else original.model_copy(update={"artifact_refs": ()})
    assert result.output == expected
    assert child.typed_output == original.typed_output


def test_distinct_artifact_survives() -> None:
    output = work_observation(_scope(), 16_683)
    first, *rest = output.evidence
    for artifacts in (
        tuple(reversed(output.evidence)),
        (*output.evidence, first.model_copy(update={"resource_id": UUID(int=300)})),
        (first.model_copy(update={"version": 2}), *rest),
        (first.model_copy(update={"fingerprint": "other"}), *rest),
    ):
        distinct = output.model_copy(update={"artifact_refs": artifacts})
        assert _compact_work_references(distinct) == distinct


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [None, "revoked", "tenant", "invalid"])
async def test_oversized_read_is_settled_once(failure: str | None) -> None:
    from work_management_ai.model_gateway.tool_contracts import ToolCall
    from work_management_ai.runtime.tool_pipeline import tool_output_size_bytes

    orch, _, scope, lease, _, store, *_ = make_harness(responses=())
    registry = _agent_registry()
    registry.register_resource("work_management_ai.agents.work_intelligence", "agent.v2.yaml")
    sample = work_observation(scope, 16_683)
    size = 16_683 + 16_385 - tool_output_size_bytes(_compact_work_references(sample))
    sample = work_observation(scope, size)
    dispatches: list[str] = []

    class Work:
        async def run(self, handoff: AgentHandoffV2) -> tuple[UUID, GoalDirectedAgentResult]:
            dispatches.append(handoff.idempotency_key)
            refs = sample.evidence
            if failure == "tenant":
                refs = (refs[0].model_copy(update={"organization_id": uuid4()}), *refs[1:])
            return uuid4(), GoalDirectedAgentResult(
                agent_id=sample.agent_id,
                agent_version=handoff.target_agent_version,
                status=sample.status,
                resolved_action=sample.resolved_action,
                typed_output={"invalid": "x" * 17_000}
                if failure == "invalid"
                else sample.typed_output,
                evidence=refs,
                stop_reason=sample.stop_reason,
            )

        async def reconcile(self, handoff: AgentHandoffV2) -> None:
            raise AssertionError("A settled invocation must not run the specialist again")

    async def check(current: RunScope, refs: tuple[ContextReference, ...]) -> None:
        assert current == scope
        if failure == "revoked":
            raise DelegationError("DELEGATION_CONTEXT_DENIED", stop_segment=True)

    orch.pipeline.backends["delegate_agent@2"] = DelegationAdapterV2(
        scope=scope,
        parent_agent_run_id=uuid4(),
        actor_role="MANAGER",
        locale="vi",
        timezone="UTC",
        agent_registry=registry,
        specialist_pins=registry.specialist_pins(goal_directed=True),
        references=VerifiedDelegationReferences(
            scope=scope, exploration=(), active_context=(), completed_specialists=(), recheck=check
        ),
        runners={AgentId.WORK_INTELLIGENCE: Work()},
    )
    call = ToolCall(
        call_id="large",
        name="delegate_agent",
        arguments={
            "agent_id": "work_intelligence",
            "objective": "Investigate",
            "expected_result": "Evidence",
        },
    )
    admitted = orch.catalog.prepare(scope, model_ref=orch.model_ref)
    binding = CandidateBudget(scope=scope, lease=lease, store=orch.budget, interval_id=uuid4())
    try:
        with candidate_budget(binding):
            first = await orch.pipeline.execute(scope, call, admitted=admitted, lease=lease)
            assert len(dispatches) == 1
            assert first.kind == "REJECTED"
            if failure:
                assert first.stop_segment
                assert (
                    first.safe_code
                    == {
                        "revoked": "DELEGATION_CONTEXT_DENIED",
                        "tenant": "TENANT_MISMATCH",
                        "invalid": "TOOL_OUTPUT_INVALID",
                    }[failure]
                )
                assert not any(r.settlement for r in store.records)
                return
            assert first.safe_code == "TOOL_OUTPUT_LIMIT" and not first.stop_segment
            replay = await orch.pipeline.execute(scope, call, admitted=admitted, lease=lease)
            assert replay == first
    finally:
        admitted.close()
    assert len(dispatches) == 1
    assert [r.settlement.status for r in store.records if r.settlement] == ["FAILED"]
    assert all("source-1" not in str(payload) for payload in store.payloads.values())


@pytest.mark.asyncio
@pytest.mark.parametrize("order", ["prior", "prior_first", "current_first"])
async def test_verified_followup_hands_off_without_another_project_search(order: str) -> None:
    registry = _agent_registry()
    registry.register_resource("work_management_ai.agents.work_intelligence", "agent.v2.yaml")
    registry.register_resource("work_management_ai.agents.risk", "agent.v2.yaml")
    registry.register_resource("work_management_ai.agents.planning", "agent.v2.yaml")
    key, current_key = uuid4(), uuid4()
    ids = (key,) if order == "prior" else (key, current_key)
    if order == "current_first":
        ids = ids[::-1]
    args = DelegateAgentInputV2(
        agent_id=AgentId.WORK_INTELLIGENCE,
        objective="Check project status",
        expected_result="Latest status",
        context_ref_ids=ids,
    )
    orch, value, scope, lease, gateway, store, *_ = make_harness(
        responses=(
            {
                "tool_call": {
                    "call_id": "status",
                    "name": "delegate_agent",
                    "arguments": args.model_dump(mode="json", exclude_defaults=True),
                }
            },
            {"final": "Project status checked."},
        ),
        specialists=((AgentId.WORK_INTELLIGENCE, "Read project status."),),
        message="What is its latest status?",
        locale="en",
        prompt_version="orchestrator-tool-loop.v16",
    )
    ref = ContextReference(
        reference_id=key,
        organization_id=scope.organization_id,
        resource_type="PROJECT",
        resource_id=uuid4(),
        version=2,
        observed_at=FIXTURE_TIME,
    )
    current = ref.model_copy(
        update={"reference_id": current_key, "resource_type": "TASK", "resource_id": uuid4()}
    )
    expected = tuple(ref if item == key else current for item in ids)
    earlier = scope.model_copy(update={"turn_id": uuid4(), "orchestration_run_id": uuid4()})
    question = await store.put_payload(
        earlier,
        {"role": "user", "text": "Find my project"},
        classification="RAW_CONTEXT",
        kind="OBJECTIVE",
        lease=lease,
    )
    answer = await store.put_payload(
        earlier,
        {
            "role": "assistant",
            "text": "Found",
            "references": [ref.model_dump(mode="json")],
            "verified_publication": {
                "output": {"blocks": [{"kind": "text", "text": "Found project."}]}
            },
        },
        classification="RAW_CONTEXT",
        kind="MODEL_OUTPUT",
        lease=lease,
    )
    checks: list[tuple[ContextReference, ...]] = []
    seen: list[AgentHandoffV2] = []

    revoked = False

    async def recheck(bound: RunScope, refs: tuple[ContextReference, ...]) -> None:
        assert bound == scope
        if revoked:
            raise DelegationError("DELEGATION_CONTEXT_DENIED")
        checks.append(refs)

    class Runner:
        async def run(self, handoff: AgentHandoffV2):
            assert checks and checks[-1] == expected
            seen.append(handoff)
            return uuid4(), GoalDirectedAgentResult(
                agent_id=handoff.target_agent_id,
                agent_version=handoff.target_agent_version,
                status=AgentRunStatus.COMPLETED,
                interaction_outcome=InteractionOutcome.RESULT_READY,
                typed_output={"summary": "Project status checked."},
                resolved_action="work.answer_question",
                stop_reason="VERIFIED",
            )

        async def reconcile(self, handoff: AgentHandoffV2):
            return None

    adapter = DelegationAdapterV2(
        scope=scope,
        parent_agent_run_id=uuid4(),
        actor_role="MANAGER",
        locale="en",
        timezone="UTC",
        agent_registry=registry,
        specialist_pins=registry.specialist_pins(goal_directed=True),
        runners={
            agent: Runner() for agent in (AgentId.WORK_INTELLIGENCE, AgentId.RISK, AgentId.PLANNING)
        },
        references=VerifiedDelegationReferences(
            scope=scope,
            exploration=(current,),
            active_context=(),
            completed_specialists=(),
            recheck=recheck,
        ),
    )
    orch.pipeline.backends["delegate_agent@2"] = adapter
    orch.prior_read_sink = adapter.replace_prior_reads
    result = await orch.run_segment(
        value,
        scope=scope,
        checkpoint=None,
        lease=lease,
        prior_turns=(PriorTurn(scope=earlier, request_ref=question, response_ref=answer),),
    )
    assert isinstance(result, PublishedResponse)
    first = str(gateway.step_requests[0].items)
    assert str(key) in first and str(ref.resource_id) not in first
    assert [item.context_references for item in seen] == [expected]
    assert result.output.status is OrchestratorStatus.COMPLETED
    gateway.assert_complete()

    async def denied(request: DelegateAgentInputV2) -> None:
        context = _context(scope, request, version="2.0.0").model_copy(
            update={"tool_reference": "delegate_agent@2"}
        )
        with pytest.raises(DelegationError, match="DELEGATION_CONTEXT_DENIED"):
            await adapter.execute(context, request)

    await denied(args.model_copy(update={"agent_id": AgentId.PLANNING}))
    await denied(args.model_copy(update={"agent_id": AgentId.RISK}))
    await denied(args.model_copy(update={"context_ref_ids": (key, uuid4())}))
    await denied(args.model_copy(update={"context_ref_ids": (ref.resource_id,)}))
    revoked = True
    await denied(args)
    assert len(seen) == 1
    revoked = False
    with pytest.raises(DelegationError):
        adapter.replace_prior_reads(earlier, (ref,))
    adapter.replace_prior_reads(scope, ())
    await denied(args)


@pytest.mark.asyncio
@pytest.mark.parametrize("count", [1, 54, 100])
async def test_workload_read_preserves_all_rows_or_settles_once(count: int) -> None:
    from work_management_ai.model_gateway.tool_contracts import ToolCall
    from work_management_ai.runtime.session_history import ToolResultPayload

    orch, _, scope, lease, _, store, *_ = make_harness(responses=())
    registry = _agent_registry()
    registry.register_resource("work_management_ai.agents.assignment", "agent.v2.yaml")
    rows: list[dict[str, JsonValue]] = [
        dict(
            membership_id=str(uuid4()),
            project_week_id=str(uuid4()),
            allocated_effort_hours=48,
            effective_capacity_hours=40,
            residual_capacity_hours=0,
            workload_ratio="1.2",
        )
        for _ in range(count)
    ]
    project = str(uuid4())
    child = GoalDirectedAgentResult(
        agent_id=AgentId.ASSIGNMENT,
        agent_version="1.1.0",
        status=AgentRunStatus.COMPLETED,
        interaction_outcome=InteractionOutcome.RESULT_READY,
        resolved_action="assignment.analyze_workload",
        stop_reason="COMPLETED",
        typed_output={
            "operation": "ANALYZE_WORKLOAD",
            "deterministic_result": {
                "workloads": [*rows],
                "project_id": project,
                "organization_id": str(scope.organization_id),
                "observed_at": FIXTURE_TIME.isoformat(),
            },
            "explanation_status": "AVAILABLE",
            "explanation": {
                "project_id": project,
                "member_reasons": [
                    {
                        "membership_id": row["membership_id"],
                        "project_week_id": row["project_week_id"],
                        "workload_ratio": "1.2",
                        "text": "Đã phân bổ 48 giờ trên năng lực 40 giờ.",
                    }
                    for row in rows
                ],
            },
        },
    )
    record = (uuid4(), child)
    dispatches: list[str] = []

    class Assignment:
        async def run(self, handoff: AgentHandoffV2) -> tuple[UUID, GoalDirectedAgentResult]:
            dispatches.append(handoff.idempotency_key)
            return record

        async def reconcile(self, handoff: AgentHandoffV2) -> tuple[UUID, GoalDirectedAgentResult]:
            return record

    async def check(current: RunScope, refs: tuple[ContextReference, ...]) -> None:
        assert current == scope

    orch.pipeline.backends["delegate_agent@2"] = DelegationAdapterV2(
        scope=scope,
        parent_agent_run_id=uuid4(),
        actor_role="MANAGER",
        locale="vi",
        timezone="UTC",
        agent_registry=registry,
        specialist_pins=registry.specialist_pins(goal_directed=True),
        references=VerifiedDelegationReferences(
            scope=scope, exploration=(), active_context=(), completed_specialists=(), recheck=check
        ),
        runners={AgentId.ASSIGNMENT: Assignment()},
    )
    call = ToolCall(
        call_id="workload",
        name="delegate_agent",
        arguments={
            "agent_id": "assignment",
            "objective": "Analyze workload",
            "expected_result": "Evidence",
        },
    )
    admitted = orch.catalog.prepare(scope, model_ref=orch.model_ref)
    binding = CandidateBudget(scope=scope, lease=lease, store=orch.budget, interval_id=uuid4())
    try:
        with candidate_budget(binding):
            first = await orch.pipeline.execute(scope, call, admitted=admitted, lease=lease)
            if count == 100:
                assert first.kind == "REJECTED" and first.safe_code == "TOOL_OUTPUT_LIMIT"
                assert not first.stop_segment
            else:
                assert first.kind == "COMPLETED"
                saved = ToolResultPayload.model_validate(
                    await store.get_payload(scope, first.payload_ref)
                )
                value = DelegateAgentOutputV2.model_validate(saved.output)
                assert (
                    value.typed_output["deterministic_result"]
                    == child.typed_output["deterministic_result"]
                )
                assert (value.typed_output["explanation"] is None) == (count == 54)
            assert await orch.pipeline.execute(scope, call, admitted=admitted, lease=lease) == first
            assert child.typed_output["explanation"] is not None
            assert len(dispatches) == 1
    finally:
        admitted.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("action", "interrupted"),
    [
        ("assignment.analyze_workload", False),
        ("assignment.analyze_workload", True),
        ("assignment.assign_task_explicitly", False),
        ("assignment.recommend_team", False),
        (None, False),
    ],
)
async def test_only_failed_assignment_read_can_settle(
    action: str | None, interrupted: bool
) -> None:
    from unittest.mock import patch

    from work_management_ai.model_gateway.tool_contracts import ToolCall

    orch, _, scope, lease, _, store, *_ = make_harness(responses=())
    registry = _agent_registry()
    registry.register_resource("work_management_ai.agents.assignment", "agent.v2.yaml")
    dispatches: list[str] = []

    class Assignment:
        record: tuple[UUID, GoalDirectedAgentResult] | None = None

        async def run(self, handoff: AgentHandoffV2) -> tuple[UUID, GoalDirectedAgentResult]:
            dispatches.append(handoff.idempotency_key)
            self.record = (
                uuid4(),
                GoalDirectedAgentResult(
                    agent_id=AgentId.ASSIGNMENT,
                    agent_version=handoff.target_agent_version,
                    status=AgentRunStatus.FAILED,
                    interaction_outcome=InteractionOutcome.FAILED,
                    typed_output={"fallback": "manual_assignment"},
                    resolved_action=action,
                    stop_reason="ASSIGNMENT_TOOL_FAILED",
                    safe_error_code="ASSIGNMENT_MANUAL_FALLBACK",
                ),
            )

            if interrupted:
                raise TimeoutError
            return self.record

        async def reconcile(
            self, handoff: AgentHandoffV2
        ) -> tuple[UUID, GoalDirectedAgentResult] | None:
            assert interrupted and dispatches == [handoff.idempotency_key]
            return self.record

    async def check(current: RunScope, refs: tuple[ContextReference, ...]) -> None:
        assert current == scope

    orch.pipeline.backends["delegate_agent@2"] = DelegationAdapterV2(
        scope=scope,
        parent_agent_run_id=uuid4(),
        actor_role="MANAGER",
        locale="vi",
        timezone="UTC",
        agent_registry=registry,
        specialist_pins=registry.specialist_pins(goal_directed=True),
        references=VerifiedDelegationReferences(
            scope=scope, exploration=(), active_context=(), completed_specialists=(), recheck=check
        ),
        runners={AgentId.ASSIGNMENT: Assignment()},
    )
    call = ToolCall(
        call_id="workload",
        name="delegate_agent",
        arguments={
            "agent_id": "assignment",
            "objective": "Analyze workload",
            "expected_result": "Evidence",
        },
    )
    admitted = orch.catalog.prepare(scope, model_ref=orch.model_ref)
    binding = CandidateBudget(scope=scope, lease=lease, store=orch.budget, interval_id=uuid4())
    try:
        with (
            candidate_budget(binding),
            patch.object(orch.budget, "settle", wraps=orch.budget.settle) as settle,
        ):
            first = await orch.pipeline.execute(scope, call, admitted=admitted, lease=lease)
            assert len(dispatches) == 1
            assert first.kind == "REJECTED"
            if action != "assignment.analyze_workload":
                assert all(c.args[1].reservation.kind != "HANDOFF" for c in settle.await_args_list)
                assert first.stop_segment and not any(r.settlement for r in store.records)
                return
            if interrupted:
                assert first.stop_segment and not any(r.settlement for r in store.records)
                first = await orch.pipeline.execute(scope, call, admitted=admitted, lease=lease)
                assert first.kind == "REJECTED"
            assert not first.stop_segment
            assert await orch.pipeline.execute(scope, call, admitted=admitted, lease=lease) == first
    finally:
        admitted.close()
    # Replay repairs a possibly interrupted settlement against the original reservation.
    initial, replay = (
        c.args[1] for c in settle.await_args_list if c.args[1].reservation.kind == "HANDOFF"
    )
    assert initial.replayed == interrupted and replay.replayed
    assert initial.reservation == replay.reservation
    assert len(dispatches) == 1
    assert [r.settlement.status for r in store.records if r.settlement] == ["FAILED"]


@pytest.mark.asyncio
async def test_work_set_requires_grounding_and_matching_references_before_settlement() -> None:
    scope = _scope()
    original = verified_work_observation(scope)
    manifest = load_agent_manifest_resource(
        "work_management_ai.agents.work_intelligence", "agent.v1_7.yaml"
    )
    assert isinstance(manifest, GoalDirectedAgentManifest)
    adapter = DelegationAdapterV2(
        scope=scope,
        parent_agent_run_id=uuid4(),
        actor_role="MANAGER",
        locale="vi",
        timezone="UTC",
        agent_registry=_agent_registry(),
        specialist_pins=(),
        runners={},
    )
    args = DelegateAgentInputV2(
        agent_id=original.agent_id, objective="Investigate", expected_result="Evidence"
    )
    context = _context(scope, args, version="2.0.0").model_copy(
        update={"tool_reference": "delegate_agent@2"}
    )
    child = GoalDirectedAgentResult(
        agent_id=original.agent_id,
        agent_version=original.agent_version,
        status=original.status,
        resolved_action=original.resolved_action,
        typed_output=original.typed_output,
        evidence=original.evidence,
        stop_reason=original.stop_reason,
    )

    async def normalize(result: GoalDirectedAgentResult) -> BackendToolResult:
        return await adapter._normalize(  # pyright: ignore[reportPrivateUsage]
            context, manifest, (original.child_agent_run_id, result)
        )

    with pytest.raises(DelegationError, match="DELEGATION_UNVERIFIED_RESULT"):
        await normalize(child)
    check = VerifierResult(verifier_id="work_grounding", verifier_version="1.0.0", passed=True)
    verified = child.model_copy(update={"verifier_results": (check,)})
    assert (await normalize(verified)).evidence == original.evidence
    with pytest.raises(DelegationError, match="TOOL_OUTPUT_INVALID"):
        await normalize(verified.model_copy(update={"evidence": original.evidence[::-1]}))


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [26_000, 45_000])
async def test_work_clarification_settles_handoff_and_replays_once(size: int) -> None:
    from work_management_ai.model_gateway.tool_contracts import ToolCall
    from work_management_ai.runtime.session_history import ToolResultPayload

    orch, _, scope, lease, _, store, *_ = make_harness(responses=())
    manifest = load_agent_manifest_resource(
        "work_management_ai.agents.work_intelligence", "agent.v1_7.yaml"
    )
    registry = Mock(spec=AgentRegistry)
    registry.resolve.return_value = RegisteredAgent(manifest=manifest, fingerprint="pinned")
    sample = work_observation(scope, size)
    question = "Which project?"
    child = GoalDirectedAgentResult(
        agent_id=AgentId.WORK_INTELLIGENCE,
        agent_version="1.7.0",
        status=AgentRunStatus.AWAITING_INPUT,
        interaction_outcome=InteractionOutcome.NEEDS_INPUT,
        resolved_action="work.answer_question",
        stop_reason="WORK_CLARIFICATION_REQUIRED",
        typed_output={
            **sample.typed_output,
            "needs_clarification": True,
            "clarification_question": question,
        },
        evidence=sample.evidence,
    )
    runner = AsyncMock()
    runner.run.return_value = (uuid4(), child)
    check = AsyncMock()
    orch.pipeline.backends["delegate_agent@2"] = DelegationAdapterV2(
        scope=scope,
        parent_agent_run_id=uuid4(),
        actor_role="MANAGER",
        locale="vi",
        timezone="UTC",
        agent_registry=registry,
        specialist_pins=(
            VersionPin(reference="work_intelligence", version="1.7.0", fingerprint="pinned"),
        ),
        references=VerifiedDelegationReferences(
            scope=scope, exploration=(), active_context=(), completed_specialists=(), recheck=check
        ),
        runners={AgentId.WORK_INTELLIGENCE: runner},
    )
    call = ToolCall(
        call_id="clarify",
        name="delegate_agent",
        arguments={
            "agent_id": "work_intelligence",
            "objective": "Investigate",
            "expected_result": "Evidence",
        },
    )
    admitted = orch.catalog.prepare(scope, model_ref=orch.model_ref)
    binding = CandidateBudget(scope=scope, lease=lease, store=orch.budget, interval_id=uuid4())
    try:
        with (
            candidate_budget(binding),
            patch.object(orch.budget, "settle", wraps=orch.budget.settle) as settle,
        ):
            first = await orch.pipeline.execute(scope, call, admitted=admitted, lease=lease)
            if size == 26_000:
                assert first.kind == "COMPLETED"
                saved = ToolResultPayload.model_validate(
                    await store.get_payload(scope, first.payload_ref)
                )
                value = DelegateAgentOutputV2.model_validate(saved.output)
                assert value.status == AgentRunStatus.AWAITING_INPUT
                assert value.typed_output == child.typed_output
                assert value.evidence == saved.references == sample.evidence
                assert not value.artifact_refs
            else:
                assert first.kind == "REJECTED" and first.safe_code == "TOOL_OUTPUT_LIMIT"
                assert not first.stop_segment
                assert not any(question in str(payload) for payload in store.payloads.values())
            assert any(c.args[1].reservation.kind == "HANDOFF" for c in settle.await_args_list)
            replay = await orch.pipeline.execute(scope, call, admitted=admitted, lease=lease)
            assert replay == first
    finally:
        admitted.close()
    runner.run.assert_awaited_once()
    runner.reconcile.assert_not_called()
    check.assert_awaited_with(scope, sample.evidence)
    assert len([r for r in store.records if r.settlement]) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("agent", "count", "field", "rule"),
    [
        ("work_intelligence", 2, "context_ref_ids", "empty_when_reusing_work_set"),
        ("risk", 0, "context_ref_ids", "select_one_task_or_risk_context_ref_from_work_set"),
        ("risk", 2, "context_ref_ids", "select_one_task_or_risk_context_ref_from_work_set"),
        ("risk", 1, "evidence_set_ref", "copy_work_evidence_set_ref_not_item_reference_id"),
        ("planning", 0, "evidence_set_ref", "omit_for_specialists_other_than_work_or_risk"),
    ],
)
async def test_evidence_selection_repair_before_dispatch(
    agent: str, count: int, field: str, rule: str
) -> None:
    async def read(ctx: ToolInvocationContext, args: BaseModel) -> BackendToolResult:
        assert isinstance(args, DelegateAgentInputV2)
        assert args.agent_id == AgentId.WORK_INTELLIGENCE
        assert args.evidence_set_ref is None and not args.context_ref_ids
        return BackendToolResult(output=verified_work_observation(ctx.scope))

    backend = FixtureToolBackend(read)
    ref = str(uuid4())
    rejected = {
        "agent_id": agent,
        "objective": "private rejected objective",
        "expected_result": "Review",
        "evidence_set_ref": ref,
        "context_ref_ids": [ref, str(uuid4())][:count],
    }
    fresh = {"agent_id": "work_intelligence", "objective": "Read", "expected_result": "Tasks"}
    orch, value, scope, lease, gateway, store, *_ = make_harness(
        responses=(
            {"tool_call": {"call_id": "bad", "name": "delegate_agent", "arguments": rejected}},
            {"tool_call": {"call_id": "fresh", "name": "delegate_agent", "arguments": fresh}},
            {"final": "I checked the current tasks."},
        ),
        specialists=(
            (AgentId.WORK_INTELLIGENCE, "Read tasks."),
            (AgentId.RISK, "Explain risk."),
            (AgentId.PLANNING, "Plan work."),
        ),
        prompt_version="orchestrator-tool-loop.v16",
        backends={"delegate_agent@2": backend},
        locale="en",
        message="Check the current tasks.",
    )
    orch.allow_evidence_sets = True
    result = await orch.run_segment(value, scope=scope, checkpoint=None, lease=lease)
    assert isinstance(result, PublishedResponse)
    feedback = gateway.step_requests[1].items
    assert feedback[-1].call_id == "bad"
    assert feedback[-1].content == {
        "status": "REJECTED",
        "safe_code": "TOOL_ARGUMENTS_INVALID",
        "issues": [{"field": field, "rule": rule}],
    }
    assert ref not in str(feedback) and "private rejected objective" not in str(feedback)
    assert len(backend.calls) == 1
    assert [
        event.invocation.call_id
        for event in store.records
        if event.kind == "tool.requested" and event.invocation
    ] == ["fresh"]
    assert result.output.status is OrchestratorStatus.COMPLETED
    gateway.assert_complete()


def test_simulation_scope_cannot_request_a_review_or_target_another_specialist() -> None:
    args = {
        "agent_id": "assignment",
        "objective": "Balance",
        "expected_result": "Table",
        "context_ref_ids": [str(uuid4())],
        "simulation_only": True,
    }
    for agent in ("assignment", "planning"):
        assert DelegateAgentInputV2.model_validate({**args, "agent_id": agent}).simulation_only
    for override in (
        {"agent_id": "risk"},
        {"reassignment_review_requested": True},
        {"context_ref_ids": list[str]()},
        {"simulation_only": "true"},
    ):
        with pytest.raises(ValidationError):
            DelegateAgentInputV2.model_validate({**args, **override})
    legacy = DelegateAgentInputV2.model_validate({**args, "simulation_only": False})
    assert "simulation_only" not in legacy.model_dump()


def test_layout_is_optional_and_never_adds_a_review() -> None:
    args = {
        "agent_id": "assignment",
        "objective": "Balance",
        "expected_result": "Weekly loads",
        "context_ref_ids": [str(uuid4())],
        "simulation_only": True,
    }
    layout = {"blocks": ["metrics", "table"], "columns": ["spare"]}
    call = DelegateAgentInputV2.model_validate({**args, "workload_layout": layout})
    assert call.workload_layout and call.workload_layout.columns == ("spare",)
    assert not call.reassignment_review_requested
    injected = DelegateAgentInputV2.model_validate(
        {**args, "workload_layout": {**layout, "action": "approve"}}
    )
    assert injected.model_dump() == DelegateAgentInputV2.model_validate(args).model_dump()


def test_task_layout_is_optional_scoped_presentation() -> None:
    registry = ToolRegistry.from_resources(
        (("work_management_ai.tools.delegation", "delegate.v2.yaml"),)
    )
    (base,) = registry.candidate_schemas(("delegate_agent@2",))
    for agent in (AgentId.RISK, AgentId.WORK_INTELLIGENCE):
        schema = filtered_delegate_v2_tool_schema(
            base, allowed_specialists=((agent, "read"),), allow_task_layout=True
        )
        assert ("task_layout" in json.dumps(schema.parameters)) == (
            agent is AgentId.WORK_INTELLIGENCE
        )
    layout = {"blocks": ["table", "bars"], "columns": ["due_date", "status"], "group_by": "status"}
    args = {"agent_id": "work_intelligence", "objective": "List", "expected_result": "Tasks"}
    read = DelegateAgentInputV2.model_validate
    assert read({**args, "task_layout": layout}).task_layout
    for bad in (
        {"version": "2"},
        {"on": {"click": "approve"}},
        {"blocks": ["bars"]},
        {"group_by": None},
        {"columns": ["url"]},
        {"columns": ["status", "status"]},
        {"blocks": ["table"]},
    ):
        assert read({**args, "task_layout": {**layout, **bad}}).task_layout is None
    assert read({**args, "agent_id": "assignment", "task_layout": layout}).task_layout is None
    conflict = read({**args, "task_layout": layout, "workload_layout": {"blocks": ["bars"]}})
    assert conflict.task_layout is conflict.workload_layout is None
    with pytest.raises(ValidationError):
        read({**args, "task_layout": layout, "approve": True})


def test_current_workload_requires_one_project_and_excludes_mutations_and_simulations() -> None:
    args = {
        "agent_id": "assignment",
        "objective": "Team load",
        "expected_result": "Hours",
        "context_ref_ids": [str(uuid4())],
        "current_workload_week": 4,
        "workload_layout": {"blocks": ["bars"]},
    }
    read = DelegateAgentInputV2.model_validate(args)
    assert read.current_workload_week == 4 and read.workload_layout
    assert not read.simulation_only and not read.reassignment_review_requested
    for override in (
        {"agent_id": "planning"},
        {"simulation_only": True},
        {"reassignment_review_requested": True},
        {"context_ref_ids": list[str]()},
        {"context_ref_ids": [str(uuid4()), str(uuid4())]},
        {"current_workload_week": 0},
        {"current_workload_week": True},
        {"current_workload_week": "4"},
    ):
        with pytest.raises(ValidationError):
            DelegateAgentInputV2.model_validate({**args, **override})
