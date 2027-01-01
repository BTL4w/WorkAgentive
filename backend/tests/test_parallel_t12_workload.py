"""Check the candidate Assignment read without invoking a proposal or write."""

from dataclasses import replace
from datetime import UTC, date, datetime
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from app.modules.assistant.adapters.assignment_tools import (
    AssignmentApplicationService,
    AssistantAssignmentToolAdapter,
)
from app.modules.organization.application.member_service import MemberPage, MemberSummary
from app.modules.organization.domain.roles import MembershipRole
from app.modules.people_capacity.domain.workload import WeeklyWorkload
from app.modules.work.planning.application.manual_ports import PlanningPage
from app.modules.work.planning.domain.project_weeks import ProjectWeek, ProjectWeekStatus
from work_management_ai.runtime.contracts import ActorReference, ToolExecutionRequest


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["full", "weeks", "members", "duplicate", "missing", "limit"])
async def test_workload_is_complete_or_rejected(case: str) -> None:
    actor = ActorReference(organization_id=uuid4(), membership_id=uuid4())
    manager = Mock(**actor.model_dump(), role=MembershipRole.MANAGER)
    actors, planning, members, capacity, writes = (AsyncMock() for _ in range(5))
    actors.resolve.return_value = manager
    app = AssignmentApplicationService(
        actor_resolver=actors,
        requirements=writes,
        recommendations=writes,
        assignments=writes,
        people_capacity=capacity,
        planning=planning,
        members=members,
    )
    project = uuid4()
    now = datetime.now(UTC)
    week = ProjectWeek(
        id=uuid4(),
        organization_id=actor.organization_id,
        project_id=project,
        week_number=7,
        start_date=date(2026, 1, 5),
        end_date=date(2026, 1, 11),
        objective="Review",
        status=ProjectWeekStatus.ACTIVE,
        version=1,
        created_at=now,
        updated_at=now,
    )
    planning.list_project_weeks.return_value = PlanningPage(
        (week,), 1, 100, 101 if case == "weeks" else 1
    )
    people = tuple(MemberSummary(uuid4(), "A", MembershipRole.EMPLOYEE, True) for _ in range(101))
    people = (*people[:-1], replace(people[-1], display_name="Lan"))
    first = MemberPage(people[:100], 1, 100, 10001 if case == "limit" else 101)
    last = MemberPage(() if case == "members" else people[100:], 2, 100, 101)
    members.list_members.side_effect = [first, last] * 4
    rows = [WeeklyWorkload(m.membership_id, week.id, 40, 0, 40, None) for m in people]
    rows[-1] = WeeklyWorkload(rows[-1].membership_id, week.id, 40, 48, 0, None)
    if case == "duplicate":
        rows.append(rows[0])
    if case == "missing":
        rows.pop()
    capacity.list_weekly_workload.return_value = [
        *rows,
        WeeklyWorkload(uuid4(), uuid4(), 40, 0, 40, None),
    ]
    result = await AssistantAssignmentToolAdapter(application=app).execute(
        ToolExecutionRequest(
            agent_run_id=uuid4(),
            actor=actor,
            tool_id="assignment.read_workload",
            tool_version="1.0.0",
            call_id="read",
            idempotency_key="test",
            typed_input={"project_id": str(project)},
        )
    )
    if case == "full":
        assert result.status == "SUCCEEDED"
        assert result.typed_output["weeks"] == {
            str(week.id): {"week_number": 7, "active_members_with_spare_hours": 100}
        }
        assert result.typed_output["overloaded_member_names"] == {
            str(people[-1].membership_id): "Lan"
        }
        workloads = result.typed_output["workloads"]
        assert isinstance(workloads, list) and len(workloads) == 101
        capacity.list_weekly_workload.assert_awaited_once_with(
            actor=manager, week_start=week.start_date, membership_id=None
        )
        (ref,) = result.evidence
        assert ref.resource_id == project and ref.fingerprint
        assert await app.verify_workload_reference(manager, ref, AsyncMock())
        planning.list_project_weeks.return_value = PlanningPage(
            (replace(week, week_number=8),), 1, 100, 1
        )
        assert not await app.verify_workload_reference(manager, ref, AsyncMock())
        planning.list_project_weeks.return_value = PlanningPage((week,), 1, 100, 1)
        rows[0] = WeeklyWorkload(rows[0].membership_id, week.id, 40, 2, 38, None)
        capacity.list_weekly_workload.return_value = rows
        assert not await app.verify_workload_reference(manager, ref, AsyncMock())
    else:
        assert result.safe_error_code == "WORKLOAD_INCOMPLETE"
        assert not result.evidence and not result.typed_output
        assert capacity.list_weekly_workload.await_count == int(case in {"duplicate", "missing"})
    assert not writes.mock_calls
