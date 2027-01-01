"""Reserve one parent, search whole edits, then pack parts against each candidate."""

import hashlib
import json
from dataclasses import asdict, replace

from app.modules.people_capacity.application.decomposition import Source, validate_parts
from app.modules.people_capacity.application.team_balance import compare_team
from app.modules.people_capacity.domain.load_ranking import LoadProfile, LoadRank, assign_parts
from app.modules.people_capacity.domain.reassignment import TransferSnapshot
from app.modules.people_capacity.domain.workload_simulation import allocations
from work_management_ai.agents.assignment.reassignment import (
    CombinedBlock,
    CombinedPlan,
    ReassignmentScope,
    TeamBalance,
    TeamLoad,
    TeamOption,
)
from work_management_ai.agents.planning.decomposition import (
    PreparedSplit,
    SplitAllocation,
    SplitAttempt,
    SplitChoice,
)


def combine(
    data: TransferSnapshot, source: Source, scope: ReassignmentScope, attempt: SplitAttempt | None
) -> PreparedSplit | CombinedPlan | CombinedBlock:
    request = scope.split
    if not request or request.mode != "COMBINE" or not request.target_week or scope.request_review:
        raise ValueError("EXPECTED_COMBINED_SIMULATION")

    target_week = request.target_week

    def blocked(reason: str, question: str | None = None) -> CombinedBlock:
        return CombinedBlock(
            week=scope.week, target_week=target_week, blocker=reason, clarification=question
        )

    # Bind Planning's draft to both weeks, including other projects' occupied hours.
    fingerprint = hashlib.sha256(
        json.dumps(
            [source.fingerprint, asdict(data), scope.model_dump(mode="json")],
            default=str,
            sort_keys=True,
        ).encode()
    ).hexdigest()
    if attempt and attempt.fingerprint != fingerprint:
        return blocked("STALE_TASK_CONTEXT")
    task, facts = source.task, source.facts
    w = data.workload
    remaining = tuple(t for t in w.tasks if t.id != task.id)
    if len(remaining) < 2:
        return blocked("NEED_THREE_DISTINCT_TASKS")
    # Remove the parent's full estimate once. Its remaining work is restored below.
    whole = compare_team(
        replace(data, workload=replace(w, tasks=remaining)),
        ReassignmentScope(
            week=scope.week,
            priority=scope.priority,
            team_balance=TeamBalance(
                target_week=request.target_week, require_both=True, min_changes=2, max_options=10
            ),
        ),
        pending_split=True,
    )
    if not whole.options:
        if whole.deadline_conflict:
            return blocked("ALL_WHOLE_TASKS_DUE_BEFORE_TARGET_WEEK")
        if "NO_ELIGIBLE_WEEK_MOVE" in whole.blockers:
            return blocked("NO_ELIGIBLE_WEEK_MOVE")
        return blocked(next(iter(whole.blockers), "NO_COMBINED_PLAN"))

    names = {m.id: m.name for m in data.team}
    rows = {(names[r.member], r.number): r for r in allocations(w, ())}
    profile = LoadProfile(
        {k: r.allocated_hours for k, r in rows.items()},
        {k: r.effective_hours or 0 for k, r in rows.items()},
    )
    before = sum(r.overload_hours or 0 for r in rows.values() if r.number == scope.week)
    if not before:
        return blocked("NO_SOURCE_WEEK_OVERLOAD")
    parent = names[task.member], scope.week
    eligible = tuple((m.name, scope.week) for m in data.team if set(facts.skills) <= set(m.skills))
    if not eligible:
        return blocked("NO_VERIFIED_ASSIGNEE")
    candidates: list[tuple[TeamOption, dict[tuple[str, int], int]]] = []
    for option in whole.options:
        loads = {(r.member, r.week): r.after for r in option.loads}
        loads.setdefault(parent, profile.initial[parent] - facts.total)
        if loads[parent] <= profile.capacity[parent]:
            candidates.append((option, loads))
    if not candidates:
        return blocked("SOURCE_STILL_OVER_CAPACITY")
    if not attempt:
        _, first = candidates[0]
        free = tuple(
            sorted(
                (max(0, profile.capacity[k] - first.get(k, profile.initial[k])) for k in eligible),
                reverse=True,
            )
        )
        return PreparedSplit(
            fingerprint=fingerprint, facts=facts.model_copy(update={"free_hours": free})
        )

    if not isinstance(attempt.choice, SplitChoice):
        return blocked("INVALID_SPLIT_SCOPE")
    draft = attempt.choice.breakdown
    if not draft:
        return blocked("NEEDS_CLARIFICATION", attempt.choice.clarification)
    reason = validate_parts(facts, request, draft)
    if reason:
        return blocked(reason)
    titles = {t.title.casefold() for t in w.tasks}
    if any(p.title.casefold() in titles for p in draft.parts):
        return blocked("DUPLICATE_TASK_TITLE")
    best: CombinedPlan | None = None
    best_rank: tuple[LoadRank, int, int] | None = None
    for option, loads in candidates:
        placement, _ = assign_parts(profile, loads, ((p.hours, eligible) for p in draft.parts))
        if not placement:
            continue
        owners, final = placement
        after = sum(
            max(0, final.get(k, profile.initial[k]) - profile.capacity[k])
            for k in rows
            if k[1] == scope.week
        )
        if after >= before:
            continue
        started = int(facts.started) + sum(c.in_progress for c in option.changes)
        rank = (
            profile.measure(final).rank(after, started, scope.priority),
            len(option.changes),
            sum(c.open_links for c in option.changes),
        )
        if best_rank is not None and rank >= best_rank:
            continue
        best_rank = rank
        best = CombinedPlan(
            week=scope.week,
            target_week=request.target_week,
            changes=option.changes,
            overload_before=before,
            overload_after=after,
            split_started=facts.started,
            split=SplitAllocation(
                task=task.title,
                source=parent[0],
                due=facts.due,
                total=facts.total,
                remaining=facts.remaining,
                parts=draft.parts,
                owners=tuple(k[0] for k in owners),
                external_links=sum(link.task == task.id for link in w.links),
            ),
            loads=tuple(
                TeamLoad(
                    member=k[0],
                    week=k[1],
                    before=profile.initial[k],
                    after=final[k],
                    capacity=profile.capacity[k],
                )
                for k in sorted(final)
            ),
        )
    return best or blocked("NO_COMBINED_PLAN_IN_BOUNDED_SEARCH")
