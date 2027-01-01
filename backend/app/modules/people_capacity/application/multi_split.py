"""Bounded, read-only selection and allocation for one project week."""

import hashlib
from collections import Counter
from dataclasses import dataclass
from itertools import combinations
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.people_capacity.application.decomposition import (
    Source,
    source_for_split,
    validate_parts,
)
from app.modules.people_capacity.domain.load_ranking import LoadProfile, LoadRank, assign_parts
from app.modules.people_capacity.domain.reassignment import TransferSnapshot
from app.modules.people_capacity.domain.workload_simulation import SimulationTask, allocations
from work_management_ai.agents.planning.decomposition import (
    BatchChoice,
    Breakdown,
    SplitAllocation,
    SplitBundle,
    SplitComparison,
    SplitFacts,
    SplitLoad,
    SplitRequest,
)

_MAX_INSPECTED = 8


@dataclass(frozen=True)
class Selection:
    sources: tuple[Source, ...]
    limited: bool

    def planning_facts(self, data: TransferSnapshot) -> tuple[SplitFacts, ...]:
        """Supply shared headroom after removing every shortlisted parent."""
        free = {
            r.member: (r.effective_hours or 0) - r.allocated_hours
            for r in allocations(data.workload, ())
        }
        for s in self.sources:
            free[s.task.member] += s.facts.total
        result: list[SplitFacts] = []
        for s in self.sources:
            slots = tuple(
                sorted(
                    (
                        max(0, free[m.id])
                        for m in data.team
                        if m.id in free and set(s.facts.skills) <= set(m.skills)
                    ),
                    reverse=True,
                )
            )
            result.append(s.facts.model_copy(update={"free_hours": slots}))
        return tuple(result)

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
            and (
                request.mode == "COMBINE"
                or rows[m.id].allocated_hours < (rows[m.id].effective_hours or 0)
            )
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


type Draft = tuple[Source, Breakdown]


def allocate(
    data: TransferSnapshot, drafts: tuple[Draft, ...], request: SplitRequest
) -> tuple[SplitBundle | None, bool]:
    """Release selected parents together, then pack the most constrained parts first."""
    rows = {r.member: r for r in allocations(data.workload, ())}
    capacity = {i: r.effective_hours or 0 for i, r in rows.items()}
    base = {i: r.allocated_hours for i, r in rows.items()}
    names = {m.id: m.name for m in data.team}
    released: dict[UUID, int] = {}
    titles = {t.title.casefold() for t in data.workload.tasks}
    jobs: list[tuple[int, int, int, tuple[UUID, ...]]] = []
    for n, (source, draft) in enumerate(drafts):
        facts = source.facts
        if validate_parts(facts, request, draft):
            return None, False
        owner = source.task.member
        released[owner] = released.get(owner, base[owner]) - facts.total
        eligible = tuple(
            m.id for m in data.team if m.id in rows and set(facts.skills) <= set(m.skills)
        )
        for k, p in enumerate(draft.parts):
            if p.title.casefold() in titles:
                return None, False
            titles.add(p.title.casefold())
            jobs.append((n, k, p.hours, eligible))
    if any(hours > capacity[i] for i, hours in released.items()):
        return None, False
    jobs.sort(key=lambda j: (len(j[3]), -j[2], j[0], j[1]))
    placement, limited = assign_parts(
        LoadProfile(base, capacity), released, ((hours, eligible) for _, _, hours, eligible in jobs)
    )
    if not placement:
        return None, limited
    ids, loads = placement
    assigned = {(job[0], job[1]): names[i] for job, i in zip(jobs, ids, strict=True)}
    before = sum(r.overload_hours or 0 for r in rows.values())
    return SplitBundle(
        tasks=tuple(
            SplitAllocation(
                task=s.facts.task,
                source=names[s.task.member],
                due=s.facts.due,
                total=s.facts.total,
                remaining=s.facts.remaining,
                parts=d.parts,
                owners=tuple(assigned[n, k] for k in range(len(d.parts))),
                external_links=sum(link.task == s.task.id for link in data.workload.links),
            )
            for n, (s, d) in enumerate(drafts)
        ),
        loads=tuple(
            SplitLoad(
                member=names[i],
                before=rows[i].allocated_hours,
                after=loads[i],
                capacity=capacity[i],
            )
            for i in sorted(loads)
        ),
        overload_before=before,
        overload_after=before - sum(rows[i].overload_hours or 0 for i in released),
        search_limited=limited,
    ), limited


def simulate_batch(
    data: TransferSnapshot,
    selection: Selection,
    request: SplitRequest,
    choice: BatchChoice,
    *,
    priority: str = "BALANCE",
) -> SplitComparison:
    week = data.workload.weeks[0].number
    if (
        request.mode != "IF_NEEDED"
        or len(selection.sources) > request.max_tasks
        or tuple(c.task for c in choice.choices) != tuple(s.facts.task for s in selection.sources)
    ):
        return SplitComparison(week=week, blocker="INVALID_SPLIT_SCOPE")
    drafts: list[Draft] = []
    blockers: list[str] = []
    questions: list[str] = []
    existing = {t.title.casefold() for t in data.workload.tasks}
    for source, c in zip(selection.sources, choice.choices, strict=True):
        if not c.breakdown:
            questions.append(f"{c.task} — {c.clarification}")
            blockers.append("NEEDS_CLARIFICATION")
            continue
        reason = validate_parts(source.facts, request, c.breakdown)
        if any(p.title.casefold() in existing for p in c.breakdown.parts):
            reason = "DUPLICATE_TASK_TITLE"
        if reason:
            blockers.append(reason)
            continue
        drafts.append((source, c.breakdown))
    limited = selection.limited
    names = {m.id: m.name for m in data.team}
    rows = allocations(data.workload, ())
    profile = LoadProfile(
        {names[r.member]: r.allocated_hours for r in rows},
        {names[r.member]: r.effective_hours or 0 for r in rows},
    )
    ranked: list[tuple[tuple[LoadRank, int, int, int], SplitBundle]] = []
    for size in range(1, len(drafts) + 1):
        for group in combinations(drafts, size):
            titles = [p.title.casefold() for _, draft in group for p in draft.parts]
            if len(set(titles)) != len(titles):
                blockers.append("DUPLICATE_TASK_TITLE")
                continue
            bundle, pruned = allocate(data, group, request)
            limited |= pruned
            if not bundle:
                continue
            impact = profile.measure({r.member: r.after for r in bundle.loads})
            score = (
                impact.rank(
                    bundle.overload_after, sum(s.facts.started for s, _ in group), priority
                ),
                size,
                sum(len(t.parts) for t in bundle.tasks),
                sum(t.external_links for t in bundle.tasks),
            )
            ranked.append((score, bundle))
    question = "\n".join(questions) or None
    if not ranked:
        reason = "SEARCH_LIMITED" if limited else next(iter(blockers), "INSUFFICIENT_CAPACITY")
        return SplitComparison(week=week, blocker=reason, clarification=question)
    best = min(ranked, key=lambda item: item[0])[1]
    return SplitComparison(
        week=week,
        clarification=question,
        bundle=best.model_copy(
            update={"search_limited": limited, "blockers": tuple(dict.fromkeys(blockers))}
        ),
    )
