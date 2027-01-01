"""Load permitted tasks and aggregate other work in one read-only transaction."""

from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.organization.adapters.database_models import MembershipModel
from app.modules.organization.domain.roles import MembershipRole
from app.modules.people_capacity.adapters.database_models import CapacityEntryModel, LeaveEntryModel
from app.modules.people_capacity.adapters.repository import weekly_availability
from app.modules.people_capacity.domain.workload_simulation import (
    SimulationTask,
    WeekLoad,
    WeekMove,
    WorkloadSnapshot,
)
from app.modules.work.adapters.database_models import ProjectModel, TaskModel
from app.modules.work.domain.tasks import TaskStatus
from app.modules.work.planning.adapters.database_models import ProjectWeekModel
from app.modules.work.planning.domain.project_weeks import ProjectWeekStatus
from work_management_ai.runtime.contracts import ContextReference
from work_management_ai.tools.planning.simulation import SimulationInput


@dataclass(frozen=True, slots=True)
class SimulationRepository:
    sessions: async_sessionmaker[AsyncSession]

    async def load(
        self, actor: AuthenticatedActor, ref: ContextReference, request: SimulationInput
    ) -> tuple[WorkloadSnapshot, tuple[WeekMove, ...]] | None:
        org = actor.organization_id
        project = ref.resource_id
        async with self.sessions.begin() as db:
            await db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
            await db.execute(text("SET LOCAL ROLE app_runtime"))
            await db.execute(
                text(
                    "SELECT set_config('app.organization_id', :org, true), "
                    "set_config('app.membership_id', :member, true)"
                ),
                {"org": str(org), "member": str(actor.membership_id)},
            )
            authorized = await db.scalar(
                select(MembershipModel.id).where(
                    MembershipModel.organization_id == org,
                    MembershipModel.user_id == actor.user_id,
                    MembershipModel.id == actor.membership_id,
                    MembershipModel.is_active.is_(True),
                    MembershipModel.role == actor.role,
                    MembershipModel.role.in_([MembershipRole.MANAGER, MembershipRole.ADMIN]),
                )
            )
            if not authorized or not await db.scalar(
                select(ProjectModel.id).where(
                    ProjectModel.organization_id == org,
                    ProjectModel.id == project,
                    ProjectModel.version == request.baseline_version,
                )
            ):
                return None
            titles = [m.task_title for m in request.moves]
            found = (
                await db.scalars(
                    select(TaskModel)
                    .where(
                        TaskModel.organization_id == org,
                        TaskModel.project_id == project,
                        TaskModel.title.in_(titles),
                    )
                    .limit(len(titles) + 1)
                )
            ).all()
            tasks = {t.title: t for t in found}
            if len(found) != len(titles) or len(tasks) != len(titles):
                return None
            week = ProjectWeekModel
            # Fetch only the requested source weeks and candidate destinations.
            sources = {t.project_week_id for t in found if t.project_week_id is not None}
            numbers = {m.target_week for m in request.moves if m.target_week != "NEXT"}
            next_numbers = select(week.week_number + 1).where(
                week.organization_id == org, week.project_id == project, week.id.in_(sources)
            )
            weeks = (
                await db.scalars(
                    select(week).where(
                        week.organization_id == org,
                        week.project_id == project,
                        week.status != ProjectWeekStatus.COMPLETED,
                        week.id.in_(sources)
                        | week.week_number.in_(numbers)
                        | week.week_number.in_(next_numbers),
                    )
                )
            ).all()
            by_id = {w.id: w for w in weeks}
            by_number = {w.week_number: w for w in weeks}
            selected: list[SimulationTask] = []
            moves: list[WeekMove] = []
            slots: set[tuple[UUID, UUID]] = set()
            for move in request.moves:
                t = tasks[move.task_title]
                mid = t.assignee_membership_id
                if mid is None or t.status == TaskStatus.DONE or t.project_week_id is None:
                    return None
                src = by_id.get(t.project_week_id)
                if src is None:
                    return None
                dest = by_number.get(
                    src.week_number + 1 if move.target_week == "NEXT" else move.target_week
                )
                if (
                    dest is None
                    or src.id == dest.id
                    or (
                        move.target_week == "NEXT"
                        and dest.start_date != src.start_date + timedelta(days=7)
                    )
                ):
                    return None
                selected.append(
                    SimulationTask(
                        t.id, project, t.version, mid, src.id, t.estimated_effort_hours, True
                    )
                )
                moves.append(WeekMove(t.id, dest.id))
                slots.update(((mid, src.id), (mid, dest.id)))
            members = {m for m, _ in slots}
            active = set(
                await db.scalars(
                    select(MembershipModel.id).where(
                        MembershipModel.organization_id == org,
                        MembershipModel.id.in_(members),
                        MembershipModel.is_active.is_(True),
                    )
                )
            )
            if active != members:
                return None
            capacities = (
                await db.scalars(
                    select(CapacityEntryModel).where(
                        CapacityEntryModel.organization_id == org,
                        CapacityEntryModel.membership_id.in_(members),
                    )
                )
            ).all()
            starts = [by_id[w].start_date for _, w in slots]
            leaves = (
                await db.scalars(
                    select(LeaveEntryModel).where(
                        LeaveEntryModel.organization_id == org,
                        LeaveEntryModel.membership_id.in_(members),
                        LeaveEntryModel.end_date >= min(starts),
                        LeaveEntryModel.start_date <= max(by_id[w].end_date for _, w in slots),
                    )
                )
            ).all()
            # Only load effort for unrelated work. Never return its identity or description.
            others = (
                await db.execute(
                    select(
                        TaskModel.assignee_membership_id,
                        week.start_date,
                        TaskModel.estimated_effort_hours,
                    )
                    .join(week, week.id == TaskModel.project_week_id)
                    .where(
                        week.organization_id == org,
                        TaskModel.organization_id == org,
                        week.start_date.in_(starts),
                        TaskModel.assignee_membership_id.in_(members),
                        TaskModel.status != TaskStatus.DONE,
                        TaskModel.id.not_in([t.id for t in selected]),
                    )
                    .order_by(TaskModel.estimated_effort_hours)
                )
            ).all()
            loads: list[WeekLoad] = []
            for member, wid in sorted(
                slots, key=lambda pair: (pair[0], by_id[pair[1]].week_number)
            ):
                w = by_id[wid]
                default, override, leave = weekly_availability(member, w, capacities, leaves)
                capacity = default if override is None else override
                efforts = tuple(e for m, d, e in others if m == member and d == w.start_date)
                loads.append(WeekLoad(member, wid, w.week_number, capacity, leave, efforts))
            return WorkloadSnapshot(
                project,
                request.baseline_version,
                tuple(sorted(selected, key=lambda t: t.id)),
                tuple(loads),
            ), tuple(moves)
