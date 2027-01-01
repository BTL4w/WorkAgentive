"""Load permitted tasks and aggregate other work in one read-only transaction."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from sqlalchemy import literal, select, text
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
        links = await _dependency_links(db, org, project, {t.id for t in selected})
        if links is None:
            return None
        return WorkloadSnapshot(
            project,
            version,
            tuple(sorted(selected, key=lambda t: t.id)),
            tuple(loads),
            links,
            await db.scalar(
                select(ProjectModel.name).where(
                    ProjectModel.id == project, ProjectModel.organization_id == org
                )
            )
            or "",
        )


async def _dependency_links(
    db: AsyncSession, org: UUID, project: UUID, roots: set[UUID]
) -> tuple[RelatedTask, ...] | None:
    """Expand each direction independently. Never treat a truncated chain as complete."""
    edge = TaskDependencyModel
    task = TaskModel
    week = ProjectWeekModel
    frontier: set[tuple[UUID, bool]] = {
        (i, direction) for i in roots for direction in (False, True)
    }
    seen: set[tuple[UUID, bool]] = set()
    links: list[RelatedTask] = []
    # A batched query per layer, including a final check for leaves.
    max_links = 4096
    for _ in range(32):
        if not frontier:
            break
        seen.update(frontier)
        forward = [i for i, backward in frontier if not backward]
        reverse = [i for i, backward in frontier if backward]
        a, b = edge.predecessor_task_id, edge.successor_task_id
        adjacent = (
            select(a.label("src"), b.label("dst"), literal(False).label("backward"))
            .where(edge.organization_id == org, a.in_(forward))
            .union_all(
                select(b, a, literal(True)).where(edge.organization_id == org, b.in_(reverse))
            )
            .subquery()
        )
        # An endpoint outside this project stays unresolved and cannot expand.
        rows = await db.execute(
            select(
                adjacent.c.src,
                adjacent.c.dst,
                adjacent.c.backward,
                task.id,
                week.start_date,
                week.end_date,
                task.due_date,
            )
            .select_from(adjacent)
            .outerjoin(
                task,
                (task.id == adjacent.c.dst)
                & (task.organization_id == org)
                & (task.project_id == project),
            )
            .outerjoin(
                week,
                (week.id == task.project_week_id)
                & (week.organization_id == org)
                & (week.project_id == project),
            )
            .where(task.status.is_distinct_from(TaskStatus.DONE))
            .limit(max_links + 1 - len(links))
        )
        frontier = set()
        for src, dst, backward, local, start, end, due in rows:
            if len(links) >= max_links:
                return None
            links.append(RelatedTask(src, dst, backward, start, end, due))
            if local and (dst, backward) not in seen:
                frontier.add((dst, backward))
    if frontier:
        return None
    # Preserve the existing order of direct edges for approval fingerprints.
    return tuple(
        sorted(
            links,
            key=lambda e: (e.other, e.task, True) if e.is_predecessor else (e.task, e.other, False),
        )
    )
