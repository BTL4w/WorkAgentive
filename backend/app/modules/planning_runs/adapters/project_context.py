"""Authorized project, skills, and workload evidence for Adaptive Planning."""

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID
from zoneinfo import ZoneInfo

from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.people_capacity.application.service import PeopleCapacityService
from app.modules.people_capacity.domain.skills import PeopleSkillError
from app.modules.people_capacity.domain.workload import WeeklyWorkload
from app.modules.work.application.project_service import ProjectService
from app.modules.work.domain.projects import ProjectError
from app.modules.work.planning.application.manual_service import (
    ManualPlanningService,
    PlanningError,
)
from app.modules.work.planning.assignment.application.recommendation_service import (
    RecommendationError,
    TeamRecommendationService,
)
from app.modules.work.planning.domain.project_weeks import ProjectWeek
from work_management_ai.agents.planning.contracts import (
    PlanningProjectBinding,
    PlanningProjectFacts,
    PlanningProjectRequest,
    PlanningTeamFacts,
)
from work_management_ai.runtime.contracts import ContextReference

_TEAM_READ_LIMIT = 12
_SKILL_LIMIT = 24


@dataclass(frozen=True, slots=True)
class PlanningProjectContextReader:
    projects: ProjectService
    planning: ManualPlanningService
    teams: TeamRecommendationService
    people: PeopleCapacityService

    async def bind(
        self,
        actor: AuthenticatedActor,
        request: PlanningProjectRequest,
        *,
        references: tuple[ContextReference, ...],
        related_project: UUID | None,
        timezone: str,
    ) -> PlanningProjectBinding | None:
        permitted = {
            ref.reference_id: ref.resource_id
            for ref in references
            if ref.resource_type.upper() == "PROJECT"
            and ref.organization_id == actor.organization_id
        }
        if request.project_reference_id is not None:
            identity = permitted.get(request.project_reference_id)
        elif request.project_name is not None:
            matches = await self.projects.list_projects(
                actor=actor, query=request.project_name.strip(), page=1, page_size=2
            )
            identity = matches.items[0].id if matches.total == len(matches.items) == 1 else None
        else:
            candidates = set(permitted.values())
            identity = related_project or (next(iter(candidates)) if len(candidates) == 1 else None)
        if identity is None:
            return None
        try:
            await self.projects.get_project(actor=actor, project_id=identity)
        except ProjectError:
            return None
        return PlanningProjectBinding(
            project_id=identity,
            include_team=request.include_team,
            week_of=request.week_of or datetime.now(ZoneInfo(timezone)).date(),
        )

    async def read(
        self, actor: AuthenticatedActor, binding: PlanningProjectBinding
    ) -> PlanningProjectFacts | None:
        try:
            project = await self.projects.get_project(actor=actor, project_id=binding.project_id)
        except ProjectError:
            return None
        team = None
        limitations: tuple[str, ...] = ()
        if binding.include_team:
            try:
                team, limitations = await self._team_facts(actor, binding)
            except (PeopleSkillError, PlanningError, RecommendationError):
                limitations = ("TEAM_CONTEXT_UNAVAILABLE",)
        return PlanningProjectFacts(
            project_id=project.id,
            name=project.name,
            description=project.description[:1200] if project.description else None,
            version=project.version,
            observed_at=datetime.now(UTC),
            team=team,
            limitations=limitations,
        )

    async def _team_facts(
        self, actor: AuthenticatedActor, binding: PlanningProjectBinding
    ) -> tuple[PlanningTeamFacts, tuple[str, ...]]:
        team = await self.teams.team(actor, binding.project_id)
        members = tuple(dict.fromkeys(member.membership_id for member in team if member.active))
        if not members:
            return PlanningTeamFacts(active_members=0, sampled_members=0, observed_skills=()), (
                "NO_APPROVED_PROJECT_TEAM",
            )
        weeks = await self.planning.list_project_weeks(
            actor=actor, project_id=binding.project_id, page=1, page_size=100
        )
        week = next(
            (
                item
                for item in weeks.items
                if isinstance(item, ProjectWeek)
                and item.start_date <= binding.week_of <= item.end_date
            ),
            None,
        )
        skills_seen: set[UUID] = set()
        workload: list[WeeklyWorkload] = []
        covered = 0
        for member in members[:_TEAM_READ_LIMIT]:
            try:
                skills = await self.people.list_person_skills(actor=actor, membership_id=member)
                skills_seen.update(skill.skill_id for skill in skills if skill.active)
                covered += 1
                if week is not None:
                    rows = await self.people.list_weekly_workload(
                        actor=actor, membership_id=member, week_start=week.start_date
                    )
                    workload.extend(row for row in rows if row.project_week_id == week.id)
            except PeopleSkillError:
                continue
        names = (
            sorted(
                skill.name
                for skill in await self.people.list_skills(actor=actor)
                if skill.active and skill.id in skills_seen
            )
            if skills_seen
            else []
        )
        limitations: list[str] = []
        if covered < len(members) or len(names) > _SKILL_LIMIT:
            limitations.append("PARTIAL_TEAM_SKILLS")
        if week is None:
            limitations.append("PROJECT_WEEK_UNAVAILABLE")
        elif len(workload) < len(members):
            limitations.append("PARTIAL_TEAM_WORKLOAD")
        return PlanningTeamFacts(
            active_members=len(members),
            sampled_members=covered,
            observed_skills=tuple(names[:_SKILL_LIMIT]),
            week_start=week.start_date if week else None,
            capacity_members=len(workload),
            effective_hours=sum(row.effective_capacity_hours for row in workload)
            if workload
            else None,
            allocated_hours=sum(row.allocated_effort_hours for row in workload)
            if workload
            else None,
            residual_hours=sum(row.residual_capacity_hours for row in workload)
            if workload
            else None,
        ), tuple(limitations)
