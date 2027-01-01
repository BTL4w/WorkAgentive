"""Load permitted tasks and aggregate other work in one read-only transaction."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.identity.adapters.active_scope import active_actor_scope
from app.modules.identity.adapters.database_models import UserModel
from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.organization.adapters.database_models import MembershipModel
from app.modules.organization.domain.roles import MembershipRole
from app.modules.people_capacity.adapters.database_models import CapacityEntryModel, LeaveEntryModel
from app.modules.people_capacity.adapters.repository import weekly_availability
from app.modules.people_capacity.domain.workload_simulation import (
    RelatedTask,
    SimulationTask,
    WeekLoad,
    WeekMove,
    WorkloadSnapshot,
)
from app.modules.work.adapters.database_models import ProjectModel, TaskModel
from app.modules.work.domain.tasks import TaskStatus
from app.modules.work.planning.adapters.database_models import ProjectWeekModel, TaskDependencyModel
from app.modules.work.planning.domain.project_weeks import ProjectWeekStatus
from work_management_ai.runtime.contracts import ContextReference
from work_management_ai.tools.planning.exploration import MAX_TASKS, ExplorationScope
from work_management_ai.tools.planning.simulation import SimulationInput


@dataclass(frozen=True, slots=True)
class SimulationRepository:
    sessions: async_sessionmaker[AsyncSession]

    @asynccontextmanager
    async def authorized_read(
        self, actor: AuthenticatedActor, ref: ContextReference, version: int
    ) -> AsyncGenerator[AsyncSession | None]:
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
                    active_actor_scope(actor, manager=True),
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
                    ProjectModel.version == version,
                )
            ):
                yield None
                return
            yield db

    async def candidates(
        self, actor: AuthenticatedActor, ref: ContextReference, scope: ExplorationScope
    ) -> tuple[WorkloadSnapshot, dict[UUID, str]] | None:
        org, project = actor.organization_id, ref.resource_id
        async with self.authorized_read(actor, ref, scope.baseline_version) as db:
            if db is None:
                return None
            week = ProjectWeekModel
            target = scope.source_week + 1 if scope.target_week == "NEXT" else scope.target_week
            if target > 2147483647:
                return None
            weeks = (
                await db.scalars(
                    select(week)
                    .where(
                        week.organization_id == org,
                        week.project_id == project,
                        week.status != ProjectWeekStatus.COMPLETED,
                        week.week_number.in_((scope.source_week, target)),
                    )
                    .order_by(week.week_number)
                )
            ).all()
            if len(weeks) != 2:
                return None
            src, dest = weeks
            if dest.start_date <= src.start_date or (
                scope.target_week == "NEXT"
                and dest.start_date != src.start_date + timedelta(days=7)
            ):
                return None
            rows = (
                await db.scalars(
                    select(TaskModel)
                    .where(
                        TaskModel.organization_id == org,
                        TaskModel.project_id == project,
                        TaskModel.project_week_id == src.id,
                        TaskModel.status != TaskStatus.DONE,
                        TaskModel.assignee_membership_id.is_not(None),
                    )
                    .order_by(TaskModel.id)
                    .limit(MAX_TASKS + 1)
                )
            ).all()
            if not rows or len(rows) > MAX_TASKS:
                return None
            selected = [
                SimulationTask(
                    t.id,
                    project,
                    t.version,
                    t.assignee_membership_id,
                    src.id,
                    t.estimated_effort_hours,
                    True,
                    t.due_date,
                    t.title,
                )
                for t in rows
                if t.assignee_membership_id is not None
            ]
            slots = {(t.member, w.id) for t in selected for w in weeks}
            snapshot = await self.load_snapshot(
                db, org, project, scope.baseline_version, selected, slots, {w.id: w for w in weeks}
            )
            return (snapshot, {t.id: t.title for t in rows}) if snapshot else None

    async def load(
        self, actor: AuthenticatedActor, ref: ContextReference, request: SimulationInput
    ) -> tuple[WorkloadSnapshot, tuple[WeekMove, ...]] | None:
        org, project = actor.organization_id, ref.resource_id
        async with self.authorized_read(actor, ref, request.baseline_version) as db:
            if db is None:
                return None
            return await self.load_in_scope(db, org, project, request)

    async def load_in_scope(
        self, db: AsyncSession, org: UUID, project: UUID, request: SimulationInput
    ) -> tuple[WorkloadSnapshot, tuple[WeekMove, ...]] | None:
        """Reuse an already authorized transaction for approval-time verification."""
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
                    t.id,
                    project,
                    t.version,
                    mid,
                    src.id,
                    t.estimated_effort_hours,
                    True,
                    t.due_date,
                    t.title,
                )
            )
            moves.append(WeekMove(t.id, dest.id))
            slots.update(((mid, src.id), (mid, dest.id)))
        snapshot = await self.load_snapshot(
            db, org, project, request.baseline_version, selected, slots, by_id
        )
        return (snapshot, tuple(moves)) if snapshot else None

    async def load_snapshot(
        self,
        db: AsyncSession,
        org: UUID,
        project: UUID,
        version: int,
        selected: list[SimulationTask],
        slots: set[tuple[UUID, UUID]],
        by_id: dict[UUID, ProjectWeekModel],
    ) -> WorkloadSnapshot | None:
        week = ProjectWeekModel
        members = {m for m, _ in slots}
        names = {
            mid: name
            for mid, name in await db.execute(
                select(MembershipModel.id, UserModel.display_name)
                .join(UserModel, UserModel.id == MembershipModel.user_id)
                .where(
                    UserModel.is_active.is_(True),
                    MembershipModel.organization_id == org,
                    MembershipModel.id.in_(members),
                    MembershipModel.is_active.is_(True),
                )
            )
        }
        if names.keys() != members:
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
        for member, wid in sorted(slots, key=lambda pair: (pair[0], by_id[pair[1]].week_number)):
            w = by_id[wid]
            default, override, leave = weekly_availability(member, w, capacities, leaves)
            capacity = default if override is None else override
            efforts = tuple(e for m, d, e in others if m == member and d == w.start_date)
            loads.append(
                WeekLoad(
                    member,
                    wid,
                    w.week_number,
                    capacity,
                    leave,
                    efforts,
                    w.start_date,
                    w.end_date,
                    names[member],
                )
            )
        # Only adjacent edges are needed. Keep out-of-project endpoints unresolved.
        ids = {t.id for t in selected}
        edge = TaskDependencyModel
        edges = (
            await db.execute(
                select(edge.predecessor_task_id, edge.successor_task_id)
                .where(
                    edge.organization_id == org,
                    edge.predecessor_task_id.in_(ids) | edge.successor_task_id.in_(ids),
                )
                .order_by(edge.predecessor_task_id, edge.successor_task_id)
            )
        ).all()
        neighbors = {i for a, b in edges for i in (a, b)}
        links: list[RelatedTask] = []
        if neighbors:
            rows = (
                await db.execute(
                    select(
                        TaskModel.id,
                        TaskModel.status,
                        TaskModel.due_date,
                        week.start_date,
                        week.end_date,
                    )
                    .outerjoin(
                        week,
                        (week.id == TaskModel.project_week_id)
                        & (week.organization_id == org)
                        & (week.project_id == project),
                    )
                    .where(
                        TaskModel.organization_id == org,
                        TaskModel.project_id == project,
                        TaskModel.id.in_(neighbors),
                    )
                )
            ).all()
            related = {r[0]: r for r in rows}
            for a, b in edges:
                for task, other, predecessor in ((a, b, False), (b, a, True)):
                    if task not in ids:
                        continue
                    row = related.get(other)
                    if row is not None and row[1] == TaskStatus.DONE:
                        continue
                    links.append(
                        RelatedTask(
                            task,
                            other,
                            predecessor,
                            row[3] if row else None,
                            row[4] if row else None,
                            row[2] if row else None,
                        )
                    )
        return WorkloadSnapshot(
            project,
            version,
            tuple(sorted(selected, key=lambda t: t.id)),
            tuple(loads),
            tuple(links),
            await db.scalar(
                select(ProjectModel.name).where(
                    ProjectModel.id == project, ProjectModel.organization_id == org
                )
            )
            or "",
        )
