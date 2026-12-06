# pyright: reportPrivateUsage=false

from typing import cast

import pytest

from app.core.config import Settings
from app.modules.planning_runs.adapters.ai_runtime import (
    _mock_plan,
    _Phase2MockModelGateway,
    build_model_gateway,
)
from work_management_ai.agents.assignment.contracts import AssignmentCommandChoice
from work_management_ai.model_gateway.contracts import ModelMessage, StructuredModelRequest


def test_mock_provider_keeps_combined_team_step_behind_project_plan() -> None:
    catalog: list[object] = [
        {"agent_id": "planning", "capabilities": ["planning.create"]},
        {"agent_id": "assignment", "capabilities": ["assignment.recommend_team"]},
    ]
    plan = _Phase2MockModelGateway._orchestrator_plan(
        {"message": "Lập kế hoạch dự án và đề xuất đội ngũ", "specialist_catalog": catalog},
        "vi",
    )
    steps = cast(list[dict[str, object]], plan["steps"])

    assert [step["capability"] for step in steps] == [
        "planning.create",
        "assignment.recommend_team",
    ]
    assert steps[1]["depends_on"] == ["create_plan"]


def test_mock_plan_uses_seeded_skills_for_combined_team_requirement_derivation() -> None:
    tasks = cast(list[dict[str, object]], _mock_plan()["tasks"])
    labels = {label for task in tasks for label in cast(list[str], task["required_skill_labels"])}

    assert labels == {"Project Management", "Manual Testing"}


def test_mock_provider_does_not_match_a_fixture_inside_unrelated_text() -> None:
    plan = _Phase2MockModelGateway._orchestrator_plan(
        {
            "message": "Can we review why someone wrote 'create a project plan'?",
            "specialist_catalog": [{"agent_id": "planning", "capabilities": ["planning.create"]}],
        },
        "en",
    )

    steps = cast(list[dict[str, object]], plan["steps"])
    assert [step["capability"] for step in steps] == ["work.read_my_tasks"]


@pytest.mark.asyncio
async def test_mock_assignment_scenario_accepts_two_delimited_fixture_values() -> None:
    message = 'Giao "Prepare the notes" cho "An Nguyễn"'
    gateway = build_model_gateway(Settings(environment="test", ai_provider="mock"))
    response = await gateway.generate_structured(
        StructuredModelRequest(
            invocation_key="assignment_command.vi.resolve",
            messages=(ModelMessage(role="user", content=message),),
            output_schema=AssignmentCommandChoice,
            timeout_seconds=15,
        )
    )
    assert response.parsed.command is not None
    assert response.parsed.command.task_title == "Prepare the notes"
    assert response.parsed.command.assignee_name == "An Nguyễn"
