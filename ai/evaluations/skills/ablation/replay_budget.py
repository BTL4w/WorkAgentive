"""Offline replay of the third Work read with equal history and measured usage."""

import asyncio
import json
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

from orchid_budget import orchid_budget

from work_management_ai.agents.work_intelligence import tool_loop
from work_management_ai.agents.work_intelligence.contracts import WorkLoopFinal
from work_management_ai.agents.work_intelligence.harness import WorkIntelligenceHarness
from work_management_ai.agents.work_intelligence.investigation_skill import SKILL_WORK_MANIFEST
from work_management_ai.agents.work_intelligence.tests.test_harness import (
    RecordingToolExecutor,
    _actor,  # pyright: ignore[reportPrivateUsage]
    _evidence,  # pyright: ignore[reportPrivateUsage]
    _handoff,  # pyright: ignore[reportPrivateUsage]
    _tool_result,  # pyright: ignore[reportPrivateUsage]
)
from work_management_ai.agents.work_intelligence.tests.test_skill_access import OfflineAccess
from work_management_ai.agents.work_intelligence.tests.test_skill_replay import (
    _Actors,  # pyright: ignore[reportPrivateUsage]
)
from work_management_ai.model_gateway.contracts import ModelUsage
from work_management_ai.model_gateway.mock import MockModelGateway
from work_management_ai.model_gateway.tool_contracts import ToolModelRequest
from work_management_ai.runtime.contracts import AgentBudget, AgentHandoffV2, DelegationBrief
from work_management_ai.runtime.manifests import GoalDirectedAgentManifest, load_yaml_resource

BASE = Path(__file__).parent
QUESTION = (
    "Hãy lần ngược cả hai nhánh phụ thuộc của Milestone trong dự án Orchid. "
    "Những gói công việc chưa hoàn thành nào có thể khiến mốc này bị trễ? "
    "Dẫn từng liên kết phụ thuộc."
)


async def replay(list_all: bool, remaining: int, budget: AgentBudget) -> tuple[int, bool]:
    # Measure the request before the optional Skill is appended. Its previous
    # cost is already included in the input_left observation from the trial.
    legacy = _handoff(_actor(), question=QUESTION, locale="vi")
    goal = AgentHandoffV2.model_validate(
        {
            **legacy.model_dump(
                exclude={"schema_version", "typed_input", "objective", "capability"}
            ),
            "target_agent_version": "1.4.0",
            "source_turn_ref": uuid4(),
            "timezone": "UTC",
            "locale": "vi",
            "brief": DelegationBrief(
                objective=QUESTION, expected_result="Nguyên nhân và các liên kết có dẫn chứng"
            ),
            "budget": budget,
        }
    )
    project = _evidence("PROJECT", resource_id=UUID(int=1), fields={"name": "Orchid"})
    project_id = str(project.resource_id)
    tasks = [
        _evidence(
            "TASK",
            resource_id=UUID(int=i + 2),
            fields={
                "project_id": project_id,
                "title": f"Package {i}" if i else "Milestone",
                "status": "TO_DO",
            },
        )
        for i in range(8)
    ]
    name = "read_project_tasks" if list_all else "search_tasks"
    filters = {"limit": 20} if list_all else {"title": "Milestone"}
    executor = RecordingToolExecutor(
        {
            "work.read_resource": _tool_result(project),
            "work." + name: _tool_result(*(tasks if list_all else tasks[:1])),
        }
    )
    calls = [
        ("read_resource", {"resource_type": "PROJECT", "reference": "Orchid"}),
        (name, {"project_id": project_id, "assigned_to_me": False, "page": 1, **filters}),
    ]
    # Equal total usage is sufficient here. The first read must leave space for the second.
    used = goal.budget.max_input_tokens - remaining
    steps = ["work_intelligence.vi.step:1", "work_intelligence.vi.step:2"]
    gateway = MockModelGateway(
        fixtures={
            key: {
                "tool_call": {
                    "call_id": f"call_{i:024d}",
                    "name": "work__" + tool,
                    "arguments": args,
                }
            }
            for i, (key, (tool, args)) in enumerate(zip(steps, calls, strict=True))
        },
        usage_fixtures={steps[0]: ModelUsage(3721, 75), steps[1]: ModelUsage(used - 3721, 100)},
    )
    harness = WorkIntelligenceHarness(
        model_gateway=gateway,
        native_gateway=gateway,
        tool_executor=executor,
        actor_resolver=_Actors(),
        goal_access=OfflineAccess(goal.actor),
    )
    original = tool_loop._input_bound  # pyright: ignore[reportPrivateUsage]
    bounds: list[int] = []

    def measure(request: ToolModelRequest[WorkLoopFinal]) -> int:
        size = original(request)
        if request.tools and request.invocation_key == "work_intelligence.vi.step:3":
            bounds.append(size)
        return size

    # No model fixture for step three. Inspect which tools the harness offered.
    with patch.object(tool_loop, "_input_bound", measure):
        await harness.run(goal)
    third = gateway.step_requests[2]
    offered = any(t.reference == "work.read_dependency_graph@1" for t in third.tools)
    assert offered == (bounds[0] <= remaining)
    return bounds[0], offered


async def main() -> None:
    manifest = load_yaml_resource(
        "work_management_ai.agents.work_intelligence",
        SKILL_WORK_MANIFEST,
        GoalDirectedAgentManifest,
    )
    current = orchid_budget(manifest)
    assert current.max_tool_calls == 8
    assert current.max_input_tokens + current.max_output_tokens == 512_000
    historical = current.model_copy(update={"max_tool_calls": 3, "max_input_tokens": 24_000})
    trials = [json.loads(line) for line in (BASE / "trials.jsonl").read_text().splitlines()]
    for arm in ("A", "B"):
        row = next(
            r
            for r in trials
            if r["stage"] == "screen"
            and r["arm"] == arm
            and r["tools"][:2] == ["work.read_resource", "work.search_tasks"]
            and len(r["trace"][0]["proposed"]) == 1
        )
        remaining = row["trace"][2]["input_left"]
        for list_all in (False, True):
            bound, offered = await replay(list_all, remaining, historical)
            print(arm, "list" if list_all else "search", remaining, bound, offered)
            assert offered == (arm == "A" and not list_all)
            used = historical.max_input_tokens - remaining
            _, available = await replay(list_all, current.max_input_tokens - used, current)
            assert available, "The current Work budget must allow the third read"


if __name__ == "__main__":
    asyncio.run(main())
