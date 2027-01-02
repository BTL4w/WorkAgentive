"""Compare complete bundles against one consistent project workload."""

import hashlib
import json
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from uuid import UUID

from app.modules.people_capacity.application.week_move_policy import review_plan
from app.modules.people_capacity.domain.load_ranking import (
    LoadImpact,
    LoadProfile,
    LoadRank,
    ranking_reason,
)
from app.modules.people_capacity.domain.reassignment import TransferSnapshot, transfer_pairs
from app.modules.people_capacity.domain.workload_simulation import WeekMove, allocations
from work_management_ai.agents.assignment.reassignment import (
    BoundChange,
    CurrentLoad,
    DeadlineConflict,
    ReassignmentScope,
    TeamChange,
    TeamComparison,
    TeamLoad,
    TeamOption,
    TeamPlan,
)

# Deterministic work limits keep approval replay independent of machine speed.
_DEFAULT_WIDTH = 16
_MAX_EXPANSIONS = 100_000
type Slot = tuple[UUID, UUID]


@dataclass(frozen=True)
class _Action:
    edit: BoundChange
    public: TeamChange
    source: Slot
    target: Slot


@dataclass(frozen=True)
class _State:
    actions: tuple[_Action, ...]
    loads: dict[Slot, int]
    overload: int
    impact: LoadImpact
    started: int
    links: int


def compare_team(
    data: TransferSnapshot, scope: ReassignmentScope, *, pending_split: bool = False
) -> TeamComparison:
    # A partial plan may improve only after packing the reserved parent's parts.
    if pending_split and scope.request_review:
        raise ValueError("PARTIAL_PLAN_NOT_REVIEWABLE")
    limits = scope.team_balance
    if limits is None:
        raise ValueError("MISSING_TEAM_SCOPE")
    w = data.workload
    names = {m.id: m.name for m in data.team}
    reqs = {r.id: r for r in data.requirements}
    rows = {(r.member, r.week): r for r in allocations(w, ())}
    initial = {key: r.allocated_hours for key, r in rows.items()}
    capacity = {key: r.effective_hours or 0 for key, r in rows.items()}
    total = sum(r.overload_hours or 0 for r in rows.values() if r.number == scope.week)

    def blocked(*codes: str) -> TeamComparison:
        return TeamComparison(week=scope.week, options=(), blockers=codes, search_limited=False)

    if not rows or any(r.unknown_efforts or r.effective_hours is None for r in rows.values()):
        return blocked("INCOMPLETE_TEAM_LOAD")
    if len(set(names.values())) != len(names):
        return blocked("AMBIGUOUS_TEAM")
    if not w.tasks:
        return blocked("NO_OPEN_TEAM_TASKS")

    choices: dict[UUID, list[_Action]] = defaultdict(list)
    reasons: set[str] = set()
    if limits.allow_transfers:
        candidates, blockers = transfer_pairs(data, scope)
        for c in candidates:
            t, o = c.task, c.change
            if limits.keep_started and o.in_progress:
                continue
            choices[t.id].append(
                _Action(
                    BoundChange(
                        task_id=t.id,
                        task_version=t.version,
                        source_id=t.member,
                        target_id=c.recipient,
                        move_week=False,
                    ),
                    o,
                    (t.member, t.week),
                    (c.recipient, t.week),
                )
            )
        if not choices:
            reasons.update(blockers if not candidates else ("KEEP_STARTED",))
    transfers = sum(len(group) for group in choices.values())
    conflict = None
    if limits.target_week:
        dest = next((s for s in w.weeks if s.number == limits.target_week), None)
        if not dest or not dest.start or dest.start <= data.today:
            return blocked("DESTINATION_WEEK_UNAVAILABLE")
        # A due date before the first target day rules out every such move.
        # Avoid running a full workload simulation and fingerprint per task.
        early = [t for t in w.tasks if t.due is not None and t.due < dest.start]
        if len(early) == len(w.tasks):
            slots = sorted({(t.member, t.week) for t in early}, key=lambda k: names[k[0]])
            conflict = DeadlineConflict(
                target_week=dest.number,
                target_start=dest.start,
                tasks_due_before_start=len(early),
                earliest_due=min(t.due for t in early if t.due is not None),
                latest_due=max(t.due for t in early if t.due is not None),
                affected_count=len(slots),
                affected=tuple(
                    CurrentLoad(member=names[k[0]], hours=initial[k], capacity=capacity[k])
                    for k in slots[:5]
                ),
            )
        titles = Counter(t.title for t in w.tasks)
        for t in w.tasks:
            if t.due is not None and t.due < dest.start:
                continue
            req = reqs[t.id]
            if (limits.keep_started and req.in_progress) or titles[t.title] != 1:
                continue
            plan = review_plan(w, WeekMove(t.id, dest.week))
            if not plan:
                continue
            choices[t.id].append(
                _Action(
                    BoundChange(
                        task_id=t.id,
                        task_version=t.version,
                        source_id=t.week,
                        target_id=dest.week,
                        move_week=True,
                    ),
                    TeamChange(
                        task=t.title,
                        source=names[t.member],
                        target=names[t.member],
                        source_week=scope.week,
                        target_week=dest.number,
                        hours=plan.hours,
                        target_end=plan.end,
                        due=t.due,
                        skills=(),
                        in_progress=req.in_progress,
                        open_links=sum(link.task == t.id for link in w.links),
                    ),
                    (t.member, t.week),
                    (t.member, dest.week),
                )
            )

    moves = sum(len(group) for group in choices.values()) - transfers
    standalone_transfers = sum(
        not a.edit.move_week and initial[a.target] + a.public.hours <= capacity[a.target]
        for group in choices.values()
        for a in group
    )
    if limits.require_both and not moves:
        # No mixed plan exists. This says nothing about transfer-only improvement.
        return TeamComparison(
            week=scope.week,
            options=(),
            deadline_conflict=conflict,
            blockers=tuple(sorted(reasons | {"NO_ELIGIBLE_WEEK_MOVE", "MIXED_PLAN_REQUIRED"})),
            search_limited=False,
            eligible_transfer_pairs=standalone_transfers,
        )
    if limits.target_week and not moves:
        reasons.add("NO_ELIGIBLE_WEEK_MOVE")

    profile = LoadProfile(initial, capacity)

    def rank(s: _State) -> tuple[LoadRank, int, int]:
        return s.impact.rank(s.overload, s.started, scope.priority), len(s.actions), s.links

    empty = _State((), {}, total, profile.measure({}), 0, 0)
    levels: list[list[_State]] = [[empty]] + [[] for _ in range(limits.max_changes)]
    # Depth one visits every candidate once. Later levels expand a bounded
    # number of partial plans for each task, even for a 40 x 100 roster.
    ordered = sorted(choices)
    branches = sum(
        len(choices[key]) * min(i, limits.max_changes - 1) for i, key in enumerate(ordered)
    )
    width = min(
        _DEFAULT_WIDTH,
        max(1, (_MAX_EXPANSIONS - sum(map(len, choices.values()))) // max(1, branches)),
    )
    limited = False
    # Count each task once even if it has many destinations. Interim overload
    # is useful only if unprocessed tasks could still free enough capacity.
    remaining: Counter[Slot] = Counter()
    for group in choices.values():
        remaining[group[0].source] += group[0].public.hours
    for task_id in ordered:
        first_action = choices[task_id][0]
        remaining[first_action.source] -= first_action.public.hours
        # Descending depth ensures each task can appear only once per option.
        for depth in range(limits.max_changes, 0, -1):
            pool = levels[depth]
            for state in levels[depth - 1]:
                for action in choices[task_id]:
                    src, dst = action.source, action.target
                    before = state.loads.get(src, initial[src])
                    current = state.loads.get(dst, initial[dst])
                    h = action.public.hours
                    available_later = remaining[dst] if depth < limits.max_changes else 0
                    if current + h > capacity[dst] + available_later or before < h:
                        continue
                    relief = min(h, max(0, before - capacity[src]))
                    added = max(0, current + h - capacity[dst]) - max(0, current - capacity[dst])
                    loads = {**state.loads, src: before - h, dst: current + h}
                    pool.append(
                        _State(
                            (*state.actions, action),
                            loads,
                            state.overload - relief + added,
                            profile.measure(loads),
                            state.started + int(action.public.in_progress),
                            state.links + action.public.open_links,
                        )
                    )
            if len(pool) > width:
                limited = True
                levels[depth] = sorted(pool, key=rank)[:width]
    best = sorted(
        (
            s
            for level in levels[limits.min_changes :]
            for s in level
            if (
                pending_split
                or s.overload < total
                or (s.overload == total and s.impact < empty.impact)
            )
            and all(s.loads[a.target] <= capacity[a.target] for a in s.actions)
            and (not limits.require_both or len({a.edit.move_week for a in s.actions}) == 2)
        ),
        key=rank,
    )[: limits.max_options]

    def option(s: _State) -> TeamOption:
        return TeamOption(
            changes=tuple(a.public for a in s.actions),
            loads=tuple(
                TeamLoad(
                    member=names[key[0]],
                    week=rows[key].number,
                    before=initial[key],
                    after=s.loads[key],
                    capacity=capacity[key],
                )
                for key in sorted(s.loads, key=lambda k: (rows[k].number, names[k[0]]))
            ),
            overload_before=total,
            overload_after=s.overload,
        )

    options = tuple(option(s) for s in best)
    review = None
    if options and scope.request_review:
        review = TeamPlan(
            project_id=w.project_id,
            project_version=w.version,
            project_name=w.project_name,
            scope=scope,
            option=options[0],
            edits=tuple(a.edit for a in best[0].actions),
            baseline_fingerprint=hashlib.sha256(
                json.dumps(asdict(data), default=str, sort_keys=True).encode()
            ).hexdigest(),
        )
    return TeamComparison(
        deadline_conflict=conflict if not options and not limits.allow_transfers else None,
        priority=scope.priority,
        as_of=data.today,
        week=scope.week,
        options=options,
        review=review,
        search_limited=limited,
        eligible_transfer_pairs=standalone_transfers,
        eligible_week_moves=moves,
        ranking_reason=ranking_reason(rank(best[0]), rank(best[1])) if len(best) > 1 else None,
        blockers=() if options else tuple(sorted(reasons | {"NO_IMPROVING_COMBINATION_IN_SCOPE"})),
    )
