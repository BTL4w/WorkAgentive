from datetime import UTC, datetime
from uuid import uuid4

import pytest

from work_management_ai.agents.risk.harness import RiskHarness
from work_management_ai.model_gateway.mock import MockModelGateway
from work_management_ai.runtime.contracts import (
    ActorReference,
    AgentBudget,
    AgentHandoff,
    AgentHandoffV2,
    AgentId,
    AgentRunStatus,
    ContextReference,
    DelegationBrief,
    GoalDirectedAgentResult,
    InteractionOutcome,
    JsonValue,
    ResolvedActorContext,
    ToolExecutionRequest,
    ToolExecutionResult,
)


class Actors:
    async def resolve(self, reference: ActorReference) -> ResolvedActorContext:
        return ResolvedActorContext(**reference.model_dump(), role="MANAGER", is_active=True)


class Tools:
    def __init__(self):
        self.task = uuid4()
        self.assessment = uuid4()
        self.changed = False
        self.name_missing = False
        self.calls: list[ToolExecutionRequest] = []
        self.snapshot: dict[str, JsonValue] = dict(
            task_id=str(self.task),
            task_version=2,
            risk_assessment_id=str(self.assessment),
            version=1,
            fingerprint="a" * 64,
            state="READY",
            score="92",
            band="HIGH",
            scope="MANAGER",
            permitted_sources=[dict(id="task:1:v2", kind="TASK", values={"status": "IN_PROGRESS"})],
            observations=[dict(id="observation:0", text="Near deadline", source_ids=["task:1:v2"])],
            rationale="Stored rationale",
            limitations=[],
            recommendations=["Review blocker"],
            affected_week_ids=[],
        )

    async def execute(self, request: ToolExecutionRequest) -> ToolExecutionResult:
        self.calls.append(request)
        if self.name_missing:
            return ToolExecutionResult(
                status="REJECTED", typed_output={}, safe_error_code="TASK_AMBIGUOUS_OR_NOT_FOUND"
            )
        if self.changed and len(self.calls) > 1:
            return ToolExecutionResult(status="REJECTED", typed_output={}, safe_error_code="STALE")
        return ToolExecutionResult(status="SUCCEEDED", typed_output=self.snapshot)


def handoff(tools: Tools, locale: str = "vi", **extra: JsonValue) -> AgentHandoff:
    return AgentHandoff(
        orchestration_run_id=uuid4(),
        parent_agent_run_id=uuid4(),
        target_agent_id=AgentId.RISK,
        target_agent_version="1.0.0",
        capability="risk.explain",
        objective="Explain risk",
        typed_input={
            "task_reference": str(tools.task),
            "locale": locale,
            "question": "Explain risk",
            **extra,
        },
        context_references=(),
        actor=ActorReference(organization_id=uuid4(), membership_id=uuid4()),
        budget=AgentBudget(
            max_iterations=4, max_tool_calls=4, max_model_attempts=1, timeout_seconds=90
        ),
        step_id="risk",
        idempotency_key="risk-test",
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["pinned", "named_en", "named_vi", "missing", "unresolved"])
async def test_goal_handoff_uses_pinned_or_resolved_task(case: str):
    tools = Tools()
    tools.name_missing = case == "unresolved"
    legacy = handoff(tools)
    ref = ContextReference(
        reference_id=uuid4(),
        organization_id=legacy.actor.organization_id,
        resource_type="task",
        resource_id=tools.task,
        version=2,
        observed_at=datetime.now(UTC),
    )
    goal = AgentHandoffV2.model_validate(
        {
            **legacy.model_dump(
                exclude={"schema_version", "typed_input", "objective", "capability"}
            ),
            "target_agent_version": "1.1.0",
            "locale": "vi",
            "timezone": "UTC",
            "source_turn_ref": uuid4(),
            "context_references": (ref,) if case == "pinned" else (),
            "brief": DelegationBrief(
                objective={
                    "named_en": 'Explain the risk of task "Checkout".',
                    "named_vi": "Checkout có nguy cơ trễ không?",
                    "unresolved": "Explain risk for task Checkout",
                }.get(case, legacy.objective),
                expected_result="Verified risk",
            ),
        }
    )

    class Access:
        async def verify(self, handoff: AgentHandoffV2) -> None:
            assert handoff.context_references == (ref,)

    result = await RiskHarness(
        model_gateway=MockModelGateway(
            fixtures={
                "risk.vi.resolve_task": {"task_title": None if case == "missing" else "Checkout"}
            }
        ),
        tool_executor=tools,
        actor_resolver=Actors(),
        goal_access=Access(),
    ).run(goal)
    assert isinstance(result, GoalDirectedAgentResult)
    if case in {"pinned", "named_en", "named_vi"}:
        assert result.status is AgentRunStatus.COMPLETED
        assert result.resolved_action == "risk.explain"
        (evidence,) = result.evidence
        assert evidence.organization_id == goal.actor.organization_id
        assert evidence.resource_type == "RISK_CONTEXT"
        assert evidence.resource_id == tools.task
        assert evidence.version == tools.snapshot["task_version"]
        assert evidence.fingerprint == tools.snapshot["fingerprint"]
        assert evidence.freshness_required
        assert [call.typed_input["task_reference"] for call in tools.calls] == [
            str(tools.task) if case == "pinned" else "Checkout",
            str(tools.task),
        ]
    else:
        assert not result.evidence
        assert result.interaction_outcome is InteractionOutcome.NEEDS_INPUT
        assert result.resolved_action is None
        assert result.tool_calls_used == len(tools.calls) == int(case == "unresolved")


@pytest.mark.asyncio
@pytest.mark.parametrize("locale", ["vi", "en"])
async def test_risk_explanation_cannot_overwrite_persisted_ai_score(locale: str):
    tools = Tools()
    gateway = MockModelGateway(
        fixtures={
            f"risk.{locale}.explain": dict(
                observation_explanations=[
                    dict(
                        observation_ids=["observation:0"],
                        source_ids=["task:1:v2"],
                        assertions=[
                            dict(source_id="task:1:v2", field="status", value="IN_PROGRESS")
                        ],
                    )
                ],
                limitations=[],
                recommendations=["Review blocker"],
                replan_requested=True,
            )
        }
    )
    result = await RiskHarness(
        model_gateway=gateway, tool_executor=tools, actor_resolver=Actors()
    ).run(handoff(tools, locale))
    assert result.status is AgentRunStatus.COMPLETED
    assert result.typed_output["score"] == tools.snapshot["score"] == "92"
    assert result.typed_output["fallback"] is False
    from work_management_ai.agents.risk.contracts import RiskCardContent

    card = RiskCardContent.model_validate(result.typed_output)
    assert card.explanation.observation_explanations[0].text == "Near deadline"
    assert result.requested_handoff is not None
    assert result.requested_handoff.target_capability == "planning.revise"
    assert {r.tool_id for r in tools.calls} == {"risk.read"}
    assert result.model_attempts_used == 1
    assert result.iterations_used <= 4


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "output",
    [
        dict(score="0"),
        dict(
            observation_explanations=[
                dict(
                    observation_ids=["observation:0"],
                    source_ids=["other-tenant"],
                )
            ],
            limitations=[],
            recommendations=[],
            replan_requested=False,
        ),
    ],
)
async def test_invalid_or_ungrounded_output_falls_back_to_stored_facts(
    output: dict[str, JsonValue],
):
    tools = Tools()
    result = await RiskHarness(
        model_gateway=MockModelGateway(fixtures={"risk.vi.explain": output}),
        tool_executor=tools,
        actor_resolver=Actors(),
    ).run(handoff(tools))
    assert result.status is AgentRunStatus.COMPLETED
    assert result.typed_output["fallback"] is True
    assert result.typed_output["rationale"] == "Stored rationale"
    assert result.typed_output["score"] == "92"


@pytest.mark.asyncio
async def test_revocation_or_stale_source_after_model_removes_sensitive_output():
    tools = Tools()
    tools.changed = True
    result = await RiskHarness(
        model_gateway=MockModelGateway(fixtures={}), tool_executor=tools, actor_resolver=Actors()
    ).run(handoff(tools))
    assert result.status is AgentRunStatus.FAILED
    assert "score" not in result.typed_output
    assert "rationale" not in result.typed_output


@pytest.mark.asyncio
async def test_model_cannot_grant_authority_or_tools():
    tools = Tools()
    result = await RiskHarness(
        model_gateway=MockModelGateway(fixtures={}), tool_executor=tools, actor_resolver=Actors()
    ).run(handoff(tools, role="MANAGER"))
    assert result.status is AgentRunStatus.FAILED
    assert not tools.calls


@pytest.mark.asyncio
async def test_timeout_uses_stored_rationale_with_one_attempt():
    from work_management_ai.model_gateway.errors import ModelTimeoutError

    tools = Tools()
    result = await RiskHarness(
        model_gateway=MockModelGateway(fixtures={"risk.vi.explain": ModelTimeoutError("timeout")}),
        tool_executor=tools,
        actor_resolver=Actors(),
    ).run(handoff(tools))
    assert result.status is AgentRunStatus.COMPLETED
    assert result.typed_output["fallback"] is True
    assert result.model_attempts_used == 1


@pytest.mark.asyncio
async def test_cross_tenant_handoff_context_is_rejected_before_model_or_tool():
    from datetime import UTC, datetime

    from work_management_ai.runtime.contracts import ContextReference

    tools = Tools()
    value = handoff(tools).model_copy(
        update={
            "context_references": (
                ContextReference(
                    reference_id=uuid4(),
                    organization_id=uuid4(),
                    resource_type="TASK",
                    resource_id=tools.task,
                    observed_at=datetime.now(UTC),
                ),
            )
        }
    )
    result = await RiskHarness(
        model_gateway=MockModelGateway(fixtures={}), tool_executor=tools, actor_resolver=Actors()
    ).run(value)
    assert result.status is AgentRunStatus.FAILED
    assert not tools.calls and result.model_attempts_used == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "text",
    [
        "The recorded risk score is 0 and the task is DONE.",
        "Điểm rủi ro là 0 và công việc đã hoàn thành.",
        "No further work remains on this task.",
    ],
)
async def test_citations_cannot_make_model_generated_factual_prose_publishable(text: str):
    tools = Tools()
    output = {
        "observation_explanations": [
            {
                "text": text,
                "observation_ids": ["observation:0"],
                "source_ids": ["task:1:v2"],
                "assertions": [
                    {"source_id": "task:1:v2", "field": "status", "value": "IN_PROGRESS"}
                ],
            }
        ],
        "limitations": [],
        "recommendations": ["Review blocker"],
        "replan_requested": False,
    }
    result = await RiskHarness(
        model_gateway=MockModelGateway(fixtures={"risk.vi.explain": output}),
        tool_executor=tools,
        actor_resolver=Actors(),
    ).run(handoff(tools))
    assert result.typed_output["fallback"] is True
    assert result.typed_output["score"] == "92"


@pytest.mark.asyncio
@pytest.mark.parametrize("incorrect", [False, True])
async def test_assessment_score_and_source_status_assertions(incorrect: bool):
    tools = Tools()
    output = {
        "observation_explanations": [
            {
                "observation_ids": ["observation:0"],
                "source_ids": ["task:1:v2"],
                "assertions": [
                    {
                        "source_id": "task:1:v2",
                        "field": "status",
                        "value": "DONE" if incorrect else "IN_PROGRESS",
                    },
                    {
                        "source_id": f"assessment:{tools.assessment}",
                        "field": "score",
                        "value": "92",
                    },
                ],
            }
        ],
        "limitations": [],
        "recommendations": [],
        "replan_requested": False,
    }
    result = await RiskHarness(
        model_gateway=MockModelGateway(fixtures={"risk.vi.explain": output}),
        tool_executor=tools,
        actor_resolver=Actors(),
    ).run(handoff(tools))
    assert result.status is AgentRunStatus.COMPLETED
    assert result.typed_output["fallback"] is incorrect


@pytest.mark.asyncio
@pytest.mark.parametrize("fallback", [False, True])
@pytest.mark.parametrize("missing_source", [False, True])
async def test_complete_stored_observation_requires_all_its_sources(
    fallback: bool, missing_source: bool
) -> None:
    from work_management_ai.agents.risk.contracts import RiskCardContent

    tools = Tools()
    sources = tools.snapshot["permitted_sources"]
    assert isinstance(sources, list)
    if not missing_source:
        sources.append({"id": "dependency:2", "kind": "DEPENDENCY", "values": {"overdue": True}})
    tools.snapshot["observations"] = [
        {"id": "observation:0", "text": "Two facts", "source_ids": ["task:1:v2", "dependency:2"]}
    ]
    selection = {
        "observation_explanations": [
            {
                "observation_ids": ["observation:0"],
                "source_ids": ["task:1:v2"],
                "assertions": [
                    {"source_id": "task:1:v2", "field": "status", "value": "IN_PROGRESS"}
                ],
            }
        ],
        "limitations": [],
        "recommendations": [],
        "replan_requested": False,
    }
    result = await RiskHarness(
        model_gateway=MockModelGateway(fixtures={} if fallback else {"risk.vi.explain": selection}),
        tool_executor=tools,
        actor_resolver=Actors(),
    ).run(handoff(tools))
    if missing_source:
        assert result.status is AgentRunStatus.FAILED
        assert "score" not in result.typed_output
        return
    card = RiskCardContent.model_validate(result.typed_output)
    assert card.fallback is fallback
    assert card.explanation.observation_explanations[0].source_ids == ("task:1:v2", "dependency:2")


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["PENDING", "STALE", "UNAVAILABLE"])
async def test_fallback_without_a_judgment_preserves_only_available_facts(state: str) -> None:
    from work_management_ai.agents.risk.contracts import RiskCardContent

    tools = Tools()
    tools.snapshot.update(
        state=state,
        score=None,
        band=None,
        rationale="",
        recommendations=[],
        limitations=["RISK_UNAVAILABLE"],
        observations=[{"id": "fact:task:1:v2", "text": "raw data", "source_ids": ["task:1:v2"]}],
    )
    result = await RiskHarness(
        model_gateway=MockModelGateway(fixtures={}), tool_executor=tools, actor_resolver=Actors()
    ).run(handoff(tools))
    card = RiskCardContent.model_validate(result.typed_output)
    assert card.state == state and card.score is None and card.band is None
    assert card.fallback and not card.explanation.observation_explanations
    assert not card.rationale and not card.explanation.recommendations
    assert card.explanation.limitations == ("RISK_UNAVAILABLE",)
    assert card.permitted_sources[0].id == "task:1:v2"
    assert result.requested_handoff is None
