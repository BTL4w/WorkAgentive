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


@pytest.mark.parametrize(
    ("question", "intent"),
    [
        ("Giải thích rủi ro công việc", "OTHER"),
        ("Điều chỉnh kế hoạch tuần do rủi ro công việc", "REVISE"),
    ],
)
def test_risk_plan_declares_intent_but_starts_with_read_only_explanation(
    question: str, intent: str
) -> None:
    task_id = "e8601c0b-02d9-46f7-b607-77b24aa01799"
    plan = _Phase2MockModelGateway._orchestrator_plan(
        {
            "message": f"{question} {task_id}",
            "specialist_catalog": [
                {"agent_id": "risk", "capabilities": ["risk.explain"]},
                {"agent_id": "planning", "capabilities": ["planning.revise"]},
            ],
        },
        "vi",
    )
    assert plan["planning_intent"] == intent
    steps = cast(list[dict[str, object]], plan["steps"])
    assert [(s["capability"], s["mode"]) for s in steps] == [("risk.explain", "READ_ONLY")]


def test_report_replay_preserves_period_and_respects_catalog(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.modules.planning_runs.adapters.mock_requests import REPORT_REPLAYS
    from work_management_ai.agents.orchestrator.contracts import ReportIntent

    message = "synthetic-turn-7"
    intent = ReportIntent(
        operation="PREPARE_REPORT",
        project_reference="Conference",
        kind="WEEKLY",
        relative_period="PREVIOUS",
        locale="en",
    )
    monkeypatch.setitem(REPORT_REPLAYS, message, intent)
    restricted = _Phase2MockModelGateway._orchestrator_plan({"message": message}, "en")
    assert restricted["steps"] == []
    assert restricted["unavailable_capabilities"] == ["reporting.prepare_report"]
    plan = _Phase2MockModelGateway._orchestrator_plan(
        {
            "message": message,
            "specialist_catalog": [
                {"agent_id": "reporting", "capabilities": ["reporting.prepare_report"]},
            ],
        },
        "en",
    )
    steps = cast(list[dict[str, object]], plan["steps"])
    assert len(steps) == 1
    assert steps[0]["mode"] == "PROPOSAL"
    assert ReportIntent.model_validate(steps[0]["typed_input"]) == intent
