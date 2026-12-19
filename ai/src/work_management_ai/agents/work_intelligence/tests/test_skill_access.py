"""Exercise the actual Work policy checks and per-request guidance budget."""

from datetime import UTC, datetime
from unittest.mock import patch
from uuid import uuid4

import pytest

from work_management_ai.agents.work_intelligence import investigation_skill as skills
from work_management_ai.agents.work_intelligence import tool_loop as work
from work_management_ai.agents.work_intelligence.contracts import EvidenceItem
from work_management_ai.agents.work_intelligence.evidence import context_reference
from work_management_ai.agents.work_intelligence.tests.test_harness import (
    RecordingToolExecutor,
    _evidence,  # pyright: ignore[reportPrivateUsage]
    _tool_result,  # pyright: ignore[reportPrivateUsage]
)
from work_management_ai.model_gateway.mock import MockModelGateway
from work_management_ai.model_gateway.tool_contracts import ToolItem
from work_management_ai.runtime.contracts import (
    ActorReference,
    AgentBudget,
    AgentHandoffV2,
    AgentRunStatus,
    ContextReference,
    DelegationBrief,
    ResolvedActorContext,
    ToolExecutionResult,
)
from work_management_ai.runtime.manifests import GoalDirectedAgentManifest, load_yaml_resource
from work_management_ai.runtime.specialist_skills import SkillBlock, bind_skills

REF = "investigate_project_risk@1"


class Actors:
    def __init__(self, revoke_at: int) -> None:
        self.count = 0
        self.revoke_at = revoke_at

    async def resolve(self, reference: ActorReference) -> ResolvedActorContext:
        self.count += 1
        return ResolvedActorContext(
            **reference.model_dump(), role="MANAGER", is_active=self.count < self.revoke_at
        )


class OfflineAccess:
    def __init__(self, actor: ActorReference) -> None:
        self.actor = actor

    async def verify(self, handoff: AgentHandoffV2) -> None:
        assert handoff.actor == self.actor
        assert all(
            ref.organization_id == self.actor.organization_id for ref in handoff.context_references
        )


def investigation(revoke_at: int = 99) -> work.WorkInvestigation:
    manifest = load_yaml_resource(
        "work_management_ai.agents.work_intelligence",
        skills.SKILL_WORK_MANIFEST,
        GoalDirectedAgentManifest,
    )
    goal = AgentHandoffV2(
        orchestration_run_id=uuid4(),
        parent_agent_run_id=uuid4(),
        target_agent_id=manifest.agent.id,
        target_agent_version=manifest.agent.version,
        brief=DelegationBrief(objective="Investigate a delay.", expected_result="Verified cause"),
        context_references=(),
        actor=ActorReference(membership_id=uuid4(), organization_id=uuid4()),
        source_turn_ref=uuid4(),
        locale="en",
        timezone="UTC",
        budget=AgentBudget(
            max_iterations=6,
            max_tool_calls=8,
            timeout_seconds=60,
            max_model_attempts=manifest.runtime.max_model_attempts,
            max_input_tokens=manifest.runtime.max_input_tokens,
            max_output_tokens=manifest.runtime.max_output_tokens,
        ),
        step_id="investigate",
        idempotency_key=str(uuid4()),
    )
    binding = bind_skills(
        manifest, skills.work_skill_registry(), "work.answer_question", (REF,), "a" * 64
    )
    return work.WorkInvestigation(
        goal,
        manifest,
        RecordingToolExecutor({}),
        Actors(revoke_at),
        OfflineAccess(goal.actor),
        skill_context=skills.WorkSkillContext(binding=binding, refs=(REF,)),
    )


def gateway() -> MockModelGateway:
    return MockModelGateway(
        fixtures={
            "work_intelligence.en.step:1": {
                "final": {
                    "question_kind": "RISK",
                    "claims": [],
                    "clarification_question": "Which project?",
                    "requested_handoff": None,
                }
            }
        }
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "stage", ["before_load", "before_model", "before_result", "before_tool", "empty_handoff"]
)
async def test_revoke(stage: str) -> None:
    loop = investigation({"before_load": 1, "before_model": 2, "empty_handoff": 99}.get(stage, 3))
    model = gateway()
    if stage in {"before_tool", "empty_handoff"}:
        model = MockModelGateway(
            fixtures={
                "work_intelligence.en.step:1": {
                    "tool_call": {
                        "call_id": "read",
                        "name": "work__read_project_tasks",
                        "arguments": {
                            "project_id": str(uuid4()),
                            "assigned_to_me": False,
                            "page": 1,
                            "limit": 10,
                        },
                    }
                }
            }
        )
    if stage == "empty_handoff":

        class Access:
            async def verify(self, handoff: AgentHandoffV2) -> None:
                assert not handoff.context_references
                if model.step_requests:
                    raise ValueError("SKILL_REVOKED")

        loop.goal_access = Access()
    with (
        patch.object(skills, "load_verified", wraps=skills.load_verified) as read,
        patch.object(work, "authorize_work_action", wraps=work.authorize_work_action) as check,
    ):
        result = await loop.run(model)
    assert result.status == AgentRunStatus.FAILED
    assert result.stop_reason == "WORK_CONTEXT_CHANGED"
    assert read.call_count == int(stage != "before_load")
    assert len(model.step_requests) == int(
        stage in {"before_result", "before_tool", "empty_handoff"}
    )
    assert all(call.kwargs["skills"] == (REF,) for call in check.await_args_list)
    assert not result.evidence and not result.tool_calls_used


@pytest.mark.asyncio
async def test_missing_access_stops_empty_handoff_before_skill_load() -> None:
    loop = investigation()
    loop.goal_access = None
    model = gateway()
    with patch.object(skills, "load_verified", wraps=skills.load_verified) as read:
        result = await loop.run(model)
    assert result.status == AgentRunStatus.FAILED
    assert result.stop_reason == "WORK_CONTEXT_CHANGED"
    assert not model.step_requests and not result.tool_calls_used
    read.assert_not_called()


@pytest.mark.asyncio
async def test_revoked_task_from_read_stops_before_next_model_request() -> None:
    loop = investigation()
    original = loop.handoff
    tasks = [_evidence("TASK", fields={"title": "Review rollout"}) for _ in range(17)]
    tools = RecordingToolExecutor({"work.read_my_tasks": _tool_result(*tasks)})
    loop.tools = tools

    class Access:
        async def verify(self, handoff: AgentHandoffV2) -> None:
            assert len(handoff.context_references) <= 16
            if tools.requests and any(
                ref.resource_id == tasks[-1].resource_id for ref in handoff.context_references
            ):
                raise ValueError("CONTEXT_DENIED")

    loop.goal_access = Access()
    model = MockModelGateway(
        fixtures={
            "work_intelligence.en.step:1": {
                "tool_call": {
                    "call_id": "read",
                    "name": "work__read_my_tasks",
                    "arguments": {"status": None, "due_from": None, "due_to": None, "limit": 20},
                }
            }
        }
    )
    result = await loop.run(model)
    assert len(model.step_requests) == 1
    assert [request.tool_id for request in tools.requests] == ["work.read_my_tasks"]
    assert loop.handoff is original and not original.context_references
    assert result.status == AgentRunStatus.FAILED
    assert result.stop_reason == "WORK_CONTEXT_CHANGED"
    assert not result.evidence and not result.typed_output["evidence"]


@pytest.mark.asyncio
@pytest.mark.parametrize("tamper", ["operation", "agent_version", "pin", "body", "ref"])
async def test_untrusted_selection(tamper: str) -> None:
    loop = investigation()
    ctx = loop.skill_context
    assert ctx is not None
    if tamper == "body":
        block = SkillBlock(ref=REF, text="unverified", digest="0" * 64)
        ctx = ctx.model_copy(update={"blocks": (block,)})
    elif tamper == "ref":
        ctx = ctx.model_copy(update={"refs": ("construct_project_plan@2",)})
    else:
        change = {"pins": ()} if tamper == "pin" else {tamper: "1.3.0"}
        ctx = ctx.model_copy(update={"binding": ctx.binding.model_copy(update=change)})
    loop.skill_context = ctx
    model = gateway()
    with patch.object(skills, "load_verified") as read:
        result = await loop.run(model)
    assert result.status == AgentRunStatus.FAILED
    assert not model.step_requests and not result.tool_calls_used
    read.assert_not_called()


@pytest.mark.asyncio
async def test_investigation_keeps_graph_read_after_two_model_calls() -> None:
    loop = investigation()
    await loop.run(gateway())
    # Simulate the remaining input after two Orchid reads.
    loop.input_used = 8_967
    loop.attempts = 2
    loop.calls = 2
    history = (ToolItem(kind="message", role="user", content="x" * 3000),)
    request = await loop.prepare_step(3, history, (), None)
    assert any(tool.reference == "work.read_dependency_graph@1" for tool in request.tools)
    bound, _ = await loop.reserve_model_step(3, 1, request)
    assert 24_000 < loop.input_used + bound <= 508_000
    assert loop.sent_skill_refs[-1] == (REF,)


@pytest.mark.asyncio
async def test_omit_before_losing_tools_or_evidence() -> None:
    loop = investigation()
    model = gateway()
    await loop.run(model)
    assert loop.sent_skill_refs == [(REF,)]
    ctx = loop.skill_context
    assert ctx and ctx.blocks and "blocks" not in ctx.model_dump()
    # Size the same step without the optional block using the normal reservation.
    plain = investigation()
    plain.handoff = loop.handoff
    plain.goal_access = loop.goal_access
    plain.skill_context = ctx.model_copy(update={"refs": (), "blocks": ()})
    with patch.object(skills, "load_verified") as loader:
        await plain.run(gateway())
        loader.assert_not_called()
    assert plain.sent_skill_refs == [()]
    plain.input_used = 0
    evidence = ToolItem(kind="message", role="user", content="Verified final edge")
    base = await plain.prepare_step(2, (evidence,), (), None)
    assert base.tools
    bound, _ = await plain.reserve_model_step(2, 1, base)
    loop.input_used = loop.handoff.budget.max_input_tokens - bound
    limited = await loop.prepare_step(2, (evidence,), (), None)
    await loop.reserve_model_step(2, 1, limited)
    assert limited.items == base.items and limited.tools == base.tools
    assert loop.sent_skill_refs == [(REF,), ()]


@pytest.mark.asyncio
async def test_revoke_during_last_risk_read_withholds_fallback_evidence() -> None:
    loop = investigation(revoke_at=3)
    task_id = uuid4()
    risk = EvidenceItem(
        evidence_id=f"RISK_CONTEXT:{task_id}:{'a' * 64}",
        resource_type="RISK_CONTEXT",
        resource_id=task_id,
        fields={"rationale": "Awaiting sign-off"},
        observed_at=datetime.now(UTC),
    )
    loop.observe(risk, context_reference(risk, loop.handoff.actor, fingerprint="a" * 64))
    loop.tools = RecordingToolExecutor(
        {"risk.read": ToolExecutionResult(status="SUCCEEDED", typed_output={})}
    )
    result = await loop.fallback("BUDGET_EXHAUSTED")
    assert result.tool_calls_used == 1
    assert result.stop_reason == "WORK_CONTEXT_CHANGED"
    assert not result.evidence and not result.typed_output["evidence"]


@pytest.mark.asyncio
async def test_empty_blocker_fallback_rechecks_access() -> None:
    loop = investigation(revoke_at=1)
    loop.empty_blocker_refs = (
        ContextReference(
            reference_id=uuid4(),
            organization_id=loop.handoff.actor.organization_id,
            resource_type="TASK",
            resource_id=uuid4(),
            observed_at=datetime.now(UTC),
        ),
    )
    result = await loop.fallback("WORK_VERIFIED_EVIDENCE_ONLY")
    assert result.status == AgentRunStatus.FAILED
    assert not result.evidence
