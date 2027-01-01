"""T57.4. Three required methods share capacity and a single immutable result."""

from dataclasses import replace
from uuid import uuid4

import pytest

from app.modules.people_capacity.application.combined_balance import combine
from app.modules.people_capacity.application.decomposition import Source
from app.modules.people_capacity.domain.reassignment import TransferSnapshot
from tests.test_team_balance import pair
from work_management_ai.agents.assignment.reassignment import (
    CombinedPlan,
    ReassignmentScope,
    parse_comparison,
)
from work_management_ai.agents.planning.decomposition import (
    Breakdown,
    Part,
    PreparedSplit,
    SplitAttempt,
    SplitChoice,
    SplitComparison,
    SplitFacts,
    SplitRequest,
)


def scenario() -> tuple[TransferSnapshot, Source, ReassignmentScope]:
    data = pair(move=True)
    w = data.workload
    t, move = w.tasks
    assert t.due
    parent = replace(t, id=uuid4(), title="Reports", effort=8)
    data = replace(
        data,
        team=(replace(data.team[0], skills=("sql",)), data.team[1]),
        requirements=(*data.requirements, replace(data.requirements[0], id=parent.id)),
        workload=replace(
            w,
            tasks=(t, move, parent),
            weeks=(w.weeks[0], replace(w.weeks[1], other_efforts=(20,)), *w.weeks[2:]),
        ),
    )
    source = Source(
        parent,
        SplitFacts(
            task=parent.title,
            description="Two reports",
            criteria=(),
            total=8,
            remaining=8,
            skills=("sql",),
            due=t.due,
            started=False,
            free_hours=(),
        ),
        "a" * 64,
    )
    scope = ReassignmentScope(
        week=1,
        task_title=parent.title,
        split=SplitRequest(mode="COMBINE", target_week=2, count=2, redistribute=True),
    )
    return data, source, scope


def proposal(prepared: PreparedSplit, hours: tuple[int, int]) -> SplitAttempt:
    return SplitAttempt(
        fingerprint=prepared.fingerprint,
        choice=SplitChoice(
            clarification=None,
            breakdown=Breakdown(
                parts=tuple(
                    Part(
                        title=f"Report {i}",
                        hours=h,
                        deliverable="Summary",
                        skills=("sql",),
                        depends_on=(),
                    )
                    for i, h in enumerate(hours)
                )
            ),
        ),
    )


def test_combined_capacity_and_receipt() -> None:
    data, source, scope = scenario()
    prepared = combine(data, source, scope, None)
    assert isinstance(prepared, PreparedSplit) and prepared.facts
    assert prepared.facts.free_hours == (6, 2)
    result = combine(data, source, scope, proposal(prepared, (6, 2)))
    assert isinstance(result, CombinedPlan)
    assert result.split.owners == ("Minh", "Lan")
    assert result.overload_before == 26 and result.overload_after == 0
    assert {(r.member, r.week, r.after) for r in result.loads} == {
        ("Minh", 1, 40),
        ("Minh", 2, 10),
        ("Lan", 1, 36),
    }
    assert result.review is None and result.observation()["newly_full_slots"] == 1
    saved = result.model_dump(mode="json")
    assert parse_comparison(saved, scope) == result
    assert str(source.task.id) not in str(result.observation())
    with pytest.raises(ValueError, match="COMPARISON_SCOPE_MISMATCH"):
        parse_comparison(saved, scope.model_copy(update={"task_title": "Other"}))
    saved["loads"][0]["after"] -= 1
    with pytest.raises(ValueError, match="INVALID_COMBINED_PLAN"):
        parse_comparison(saved, scope)


@pytest.mark.parametrize("hours", [(4, 4), (6, 3)])
def test_whole_transfer_and_parts_cannot_reuse_capacity_or_add_hours(
    hours: tuple[int, int],
) -> None:
    data, source, scope = scenario()
    prepared = combine(data, source, scope, None)
    assert isinstance(prepared, PreparedSplit)
    result = combine(data, source, scope, proposal(prepared, hours))
    assert isinstance(result, SplitComparison)
    assert result.blocker == (
        "EFFORT_MISMATCH" if sum(hours) != 8 else "NO_COMBINED_PLAN_IN_BOUNDED_SEARCH"
    )
    assert result.review is None


def test_move_blocker_never_returns_a_partial_plan() -> None:
    data, source, scope = scenario()
    w = data.workload
    for dest in (
        replace(w.weeks[2], other_efforts=(31,)),
        replace(w.weeks[2], other_efforts=(None,)),
    ):
        blocked = combine(
            replace(data, workload=replace(w, weeks=(*w.weeks[:2], dest, w.weeks[3]))),
            source,
            scope,
            None,
        )
        assert isinstance(blocked, SplitComparison) and blocked.blocker and not blocked.review
    t, move, parent = w.tasks
    dated = replace(w, tasks=(t, replace(move, due=t.due), parent))
    blocked = combine(replace(data, workload=dated), source, scope, None)
    assert (
        isinstance(blocked, SplitComparison)
        and blocked.blocker == "ALL_WHOLE_TASKS_DUE_BEFORE_TARGET_WEEK"
    )


def test_combined_move_exposes_verified_target_end() -> None:
    from datetime import date

    data, source, scope = scenario()
    t, move, parent = data.workload.tasks
    move = replace(move, due=date(2030, 1, 16))
    data = replace(data, workload=replace(data.workload, tasks=(t, move, parent)))
    prepared = combine(data, source, scope, None)
    assert isinstance(prepared, PreparedSplit)
    result = combine(data, source, scope, proposal(prepared, (6, 2)))
    assert isinstance(result, CombinedPlan)
    (change,) = (c for c in result.changes if c.source_week != c.target_week)
    assert change.due == move.due and change.target_end == date(2030, 1, 20)
    assert parse_comparison(result.model_dump(mode="json"), scope) == result
