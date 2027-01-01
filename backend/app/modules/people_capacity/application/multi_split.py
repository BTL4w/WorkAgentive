"""Bounded, read-only selection and allocation for one project week."""

import hashlib
from collections import Counter
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.people_capacity.application.decomposition import Source, source_for_split
from app.modules.people_capacity.domain.reassignment import TransferSnapshot
from app.modules.people_capacity.domain.workload_simulation import SimulationTask, allocations
from work_management_ai.agents.planning.decomposition import SplitRequest

_MAX_INSPECTED = 8


@dataclass(frozen=True)
class Selection:
    sources: tuple[Source, ...]
    limited: bool

    @property
    def fingerprint(self) -> str:
        # Each fixed-length digest binds both the workload and the task evidence.
        return hashlib.sha256("".join(s.fingerprint for s in self.sources).encode()).hexdigest()


async def select_sources(
    db: AsyncSession, org: UUID, data: TransferSnapshot, request: SplitRequest
) -> Selection | str:
    w = data.workload
    rows = {r.member: r for r in allocations(w, ())}
    if not rows or any(r.unknown_efforts or r.effective_hours is None for r in rows.values()):
        return "INCOMPLETE_TEAM_LOAD"
    if len({m.name for m in data.team}) != len(data.team):
        return "AMBIGUOUS_TEAM"
    titles = Counter(t.title.casefold() for t in w.tasks)
    requirements = {r.id: r for r in data.requirements}
    candidates: list[SimulationTask] = []
    for t in w.tasks:
        req = requirements.get(t.id)
        if (
            not req
            or not t.is_open
            or t.project_id != w.project_id
            or t.member not in rows
            or not rows[t.member].overload_hours
            or not t.effort
            or t.effort < (request.count or 2)
            or not t.due
            or t.due < data.today
            or titles[t.title.casefold()] != 1
        ):
            continue
        skills = {" ".join(s.lower().split()) for s in req.skills}
        if skills and any(
            m.id != t.member
            and m.id in rows
            and skills <= set(m.skills)
            and rows[m.id].allocated_hours < (rows[m.id].effective_hours or 0)
            for m in data.team
        ):
            candidates.append(t)
    # Prefer relief for the most overloaded owners, then tasks not yet started.
    candidates.sort(
        key=lambda t: (
            -(rows[t.member].overload_hours or 0),
            requirements[t.id].in_progress,
            -(t.effort or 0),
            t.id,
        )
    )
    sources: list[Source] = []
    reason = "NO_ELIGIBLE_SPLIT_TASK"
    inspected = 0
    for task in candidates[:_MAX_INSPECTED]:
        inspected += 1
        source = await source_for_split(db, org, data, task.title, request)
        if isinstance(source, str):
            reason = source
            continue
        sources.append(source)
        if len(sources) == request.max_tasks:
            break
    limited = inspected < len(candidates)
    if not sources:
        return "SEARCH_LIMITED" if limited else reason
    return Selection(tuple(sources), limited)
