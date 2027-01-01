from dataclasses import replace
from datetime import date
from uuid import uuid4

import pytest

from app.modules.people_capacity.application.team_balance import compare_team
from app.modules.people_capacity.domain.reassignment import TransferSnapshot
from app.modules.people_capacity.domain.workload_simulation import RelatedTask
from tests.test_reassignment import sample
from work_management_ai.agents.assignment.reassignment import ReassignmentScope, TeamBalance


def pair(*, move: bool = False) -> TransferSnapshot:
    data = sample()
    w = data.workload
    t = w.tasks[0]
    other = replace(t, id=uuid4(), title="Review", effort=10, due=None if move else t.due)
    weeks = list(w.weeks)
    if move:
        dest = uuid4()
        weeks.extend(
            replace(
                s,
                number=2,
                week=dest,
                start=date(2030, 1, 14),
                end=date(2030, 1, 20),
                other_efforts=(),
            )
            for s in w.weeks
        )
    return replace(
        data,
        workload=replace(w, tasks=(t, other), weeks=tuple(weeks)),
        requirements=(*data.requirements, replace(data.requirements[0], id=other.id)),
    )


@pytest.mark.parametrize("move", [True, False])
def test_cumulative_balance_and_private_review(move: bool) -> None:
    data = pair(move=move)
    scope = ReassignmentScope(week=1, team_balance=TeamBalance(target_week=2 if move else None))
    result = compare_team(data, scope)
    assert not result.review and len(result.options) >= 2
    best = result.options[0]
    assert len(best.changes) == 2
    assert (best.overload_before, best.overload_after) == (18, 0)
    assert {(r.member, r.week, r.after) for r in best.loads} == (
        {("Minh", 1, 34), ("Lan", 1, 24), ("Minh", 2, 10)}
        if move
        else {("Minh", 1, 34), ("Lan", 1, 34)}
    )
    review = compare_team(data, scope.model_copy(update={"request_review": True}))
    assert review.review and review.review.option == best
    assert len({e.task_id for e in review.review.edits}) == 2
    assert review.observation() == result.observation()
    assert str(data.workload.tasks[0].id) not in str(review.observation())


def test_individually_valid_transfers_cannot_overbook_one_recipient() -> None:
    data = pair()
    w = data.workload
    data = replace(
        data, workload=replace(w, weeks=(w.weeks[0], replace(w.weeks[1], other_efforts=(14,))))
    )
    result = compare_team(
        data, ReassignmentScope(week=1, team_balance=TeamBalance(), request_review=True)
    )
    assert len(result.options) == 2 and all(len(o.changes) == 1 for o in result.options)
    combined = compare_team(
        data,
        ReassignmentScope(week=1, team_balance=TeamBalance(min_changes=2), request_review=True),
    )
    assert not combined.options and not combined.review


def test_week_constraints_and_unknown_hours_block_combination() -> None:
    data = pair(move=True)
    scope = ReassignmentScope(week=1, team_balance=TeamBalance(min_changes=2, target_week=2))
    w = data.workload
    task = w.tasks[-1]
    link = RelatedTask(task.id, uuid4(), False, None, None, None)
    for changed in (
        replace(w, links=(link,)),
        replace(w, weeks=(*w.weeks[:-1], replace(w.weeks[-1], other_efforts=(None,)))),
    ):
        assert not compare_team(replace(data, workload=changed), scope).options
    dated = replace(w, tasks=(w.tasks[0], replace(task, due=w.tasks[0].due)))
    options = compare_team(replace(data, workload=dated), scope).options
    assert options and all(c.target_week == 1 for o in options for c in o.changes)
    moves = compare_team(
        data,
        ReassignmentScope(week=1, team_balance=TeamBalance(allow_transfers=False, target_week=2)),
    )
    assert len(moves.options) == 1 and moves.options[0].changes[0].target_week == 2


def test_keep_started_is_a_hard_limit() -> None:
    data = pair()
    data = replace(
        data, requirements=(replace(data.requirements[0], in_progress=True), data.requirements[1])
    )
    result = compare_team(
        data, ReassignmentScope(week=1, team_balance=TeamBalance(keep_started=True))
    )
    assert [c.task for c in result.options[0].changes] == ["Review"]
