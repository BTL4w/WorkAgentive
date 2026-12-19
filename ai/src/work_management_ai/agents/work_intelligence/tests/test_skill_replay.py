"""Scripted Work trajectories exercise the harness, without judging a live model."""

import json
from hashlib import sha256
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

import pytest
from pydantic import BaseModel

from work_management_ai.agents.work_intelligence import investigation_skill, tool_loop
from work_management_ai.agents.work_intelligence.harness import WorkIntelligenceHarness
from work_management_ai.agents.work_intelligence.investigation_skill import (
    WorkSkillContext,
    work_skill_registry,
)
from work_management_ai.model_gateway.contracts import ModelUsage
from work_management_ai.model_gateway.mock import MockModelGateway
from work_management_ai.model_gateway.tool_contracts import ToolModelRequest
from work_management_ai.runtime.contracts import (
    ActorReference,
    AgentHandoffV2,
    AgentRunStatus,
    DelegationBrief,
    ResolvedActorContext,
    ToolExecutionRequest,
    ToolExecutionResult,
)
from work_management_ai.runtime.manifests import GoalDirectedAgentManifest, load_yaml_resource
from work_management_ai.runtime.specialist_skills import SkillBlock, bind_skills, load_verified

from .test_harness import (
    RecordingToolExecutor,
    _actor,  # pyright: ignore[reportPrivateUsage]
    _evidence,  # pyright: ignore[reportPrivateUsage]
    _handoff,  # pyright: ignore[reportPrivateUsage]
    _output,  # pyright: ignore[reportPrivateUsage]
    _tool_result,  # pyright: ignore[reportPrivateUsage]
)
from .test_skill_access import OfflineAccess

_PACKAGE = "work_management_ai.agents.work_intelligence"
_REFS = ("investigate_project_risk@1",)


def test_investigation_manifest() -> None:
    previous = load_yaml_resource(_PACKAGE, "agent.v1_3.yaml", GoalDirectedAgentManifest)
    current = load_yaml_resource(_PACKAGE, "agent.v1_4.yaml", GoalDirectedAgentManifest)
    assert current.agent.version == "1.4.0"
    assert current.allowed_skills == _REFS
    assert previous.runtime.max_input_tokens == 24_000
    assert (current.runtime.max_input_tokens, current.runtime.max_output_tokens) == (508_000, 4_000)
    assert (
        current.model_copy(
            update={
                "agent": current.agent.model_copy(update={"version": "1.3.0"}),
                "allowed_skills": (),
                "runtime": current.runtime.model_copy(
                    update={"max_input_tokens": previous.runtime.max_input_tokens}
                ),
            }
        )
        == previous
    )


class _Actors:
    async def resolve(self, reference: ActorReference) -> ResolvedActorContext:
        return ResolvedActorContext(**reference.model_dump(), role="MANAGER", is_active=True)


def _payload(request: ToolModelRequest[BaseModel]) -> bytes:
    # The gateway contract excludes these fields from its default wire serialization.
    return json.dumps(
        {
            **request.model_dump(mode="json", exclude={"invocation_key"}),
            "response_schema": request.response_schema.model_json_schema(),
            "model_policy": request.model_policy,
        },
        ensure_ascii=False,
    ).encode()


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["normal", "graph", "compact", "repair", "A1", "A2", "B5", "C5"])
async def test_skill_replay(case: str) -> None:
    body = (Path(__file__).parents[5] / "tests/fixtures/investigation-v1.md").read_text()
    block = SkillBlock(ref=_REFS[0], text=body, digest=sha256(body.encode()).hexdigest())
    manifest = load_yaml_resource(_PACKAGE, "agent.v1_4.yaml", GoalDirectedAgentManifest)
    context = WorkSkillContext(
        binding=bind_skills(
            manifest, work_skill_registry(), "work.answer_question", _REFS, "a" * 64
        ),
        refs=_REFS,
    )
    legacy = _handoff(_actor(), question="Explain the delay and trace both affected branches.")
    goal = AgentHandoffV2.model_validate(
        {
            **legacy.model_dump(
                exclude={"schema_version", "typed_input", "objective", "capability"}
            ),
            "target_agent_version": "1.3.0",
            "source_turn_ref": uuid4(),
            "timezone": "UTC",
            "locale": "en",
            "brief": DelegationBrief(
                objective=legacy.objective, expected_result="Cited cause and links"
            ),
            "budget": legacy.budget.model_copy(
                update={
                    "max_tool_calls": 3,
                    "max_model_attempts": 0 if case == "A1" else 5,
                }
            ),
        }
    )
    project = str(uuid4())
    tasks = [
        _evidence(
            "TASK",
            fields={
                "project_id": project,
                "title": f"Package {i}" if i else "Milestone",
                "status": "TO_DO",
            },
        )
        for i in range(8)
    ]
    # Two branches converge at the milestone. The seventh edge closes the second branch.
    edges = [
        _evidence(
            "DEPENDENCY",
            fields={
                "predecessor_task_id": str(tasks[i].resource_id),
                "successor_task_id": str(tasks[j].resource_id),
            },
        )
        for i, j in [(1, 0), (2, 1), (3, 2), (5, 4), (6, 5), (7, 6), (4, 0)]
    ]
    root = tasks[0]
    page = _tool_result(root)
    graph = _tool_result(root, tasks[4], edges[-1])
    if case == "graph":
        graph.typed_output["next_page"] = 2
    elif case == "A2":
        graph = _tool_result(*tasks, *edges[:5])
        graph.typed_output["next_page"] = 2
        page.typed_output["next_page"] = 2
    else:
        # A partial read requires a final or repair step instead of records-only fallback.
        page.typed_output["next_page"] = 2

    class Reads(RecordingToolExecutor):
        async def execute(self, request: ToolExecutionRequest) -> ToolExecutionResult:
            first = await super().execute(request)
            if request.typed_input["page"] == 2:
                return _tool_result(*tasks[4:7], *edges[5:]) if case == "A2" else _tool_result()
            return first

    steps: list[object] = []

    def read(name: str, **arguments: object) -> None:
        steps.append(
            {
                "tool_call": {
                    "call_id": f"call-{len(steps)}",
                    "name": "work__" + name,
                    "arguments": arguments,
                }
            }
        )

    def answer(ids: list[str]) -> None:
        steps.append(
            {
                "final": {
                    "question_kind": "RISK",
                    "claims": [
                        {
                            "text": "Milestone",
                            "evidence_ids": ids,
                            "assertions": [
                                {"evidence_id": ids[0], "field": "title", "value_json": "Milestone"}
                            ],
                        }
                    ],
                    "clarification_question": None,
                    "requested_handoff": None,
                }
            }
        )

    if case != "A1":
        if case == "C5":
            read(
                "search_tasks", project_id=project, title="Milestone", assigned_to_me=False, page=1
            )
        else:
            read("read_project_tasks", project_id=project, assigned_to_me=True, page=1, limit=20)
        ids = [root.evidence_id]
        if case not in {"B5", "C5"}:
            for number in range(1, 3 if case in {"graph", "A2"} else 2):
                read(
                    "read_dependency_graph",
                    task_id=str(root.resource_id),
                    direction="UPSTREAM",
                    page=number,
                    limit=5,
                    max_depth=6,
                )
            ids.extend(edge.evidence_id for edge in (edges[:-1] if case == "A2" else edges[-1:]))
        if case != "graph":
            if case == "repair":
                answer(["unknown"])
            answer(ids)

    fixtures = {f"work_intelligence.en.step:{i}": v for i, v in enumerate(steps, 1)}
    usage = {key: ModelUsage(500, 60) for key in fixtures}
    if case in {"graph", "compact"}:
        remaining = 13500 if case == "graph" else 8200
        usage["work_intelligence.en.step:2"] = ModelUsage(
            goal.budget.max_input_tokens - remaining - 500, 60
        )

    captures: list[tuple[ToolModelRequest[BaseModel], ...]] = []
    for arm in "ABC":
        gateway = MockModelGateway(fixtures=fixtures, usage_fixtures=usage)
        executor = Reads(
            {
                "work.read_project_tasks": page,
                "work.search_tasks": page,
                "work.read_dependency_graph": graph,
            }
        )
        harness = WorkIntelligenceHarness(
            model_gateway=MockModelGateway(fixtures={}),
            native_gateway=gateway,
            tool_executor=executor,
            actor_resolver=_Actors(),
            goal_access=OfflineAccess(goal.actor),
            skill_context=None if arm == "A" else context,
        )
        verified = Mock(wraps=load_verified)
        loader = Mock(return_value=(block,)) if arm == "B" else verified
        with (
            patch.object(investigation_skill, "load_verified", loader),
            patch.object(
                tool_loop, "authorize_work_action", wraps=tool_loop.authorize_work_action
            ) as authorized,
        ):
            result = await harness.run(
                goal if arm == "A" else goal.model_copy(update={"target_agent_version": "1.4.0"})
            )
            assert authorized.await_count and all(
                call.kwargs["skills"] == (() if arm == "A" else _REFS)
                for call in authorized.await_args_list
            )
            assert verified.call_count == int(arm == "C")
        requests = gateway.step_requests
        captures.append(requests)
        assert len(requests) == len(steps), result.stop_reason
        if case == "A1":
            assert result.stop_reason == "BUDGET_EXHAUSTED"
            assert not executor.requests
            continue
        assert result.status is AgentRunStatus.COMPLETED, result.stop_reason
        output = _output(result)
        assert output.read_coverage and body.strip().splitlines()[0] not in str(result.typed_output)
        visible = {item.evidence_id for item in output.evidence}
        if case in {"B5", "C5"}:
            assert visible == {root.evidence_id}
            assert len(output.read_coverage) == 1 and output.read_coverage[0].read == 1
            continue
        assert edges[-1].evidence_id in str(requests[-1].items)
        if case == "A2":
            assert [(p.read, p.shown) for p in output.read_coverage[1:]] == [(5, 5), (2, 1)]
            assert edges[-1].evidence_id not in visible
        else:
            assert edges[-1].evidence_id in visible
        if case == "graph":
            assert output.read_coverage[-1].filters["page"] == 2
            assert [tool.reference for tool in requests[-1].tools] == [
                "work.read_dependency_graph@1"
            ]
        if case in {"compact", "repair"}:
            assert (
                edges[-1].evidence_id
                in json.loads(str(requests[-1].items[2].content))["untrusted_data"]
            )
            assert (requests[-1].items[-1].role == "developer") == (case == "repair")

    for a, b, c in zip(*captures, strict=True):
        assert _payload(b) == _payload(c)
        assert a.tools == c.tools
        assert a.items[1:] == c.items[1:]
        assert a.items[1].role == "user" and legacy.objective in str(a.items[1].content)
        assert a.items[0].role == c.items[0].role == "system"
        assert c.items[0].content == f"{a.items[0].content}\n\n{body}"
        heading = body.strip().splitlines()[0]
        assert heading not in a.model_dump_json()
        assert c.model_dump_json().count(heading) == 1
