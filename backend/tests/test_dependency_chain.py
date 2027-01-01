"""T57.5. A valid first link must not conceal a blocked second link."""

from dataclasses import replace
from datetime import date
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.people_capacity.application.decomposition import source_for_split
from app.modules.people_capacity.application.week_move_policy import review_plan
from app.modules.people_capacity.domain.reassignment import TransferSnapshot, simulate
from app.modules.people_capacity.domain.workload_simulation import (
    RelatedTask,
    WeekMove,
    simulate_week_moves,
)
from tests.test_reassignment import sample
from work_management_ai.agents.assignment.reassignment import ReassignmentScope
from work_management_ai.agents.planning.decomposition import SplitRequest


def day(n: int) -> date:
    return date(2030, 1, n)


def chain(backward: bool, last: int | None) -> TransferSnapshot:
    data = sample()
    w = data.workload
    task = replace(w.tasks[0], due=day(10))
    middle = uuid4()
    links = (
        RelatedTask(task.id, middle, backward, day(7), day(13), day(9 if backward else 11)),
        RelatedTask(middle, uuid4(), backward, day(7), day(13), day(last) if last else None),
    )
    return replace(data, workload=replace(w, tasks=(task,), links=links))


@pytest.mark.parametrize("backward", [True, False])
def test_only_ordered_chains_permit_transfer(backward: bool) -> None:
    scope = ReassignmentScope(week=1)
    valid = chain(backward, 8 if backward else 12)
    choices, _ = simulate(valid, scope)
    assert choices and choices[0].option.open_links == 1
    for last in (10, None, 9 if backward else 11, 15):
        assert not simulate(chain(backward, last), scope)[0]
    if backward:
        assert not simulate(replace(valid, today=day(9)), scope)[0]


@pytest.mark.asyncio
async def test_split_rejects_downstream_inversion_before_reading_content() -> None:
    async with AsyncSession() as db:
        assert (
            await source_for_split(
                db, uuid4(), chain(False, 10), "Load", SplitRequest(mode="EXPLICIT")
            )
            == "DEPENDENCY_CONFLICT_OR_UNKNOWN"
        )


def test_move_checks_indirect_successor_before_review() -> None:
    data = sample()
    w = data.workload
    task = replace(w.tasks[0], due=None)
    dst = replace(w.weeks[0], week=uuid4(), number=2, start=day(14), end=day(20), other_efforts=())
    middle = uuid4()
    first = RelatedTask(task.id, middle, False, day(21), day(27), day(25))
    second = RelatedTask(middle, uuid4(), False, day(14), day(20), day(20))
    w = replace(w, tasks=(task,), weeks=(*w.weeks, dst), links=(first, second))
    move = WeekMove(task.id, dst.week)
    check = simulate_week_moves(w, (move,)).checks[0]
    assert (check.checked_links, check.blocks) == (2, 1)
    assert review_plan(w, move) is None
    assert review_plan(replace(w, links=(first,)), move)


def test_deadline_after_target_week_cannot_be_recommended_or_reviewed() -> None:
    from work_management_ai.tools.planning.exploration import Trial
    from work_management_ai.tools.planning.simulation import MoveCheck

    w = sample().workload
    task = w.tasks[0]
    dst = replace(w.weeks[0], week=uuid4(), number=0, start=day(1), end=day(6), other_efforts=())
    w = replace(w, weeks=(*w.weeks, dst))
    move = WeekMove(task.id, dst.week)
    check = MoveCheck.model_validate(
        simulate_week_moves(w, (move,)).checks[0], from_attributes=True
    )
    trial = Trial(
        indices=(1,),
        overload_before=8,
        overload_after=0,
        moved_hours=14,
        new_target_overload=0,
        checks=(check,),
    )
    assert check.deadline == "AFTER_WEEK" and "sau tuần đích" in check.summary(True)
    assert not trial.eligible and review_plan(w, move) is None


def test_chain_does_not_cross_siblings_and_cycle_cannot_pass() -> None:
    data = chain(False, 12)
    w = data.workload
    first, second = w.links
    sibling = RelatedTask(first.other, uuid4(), True, None, None, None)
    scope = ReassignmentScope(week=1)
    assert simulate(replace(data, workload=replace(w, links=(*w.links, sibling))), scope)[0]
    loop = RelatedTask(second.other, first.task, False, day(7), day(13), day(10))
    assert not simulate(replace(data, workload=replace(w, links=(*w.links, loop))), scope)[0]
