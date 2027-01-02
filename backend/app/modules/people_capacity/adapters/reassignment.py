"""Read active project team and task requirements within the workload transaction."""

from datetime import datetime
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.identity.adapters.database_models import UserModel
from app.modules.organization.adapters.database_models import (
    MembershipModel,
    OrganizationSettingsModel,
)
from app.modules.people_capacity.adapters.database_models import PersonSkillModel, SkillModel
from app.modules.people_capacity.adapters.simulation import SimulationRepository
from app.modules.people_capacity.domain.reassignment import (
    TaskRequirements,
    TeamMember,
    TransferSnapshot,
)
from app.modules.people_capacity.domain.workload_simulation import SimulationTask, WorkloadSnapshot
from app.modules.work.adapters.database_models import TaskModel
from app.modules.work.domain.tasks import TaskStatus
from app.modules.work.planning.adapters.database_models import ProjectWeekModel
from app.modules.work.planning.assignment.adapters.recommendation_models import (
    ProjectTeamMembershipModel,
)
from app.modules.work.planning.domain.project_weeks import ProjectWeekStatus
from work_management_ai.tools.planning.exploration import MAX_TASKS


async def active_roster(db: AsyncSession, org: UUID, project: UUID) -> list[tuple[UUID, str]]:
    tm, member, user = ProjectTeamMembershipModel, MembershipModel, UserModel
    roster = (
        await db.execute(
            select(member.id, user.display_name)
            .select_from(tm)
            .join(member, member.id == tm.membership_id)
            .join(user, user.id == member.user_id)
            .where(
                tm.organization_id == org,
                tm.project_id == project,
                tm.active.is_(True),
                member.organization_id == org,
                member.is_active.is_(True),
                user.is_active.is_(True),
            )
            .order_by(member.id)
            .limit(101)
        )
    ).all()
    if not roster or len(roster) > 100:
        return []
    return [(mid, name) for mid, name in roster]


async def load_current_week(
    repo: SimulationRepository,
    db: AsyncSession,
    org: UUID,
    project: UUID,
    version: int,
    number: int,
) -> tuple[WorkloadSnapshot, int] | None:
    w = ProjectWeekModel
    week = await db.scalar(
        select(w).where(w.organization_id == org, w.project_id == project, w.week_number == number)
    )
    if week is None:
        return None
    roster = await active_roster(db, org, project)
    if not roster:
        return None
    members = {mid for mid, _ in roster}
    t = TaskModel
    count = await db.scalar(
        select(func.count())
        .select_from(t)
        .where(
            t.organization_id == org,
            t.project_id == project,
            t.project_week_id == week.id,
            t.assignee_membership_id.in_(members),
            t.status != TaskStatus.DONE,
        )
    )
    # No tasks selected for a move. load_snapshot includes every open effort for
    # these slots, including concurrent work, without loading task descriptions.
    snapshot = await repo.load_snapshot(
        db, org, project, version, [], {(mid, week.id) for mid in members}, {week.id: week}
    )
    if snapshot is None or count is None:
        return None
    return snapshot, count


async def load_transfer_snapshot(
    repo: SimulationRepository,
    db: AsyncSession,
    org: UUID,
    project: UUID,
    version: int,
    number: int,
    target_week: int | None = None,
) -> TransferSnapshot | None:
    """Caller owns the authorized project read or locked approval transaction."""
    w = ProjectWeekModel
    week = await db.scalar(
        select(w).where(
            w.organization_id == org,
            w.project_id == project,
            w.week_number == number,
            w.status != ProjectWeekStatus.COMPLETED,
        )
    )
    if week is None:
        return None
    roster = await active_roster(db, org, project)
    if not roster:
        return None
    skills: dict[UUID, list[str]] = {mid: [] for mid, _ in roster}
    ps, skill = PersonSkillModel, SkillModel
    for mid, label in await db.execute(
        select(ps.membership_id, skill.normalized_name)
        .join(skill, skill.id == ps.skill_id)
        .where(
            ps.organization_id == org,
            skill.organization_id == org,
            ps.membership_id.in_(skills.keys()),
            ps.active.is_(True),
            skill.active.is_(True),
        )
        .order_by(skill.normalized_name)
    ):
        skills[mid].append(label)
    t = TaskModel
    tasks = (
        await db.scalars(
            select(t)
            .where(
                t.organization_id == org,
                t.project_id == project,
                t.project_week_id == week.id,
                t.status != TaskStatus.DONE,
                t.assignee_membership_id.in_(skills.keys()),
            )
            .order_by(t.id)
            .limit(MAX_TASKS + 1)
        )
    ).all()
    if len(tasks) > MAX_TASKS:
        return None
    selected = [
        SimulationTask(
            row.id,
            project,
            row.version,
            row.assignee_membership_id,
            week.id,
            row.estimated_effort_hours,
            True,
            row.due_date,
            row.title,
        )
        for row in tasks
        if row.assignee_membership_id is not None
    ]
    weeks = {week.id: week}
    if target_week is not None:
        destination = await db.scalar(
            select(w).where(
                w.organization_id == org,
                w.project_id == project,
                w.week_number == target_week,
                w.status != ProjectWeekStatus.COMPLETED,
                w.start_date > week.end_date,
            )
        )
        if destination is None:
            return None
        weeks[destination.id] = destination
    workload = await repo.load_snapshot(
        db, org, project, version, selected, {(mid, wid) for mid in skills for wid in weeks}, weeks
    )
    if workload is None:
        return None
    zone = await db.scalar(
        select(OrganizationSettingsModel.timezone).where(
            OrganizationSettingsModel.organization_id == org
        )
    )
    return TransferSnapshot(
        workload,
        tuple(TeamMember(mid, name, tuple(skills[mid])) for mid, name in roster),
        tuple(
            TaskRequirements(
                row.id, tuple(row.required_skill_labels), row.status == TaskStatus.IN_PROGRESS
            )
            for row in tasks
        ),
        datetime.now(ZoneInfo(zone or "UTC")).date(),
    )
