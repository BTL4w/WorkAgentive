from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from work_management_ai.agents.risk.harness import RiskHarness
from work_management_ai.agents.risk.tests.test_harness import Actors, Tools, handoff
from work_management_ai.model_gateway.contracts import ModelUsage
from work_management_ai.model_gateway.mock import MockModelGateway
from work_management_ai.runtime.contracts import (
    AgentHandoffV2,
    AgentRunStatus,
    ContextReference,
    DelegationBrief,
    JsonValue,
    ToolExecutionRequest,
    ToolExecutionResult,
)


class RiskChain(Tools):
    def __init__(self) -> None:
        super().__init__()
        self.upstream, self.cause = uuid4(), uuid4()
        self.drift: UUID | None = None
        self.denied: UUID | None = None
        self.before = {
            self.task: self.snapshot,
            self.upstream: self._upstream(self.upstream, "b", "Integration"),
            self.cause: self._upstream(self.cause, "c", "Credentials"),
        }
        self._edge(self.task, self.upstream, "Integration")
        self._edge(self.upstream, self.cause, "Credentials")
        self.before[self.cause]["permitted_sources"] = [
            {
                "id": "blocker:credentials",
                "kind": "BLOCKER",
                "values": {
                    "text": "Vendor has not issued credentials",
                    "severity": "HIGH",
                    "status": "OPEN",
                },
            }
        ]

    def _upstream(self, task: UUID, fingerprint: str, title: str) -> dict[str, JsonValue]:
        return {
            **self.snapshot,
            "task_id": str(task),
            "fingerprint": fingerprint * 64,
            "permitted_sources": [
                {"id": f"task:{task}", "kind": "TASK", "values": {"title": title}}
            ],
        }

    def _edge(self, task: UUID, predecessor: UUID, title: str) -> None:
        facts = self.before[task]["permitted_sources"]
        assert isinstance(facts, list)
        facts.append(
            {
                "id": f"dependency:{predecessor}",
                "kind": "DEPENDENCY",
                "values": {
                    "predecessor_task_id": str(predecessor),
                    "version": 2,
                    "title": title,
                    "status": "IN_PROGRESS",
                    "overdue": True,
                },
            }
        )

    async def execute(self, request: ToolExecutionRequest) -> ToolExecutionResult:
        self.calls.append(request)
        target = request.typed_input["task_reference"]
        assert isinstance(target, str)
        task = self.task if target == "Checkout" else UUID(target)
        if task == self.denied:
            return ToolExecutionResult(
                status="REJECTED", typed_output={}, safe_error_code="RISK_CONTEXT_UNAVAILABLE"
            )
        snapshot = self.before[task]
        expected = request.typed_input["expected_fingerprint"]
        if expected is not None and (task == self.drift or expected != snapshot["fingerprint"]):
            return ToolExecutionResult(status="REJECTED", typed_output={}, safe_error_code="STALE")
        return ToolExecutionResult(status="SUCCEEDED", typed_output=snapshot)


class Access:
    async def verify(self, handoff: AgentHandoffV2) -> None:
        assert all(
            ref.organization_id == handoff.actor.organization_id
            for ref in handoff.context_references
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case",
    [
        "success",
        "named",
        "risk_pin",
        "stale",
        "denied",
        "unrelated",
        "read_budget",
        "shared_tools",
        "shared_models",
    ],
)
async def test_risk_loop_follows_verified_predecessors(
    case: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    if case in {"shared_tools", "shared_models"}:
        from types import SimpleNamespace

        from work_management_ai.runtime.tool_loop_contracts import ToolLoopUsage

        allowance = ToolLoopUsage(
            total_tool_calls=2 if case == "shared_tools" else 8,
            total_model_requests=1 if case == "shared_models" else 5,
        )
        monkeypatch.setattr(
            "work_management_ai.agents.risk.tool_loop.current_candidate_budget",
            lambda: SimpleNamespace(allowance=allowance),
        )

    tools = RiskChain()
    if case == "stale":
        tools.drift = tools.cause
    if case == "denied":
        tools.denied = tools.upstream
    legacy = handoff(tools, "en")
    ref = ContextReference(
        reference_id=uuid4(),
        resource_type="RISK_CONTEXT" if case == "risk_pin" else "TASK",
        resource_id=tools.task,
        organization_id=legacy.actor.organization_id,
        version=2,
        fingerprint="a" * 64 if case == "risk_pin" else None,
        observed_at=datetime.now(UTC),
    )
    goal = AgentHandoffV2.model_validate(
        {
            **legacy.model_dump(
                exclude={"schema_version", "capability", "objective", "typed_input"}
            ),
            "target_agent_version": "1.2.0",
            "budget": legacy.budget.model_copy(
                update={
                    "max_model_attempts": 5,
                    "max_iterations": 5,
                    "max_tool_calls": 2 if case == "read_budget" else 8,
                }
            ),
            "context_references": () if case == "named" else (ref,),
            "locale": "en",
            "source_turn_ref": uuid4(),
            "timezone": "UTC",
            "brief": DelegationBrief(
                objective="Why is Checkout at risk?", expected_result="Verified causes"
            ),
        }
    )
    final = {
        "observation_explanations": [
            {
                "observation_ids": ["observation:0"],
                "source_ids": ["task:1:v2"],
                "assertions": [
                    {"source_id": "task:1:v2", "field": "status", "value": "IN_PROGRESS"}
                ],
            }
        ],
        "upstream_task_ids": [str(tools.cause)]
        if case in ("success", "named", "risk_pin", "stale")
        else [],
        "limitations": [],
        "recommendations": [],
        "replan_requested": False,
    }
    targets = {
        "named": ("Checkout", str(tools.upstream), str(tools.cause)),
        "denied": (str(tools.upstream),),
        "unrelated": (str(uuid4()),),
        "read_budget": (),
        "shared_tools": (),
        "shared_models": (),
    }.get(case, (str(tools.upstream), str(tools.cause)))
    fixtures: dict[str, object] = {
        f"risk.en.step:{step}": {
            "tool_call": {
                "call_id": f"read-{step}",
                "name": "risk__read",
                "arguments": {"task_reference": target},
            }
        }
        for step, target in enumerate(targets, 1)
    }
    fixtures[f"risk.en.step:{len(targets) + 1}"] = {"final": final}
    gateway = MockModelGateway(
        fixtures=fixtures, usage_fixtures={key: ModelUsage(160, 30) for key in fixtures}
    )
    result = await RiskHarness(
        model_gateway=gateway,
        native_gateway=gateway,
        tool_executor=tools,
        actor_resolver=Actors(),
        goal_access=Access(),
    ).run(goal)

    if case == "success":
        assert [r.max_output_tokens for r in gateway.step_requests] == [4000, 3970, 3940]
    if case == "stale":
        assert result.status is AgentRunStatus.FAILED
        assert "score" not in result.typed_output
        return
    assert result.status is AgentRunStatus.COMPLETED
    assert result.agent_version == "1.2.0"
    assert result.typed_output["score"] == "92"
    assert result.tool_calls_used == len(tools.calls)
    if case in {"success", "named", "risk_pin"}:
        assert {item.resource_id for item in result.evidence} == {
            tools.task,
            tools.upstream,
            tools.cause,
        }
        assert len(tools.calls) == 6
        assert "Vendor has not issued credentials" in str(result.typed_output["upstream_findings"])
        assert str(tools.cause) in str(result.typed_output["upstream_findings"])
    else:
        assert len(tools.calls) == (3 if case == "denied" else 2)
        assert not result.typed_output.get("upstream_findings")
    if case == "denied":
        assert "UPSTREAM_CONTEXT_INCOMPLETE" in str(result.typed_output["explanation"])
    if case == "risk_pin":
        assert tools.calls[0].typed_input["expected_fingerprint"] == ref.fingerprint
    if case in {"shared_tools", "shared_models"}:
        assert goal.budget.max_tool_calls == 8 and goal.budget.max_model_attempts == 5
    if case in {"read_budget", "shared_tools", "shared_models"}:
        assert gateway.step_requests[0].tools == ()
