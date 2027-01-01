"""Authorize the source through the caller's scoped read, then verify one split."""

import hashlib
import json
from dataclasses import asdict, dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.people_capacity.domain.reassignment import TransferSnapshot
from app.modules.people_capacity.domain.workload_simulation import SimulationTask, allocations
from app.modules.progress.adapters.daily_update_models import (
    TaskActualProjectionModel,
    TaskProgressObservationModel,
)
from app.modules.work.adapters.database_models import TaskModel
from app.modules.work.planning.adapters.database_models import AcceptanceCriterionModel
from work_management_ai.agents.planning.decomposition import (
    Breakdown,
    PreparedSplit,
    SplitFacts,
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
    for link in w.links:
        if link.task != task.id:
            continue
        if (
            link.is_predecessor
            or not link.start
            or (link.start <= task.due and (not link.due or link.due <= task.due))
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
                    + (remaining if m.id == task.member else 0),
                )
                for m in data.team
                if set(skills) <= set(m.skills)
            ),
            reverse=True,
        )
    )
    facts = SplitFacts(
        task=task.title,
        description=row.description or "",
        criteria=criteria,
        due=task.due,
        total=total,
        remaining=remaining,
        started=req.in_progress,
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
