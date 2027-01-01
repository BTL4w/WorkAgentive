from dataclasses import replace
from uuid import uuid4

import pytest

from app.modules.people_capacity.domain.workload_simulation import (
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
