from __future__ import annotations

from datetime import UTC, date, datetime
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.organization.domain.roles import MembershipRole
from app.modules.people_capacity.application.service import PeopleCapacityService
from app.modules.people_capacity.domain.workload import WeeklyWorkload
from app.modules.planning_runs.adapters.project_context import PlanningProjectContextReader
from app.modules.work.application.project_service import ProjectService
from app.modules.work.planning.application.manual_service import ManualPlanningService
from app.modules.work.planning.assignment.application.recommendation_service import (
    TeamRecommendationService,
)
from app.modules.work.planning.assignment.domain.team import ProjectTeamMembership
from app.modules.work.planning.domain.project_weeks import ProjectWeek, ProjectWeekStatus
from work_management_ai.agents.planning.contracts import PlanningProjectRequest
from work_management_ai.runtime.contracts import ContextReference


def _actor() -> AuthenticatedActor:
    return AuthenticatedActor(
        uuid4(),
        "manager@example.test",
        "Manager",
        uuid4(),
        uuid4(),
        "Tenant",
        MembershipRole.MANAGER,
    )


@pytest.mark.asyncio
async def test_planning_project_context_uses_only_bound_project_and_approved_team() -> None:
    actor = _actor()
    project_id, reference_id, member_id, skill_id, week_id = (uuid4() for _ in range(5))
    project = SimpleNamespace(
        id=project_id, name="Course launch", description="Verified context", version=4
    )
    project_service = SimpleNamespace(
        get_project=AsyncMock(return_value=project),
        list_projects=AsyncMock(),
    )
    week = ProjectWeek(
        id=week_id,
        organization_id=actor.organization_id,
        project_id=project_id,
        week_number=1,
        start_date=date(2026, 12, 7),
        end_date=date(2026, 12, 13),
        objective="Course launch",
        status=ProjectWeekStatus.PLANNED,
        version=1,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    member = ProjectTeamMembership(
        id=uuid4(),
        project_id=project_id,
        membership_id=member_id,
        decision_id=uuid4(),
        active=True,
        created_at=datetime.now(UTC),
    )
    reader = PlanningProjectContextReader(
        projects=cast(ProjectService, project_service),
        planning=cast(
            ManualPlanningService,
            SimpleNamespace(
                list_project_weeks=AsyncMock(return_value=SimpleNamespace(items=(week,)))
            ),
        ),
        teams=cast(
            TeamRecommendationService,
            SimpleNamespace(team=AsyncMock(return_value=(member,))),
        ),
        people=cast(
            PeopleCapacityService,
            SimpleNamespace(
                list_person_skills=AsyncMock(
                    return_value=(SimpleNamespace(skill_id=skill_id, active=True),)
                ),
                list_weekly_workload=AsyncMock(
                    return_value=(WeeklyWorkload(member_id, week_id, 30, 12, 18, None),)
                ),
                list_skills=AsyncMock(
                    return_value=(SimpleNamespace(id=skill_id, name="Research", active=True),)
                ),
            ),
        ),
    )
    reference = ContextReference(
        reference_id=reference_id,
        organization_id=actor.organization_id,
        resource_type="PROJECT",
        resource_id=project_id,
        version=4,
        observed_at=datetime.now(UTC),
        freshness_required=False,
    )

    binding = await reader.bind(
        actor,
        PlanningProjectRequest(
            project_reference_id=reference_id, include_team=True, week_of=week.start_date
        ),
        references=(reference,),
        related_project=None,
        timezone="UTC",
    )
    assert binding is not None and binding.project_id == project_id
    facts = await reader.read(actor, binding)

    assert facts is not None
    assert facts.name == "Course launch" and facts.version == 4
    assert facts.team is not None
    assert facts.team.observed_skills == ("Research",)
    assert facts.team.residual_hours == 18
    assert facts.team.active_members == facts.team.sampled_members == 1
    project_service.get_project.assert_awaited_with(actor=actor, project_id=project_id)


@pytest.mark.asyncio
async def test_planning_project_context_refuses_ambiguous_or_unbound_project_name() -> None:
    actor = _actor()
    project_service = SimpleNamespace(
        get_project=AsyncMock(),
        list_projects=AsyncMock(return_value=SimpleNamespace(items=(object(), object()), total=2)),
    )
    reader = PlanningProjectContextReader(
        projects=cast(ProjectService, project_service),
        planning=cast(ManualPlanningService, SimpleNamespace()),
        teams=cast(TeamRecommendationService, SimpleNamespace()),
        people=cast(PeopleCapacityService, SimpleNamespace()),
    )

    binding = await reader.bind(
        actor,
        PlanningProjectRequest(project_name="Course launch"),
        references=(),
        related_project=None,
        timezone="UTC",
    )

    assert binding is None
    project_service.get_project.assert_not_awaited()
