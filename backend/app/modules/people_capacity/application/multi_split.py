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


type Draft = tuple[Source, Breakdown]
type State = tuple[float, tuple[UUID, ...], dict[UUID, int]]


def allocate(
    data: TransferSnapshot, drafts: tuple[Draft, ...], request: SplitRequest
) -> tuple[SplitBundle | None, bool]:
    """Release selected parents together, then pack the most constrained parts first."""
    rows = {r.member: r for r in allocations(data.workload, ())}
    capacity = {i: r.effective_hours or 0 for i, r in rows.items()}
    base = {i: r.allocated_hours for i, r in rows.items()}
    names = {m.id: m.name for m in data.team}
    touched: set[UUID] = set()
    titles = {t.title.casefold() for t in data.workload.tasks}
    jobs: list[tuple[int, int, int, tuple[UUID, ...]]] = []
    for n, (source, draft) in enumerate(drafts):
        facts = source.facts
        if validate_parts(facts, request, draft):
            return None, False
        owner = source.task.member
        base[owner] -= facts.total
        touched.add(owner)
        eligible = tuple(
            m.id for m in data.team if m.id in rows and set(facts.skills) <= set(m.skills)
        )
        for k, p in enumerate(draft.parts):
            if p.title.casefold() in titles:
                return None, False
            titles.add(p.title.casefold())
            jobs.append((n, k, p.hours, eligible))
    if any(base[i] > capacity[i] for i in touched):
        return None, False
    jobs.sort(key=lambda j: (len(j[3]), -j[2], j[0], j[1]))
    states: list[State] = [(0.0, (), {})]
    limited = False
    for _, _, hours, eligible in jobs:
        pool: list[State] = []
        for cost, owners, loads in states:
            for i in eligible:
                before = loads.get(i, base[i])
                after = before + hours
                if after <= capacity[i]:
                    pool.append(
                        (
                            cost + (after**2 - before**2) / capacity[i],
                            (*owners, i),
                            {**loads, i: after},
                        )
                    )
        if not pool:
            return None, limited
        limited |= len(pool) > 32
        states = sorted(pool, key=lambda s: (s[0], len(set(s[1])), s[1]))[:32]
    _, ids, loads = states[0]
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
                after=loads.get(i, base[i]),
                capacity=capacity[i],
            )
            for i in sorted(touched.union(ids))
        ),
        overload_before=before,
        overload_after=before - sum(rows[i].overload_hours or 0 for i in touched),
        search_limited=limited,
    ), limited


def simulate_batch(
    data: TransferSnapshot, selection: Selection, request: SplitRequest, choice: BatchChoice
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
    ranked: list[tuple[tuple[int, int, int, int, int, float], SplitBundle]] = []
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
            score = (
                bundle.overload_after,
                sum(s.facts.started for s, _ in group),
                size,
                sum(t.external_links for t in bundle.tasks),
                sum(r.after == r.capacity and r.before < r.capacity for r in bundle.loads),
                sum((r.after**2 - r.before**2) / max(1, r.capacity) for r in bundle.loads),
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
