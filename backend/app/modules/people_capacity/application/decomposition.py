"""Authorize the source through the caller's scoped read, then verify one split."""

import hashlib
import json
from dataclasses import asdict, dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.people_capacity.domain.reassignment import TransferSnapshot
from app.modules.people_capacity.domain.workload_simulation import (
    DependencyGraph,
    SimulationTask,
    allocations,
)
from app.modules.progress.adapters.daily_update_models import (
    TaskActualProjectionModel,
    TaskProgressObservationModel,
)
from app.modules.work.adapters.database_models import TaskModel
from app.modules.work.planning.adapters.database_models import AcceptanceCriterionModel
from work_management_ai.agents.planning.decomposition import (
    Breakdown,
    PreparedSplit,
    SplitComparison,
    SplitFacts,
    SplitLoad,
    SplitOption,
    SplitPlan,
    SplitRequest,
)


@dataclass(frozen=True)
class Source:
    task: SimulationTask
    facts: SplitFacts
    fingerprint: str

    def prepare(self) -> PreparedSplit:
        return PreparedSplit(facts=self.facts, fingerprint=self.fingerprint)


def validate_parts(facts: SplitFacts, request: SplitRequest, breakdown: Breakdown) -> str | None:
    parts = breakdown.parts
    if request.count and len(parts) != request.count:
        return "PART_COUNT_MISMATCH"
    if sum(p.hours for p in parts) != facts.remaining:
        return "EFFORT_MISMATCH"
    if any(p.title.casefold() == facts.task.casefold() for p in parts):
        return "DUPLICATE_TASK_TITLE"
    if any({s.lower() for s in p.skills} != set(facts.skills) for p in parts):
        return "SKILL_REQUIREMENTS_CHANGED"
    return None


async def source_for_split(
    db: AsyncSession, org: UUID, data: TransferSnapshot, title: str | None, request: SplitRequest
) -> Source | str:
    w = data.workload
    rows = {r.member: r for r in allocations(w, ())}
    if any(r.unknown_efforts or r.effective_hours is None for r in rows.values()):
        return "INCOMPLETE_TEAM_LOAD"
    if len({m.name for m in data.team}) != len(data.team):
        return "AMBIGUOUS_TEAM"
    candidates = (
        [t for t in w.tasks if t.title == title]
        if title
        else [t for t in w.tasks if rows[t.member].overload_hours and t.effort and t.effort >= 2]
    )
    if not title and request.mode != "EXPLICIT":
        requirements = {r.id: {s.lower() for s in r.skills} for r in data.requirements}
        candidates = [
            t
            for t in candidates
            if requirements[t.id]
            and any(
                m.id != t.member
                and requirements[t.id] <= set(m.skills)
                and (rows[m.id].effective_hours or 0) > rows[m.id].allocated_hours
                for m in data.team
            )
        ]
    if len(candidates) != 1:
        return "SPECIFY_ONE_OPEN_TASK"
    task = candidates[0]
    slot = next(r for r in w.weeks if r.member == task.member and r.week == task.week)
    if (
        not task.due
        or not slot.start
        or not slot.end
        or not max(slot.start, data.today) <= task.due <= slot.end
    ):
        return "DEADLINE_UNVERIFIED_OR_PAST"
    # A split cannot redistribute a parent with an unfinished prerequisite.
    if any(link.task == task.id and link.is_predecessor for link in w.links) or (
        DependencyGraph(w.links).check(task, slot, today=data.today).dependency_risk
    ):
        return "DEPENDENCY_CONFLICT_OR_UNKNOWN"
    row = await db.scalar(
        select(TaskModel).where(
            TaskModel.organization_id == org,
            TaskModel.project_id == w.project_id,
            TaskModel.id == task.id,
        )
    )
    if not row or row.parent_task_id or row.split_total_hours:
        return "ALREADY_DECOMPOSED"
    criterion = AcceptanceCriterionModel
    criteria = tuple(
        await db.scalars(
            select(criterion.text)
            .where(criterion.organization_id == org, criterion.task_id == task.id)
            .order_by(criterion.position, criterion.id)
        )
    )
    if not (row.description or "").strip() and not criteria:
        return "NEED_DESCRIPTION_OR_CRITERIA"
    req = next(r for r in data.requirements if r.id == task.id)
    skills = tuple(sorted({" ".join(s.lower().split()) for s in req.skills}))
    if not skills or not all(skills):
        return "MISSING_SKILL_REQUIREMENTS"
    total = task.effort
    if not total:
        return "MISSING_EFFORT"
    remaining = total
    observation = None
    progress: dict[str, str] = {}
    if req.in_progress:
        obs, actual = TaskProgressObservationModel, TaskActualProjectionModel
        observation = await db.scalar(
            select(obs)
            .join(actual, actual.observation_id == obs.id)
            .where(
                actual.organization_id == org,
                obs.organization_id == org,
                actual.task_id == task.id,
                obs.task_id == task.id,
                obs.owner_membership_id == task.member,
                obs.confirmed_at >= row.updated_at,
                obs.reported_percent < 100,
            )
        )
        if (
            not observation
            or observation.remaining_hours is None
            or observation.remaining_hours != int(observation.remaining_hours)
            or not 0 < observation.remaining_hours <= total
        ):
            return "NEED_CONFIRMED_REMAINING_HOURS"
        item = observation.payload.get("item", {})
        if not item.get("done_text") or item.get("expected_task_version") != task.version:
            return "NEED_CONFIRMED_PROGRESS"
        progress = {"done_text": item["done_text"], "next_steps": item.get("next_steps", "")}
        remaining = int(observation.remaining_hours)
    if remaining < (request.count or 2):
        return "INSUFFICIENT_REMAINING_HOURS"
    free = tuple(
        sorted(
            (
                max(
                    0,
                    (rows[m.id].effective_hours or 0)
                    - rows[m.id].allocated_hours
                    + (total if m.id == task.member else 0),
                )
                for m in data.team
                if set(skills) <= set(m.skills)
            ),
            reverse=True,
        )
    )
    # At most one owner per part. Even ideal packing cannot exceed this bound.
    # Joint simulation releases all selected parents before checking capacity.
    if request.max_tasks == 1 and sum(free[: request.count or 6]) < remaining:
        return "INSUFFICIENT_CAPACITY"
    facts = SplitFacts(
        task=task.title,
        description=row.description or "",
        criteria=criteria,
        due=task.due,
        total=total,
        remaining=remaining,
        started=req.in_progress,
        **progress,
        skills=skills,
        free_hours=free,
    )
    payload = [
        asdict(data),
        facts.model_dump(mode="json"),
        observation.id if observation else None,
        row.milestone_id,
    ]
    digest = hashlib.sha256(json.dumps(payload, default=str, sort_keys=True).encode()).hexdigest()
    return Source(task, facts, digest)


def simulate_split(
    data: TransferSnapshot, source: Source, request: SplitRequest, draft: Breakdown, review: bool
) -> SplitComparison:
    task, facts = source.task, source.facts
    rows = {r.member: r for r in allocations(data.workload, ())}
    week = rows[task.member].number

    def blocked(code: str) -> SplitComparison:
        return SplitComparison(week=week, blocker=code)

    reason = validate_parts(facts, request, draft)
    if reason:
        return blocked(reason)
    titles = {t.title.casefold() for t in data.workload.tasks}
    if any(p.title.casefold() in titles for p in draft.parts):
        return blocked("DUPLICATE_TASK_TITLE")
    members = {
        m.id: m
        for m in data.team
        if set(facts.skills) <= set(m.skills)
        and (request.redistribute or request.mode != "EXPLICIT" or m.id == task.member)
    }
    if not members:
        return blocked("NO_VERIFIED_ASSIGNEE")
    capacity = {mid: r.effective_hours or 0 for mid, r in rows.items()}
    base = {mid: r.allocated_hours for mid, r in rows.items()}
    # The parent leaves the open workload. Only remaining executable hours return.
    base[task.member] -= facts.total
    if base[task.member] > capacity[task.member]:
        return blocked("SOURCE_STILL_OVER_CAPACITY")
    # Every part inherits all requirements. For a fixed owner the incremental
    # squared load is monotone, so keep a bounded set of best partial allocations.
    states: list[tuple[float, tuple[UUID, ...], dict[UUID, int]]] = [(0.0, (), {})]
    limited = False
    for part in draft.parts:
        pool: list[tuple[float, tuple[UUID, ...], dict[UUID, int]]] = []
        for cost, owners, loads in states:
            for mid in members:
                before = loads.get(mid, base[mid])
                after = before + part.hours
                if after <= capacity[mid]:
                    pool.append(
                        (
                            cost + (after**2 - before**2) / capacity[mid],
                            (*owners, mid),
                            {**loads, mid: after},
                        )
                    )
        if not pool:
            return blocked("SEARCH_LIMITED" if limited else "INSUFFICIENT_CAPACITY")
        limited |= len(pool) > 32
        states = sorted(pool, key=lambda s: (s[0], len(set(s[1])), s[1]))[:32]
    _, ids, loads = states[0]
    loads.setdefault(task.member, base[task.member])
    names = {m.id: m.name for m in data.team}
    option = SplitOption(
        task=task.title,
        source=names[task.member],
        week=week,
        due=facts.due,
        total=facts.total,
        remaining=facts.remaining,
        parts=draft.parts,
        owners=tuple(names[i] for i in ids),
        loads=tuple(
            SplitLoad(
                member=names[i],
                before=rows[i].allocated_hours,
                after=loads[i],
                capacity=capacity[i],
            )
            for i in sorted(loads)
        ),
        external_links=sum(link.task == task.id for link in data.workload.links),
    )
    w = data.workload
    plan = (
        SplitPlan(
            project_id=w.project_id,
            project_name=w.project_name,
            project_version=w.version,
            task_id=task.id,
            task_version=task.version,
            source_id=task.member,
            owner_ids=ids,
            fingerprint=source.fingerprint,
            request=request,
            option=option,
        )
        if review
        else None
    )
    return SplitComparison(week=week, option=option, review=plan)
