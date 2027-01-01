from dataclasses import replace
from datetime import date
from uuid import uuid4

import pytest

from app.modules.people_capacity.domain.workload_simulation import (
    RelatedTask,
    SimulationTask,
    WeekLoad,
    WeekMove,
    WorkloadSnapshot,
    simulate_week_moves,
)


def snapshot() -> WorkloadSnapshot:
    member, project, w1, w2 = uuid4(), uuid4(), uuid4(), uuid4()
    return WorkloadSnapshot(
        project,
        1,
        tuple(SimulationTask(uuid4(), project, 1, member, w1, 6, True) for _ in range(2)),
        (WeekLoad(member, w1, 1, 32, 0, (24,)), WeekLoad(member, w2, 2, 32, 0, (30,))),
    )


@pytest.mark.parametrize(
    ("capacity", "leave", "expected"),
    [(32, 0, 4), (40, 0, 0), (40, 8, 4), (0, 0, 36), (None, 0, None)],
)
def test_overload_moves_between_weeks(
    capacity: int | None, leave: int, expected: int | None
) -> None:
    s = snapshot()
    first, second = s.weeks
    s = replace(s, weeks=(first, replace(second, capacity=capacity, leave=leave)))
    selected, other = s.tasks
    result = simulate_week_moves(s, (WeekMove(selected.id, second.week),))
    assert [w.allocated_hours for w in result.before] == [36, 30]
    assert [w.allocated_hours for w in result.after] == [30, 36]
    assert [w.overload_hours for w in result.after] == [0, expected]
    assert selected.week == other.week == first.week
    assert result == simulate_week_moves(s, (WeekMove(selected.id, second.week),))


def test_missing_effort_stays_unknown() -> None:
    s = snapshot()
    t = replace(s.tasks[0], effort=None)
    result = simulate_week_moves(replace(s, tasks=(t,)), (WeekMove(t.id, s.weeks[1].week),))
    assert result.before[0].overload_hours is None
    assert result.after[1].unknown_efforts == 1
    assert result.after[1].overload_hours is None
    assert result.after[1].allocated_hours == 30


@pytest.mark.parametrize("case", ["duplicate", "closed", "foreign", "missing", "same", "invalid"])
def test_invalid_moves(case: str) -> None:
    s = snapshot()
    t = s.tasks[0]
    if case == "foreign":
        t = replace(t, project_id=uuid4())
    if case == "closed":
        t = replace(t, is_open=False)
    dest = {"same": t.week, "invalid": uuid4()}.get(case, s.weeks[1].week)
    move = WeekMove(uuid4() if case == "missing" else t.id, dest)
    with pytest.raises(ValueError, match="INVALID_WEEK_MOVE"):
        simulate_week_moves(
            replace(s, tasks=(t,)), (move, move) if case == "duplicate" else (move,)
        )


def test_batch_conserves_hours_per_person_across_opposite_moves() -> None:
    s = snapshot()
    a, b = s.tasks
    first, second = s.weeks
    peer = uuid4()
    b = replace(b, member=peer, week=second.week)
    weeks = (*s.weeks, replace(first, member=peer), replace(second, member=peer))
    comparison = simulate_week_moves(
        replace(s, tasks=(a, b), weeks=weeks),
        (WeekMove(b.id, first.week), WeekMove(a.id, second.week)),
    )
    assert [w.allocated_hours for w in comparison.before] == [30, 30, 24, 36]
    assert [w.allocated_hours for w in comparison.after] == [24, 36, 30, 30]
    assert [w.overload_hours for w in comparison.after] == [0, 4, 0, 0]


@pytest.mark.parametrize(
    ("day", "expected"),
    [
        (None, "UNKNOWN"),
        (3, "LATE"),
        (4, "WITHIN_WEEK"),
        (9, "WITHIN_WEEK"),
        (10, "CLEAR"),
        (11, "AFTER_WEEK"),
    ],
)
def test_deadlines_use_actual_destination_dates(day: int | None, expected: str) -> None:
    s = snapshot()
    src, dst = s.weeks
    task = replace(s.tasks[0], due=date(2027, 1, day) if day else None)
    dst = replace(dst, start=date(2027, 1, 4), end=date(2027, 1, 10))
    result = simulate_week_moves(
        replace(s, tasks=(task,), weeks=(src, dst)), (WeekMove(task.id, dst.week),)
    )
    assert result.checks[0].deadline == expected


def test_direct_edges_follow_joint_moves_and_preserve_unknown_order() -> None:
    s = snapshot()
    a, b = s.tasks
    src, dst = s.weeks
    src = replace(src, start=date(2027, 1, 4), end=date(2027, 1, 10))
    dst = replace(dst, start=date(2027, 1, 11), end=date(2027, 1, 17))
    links = (
        RelatedTask(a.id, b.id, False, src.start, src.end, None),
        RelatedTask(a.id, uuid4(), True, date(2027, 1, 18), date(2027, 1, 24), None),
        RelatedTask(a.id, uuid4(), False, None, None, None),
        RelatedTask(a.id, uuid4(), True, src.start, src.end, None),
        RelatedTask(a.id, uuid4(), False, date(2027, 1, 18), date(2027, 1, 24), None),
    )
    s = replace(s, weeks=(src, dst), links=links)
    move = WeekMove(a.id, dst.week)
    single = simulate_week_moves(s, (move,)).checks[0]
    assert (single.checked_links, single.blocks, single.blocked_by, single.uncertain_links) == (
        5,
        1,
        1,
        1,
    )
    batch = simulate_week_moves(s, (move, WeekMove(b.id, dst.week))).checks[0]
    assert (batch.blocks, batch.blocked_by, batch.uncertain_links) == (0, 1, 2)


@pytest.mark.parametrize("case", ["undated", "due", "dependency", "capacity", "unknown"])
def test_review_only_offers_valid_week_only_moves(case: str) -> None:
    from app.modules.people_capacity.application.week_move_policy import review_plan

    s = snapshot()
    src, dst = s.weeks
    dst = replace(
        dst,
        start=date(2027, 1, 11),
        end=date(2027, 1, 17),
        capacity=32 if case == "capacity" else 40,
        other_efforts=(None,) if case == "unknown" else (30,),
    )
    task = replace(s.tasks[0], title="Import", due=date(2027, 1, 10) if case == "due" else None)
    link = RelatedTask(task.id, uuid4(), False, None, None, None)
    s = replace(
        s,
        tasks=(task,),
        weeks=(src, dst),
        project_name="Launch",
        links=(link,) if case == "dependency" else (),
    )
    plan = review_plan(s, WeekMove(task.id, dst.week))
    if case == "undated":
        assert plan and plan.task_id == task.id and plan.due is None and plan.target_id == dst.week
    else:
        assert plan is None
