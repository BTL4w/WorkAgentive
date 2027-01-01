"""T56. Fixed whole-task baseline across capacity, evidence and review boundaries."""

from dataclasses import replace
from datetime import timedelta

import pytest

from app.modules.people_capacity.application.team_balance import compare_team
from tests.test_reassignment import sample
from work_management_ai.agents.assignment.reassignment import ReassignmentScope, TeamBalance


@pytest.mark.parametrize("review", [False, True], ids=["advice", "review"])
@pytest.mark.parametrize(
    ("source", "recipient", "condition", "feasible"),
    [
        (34, 10, "normal", True),
        (34, 22, "exact_fit", True),
        (34, 23, "leave", False),
        (26, 10, "uneven_within_capacity", True),
        (27, 10, "one_over", True),
        (40, 22, "both_full", True),
        (42, 10, "partial", True),
        (34, None, "unknown_load", False),
        (34, 10, "wrong_skill", False),
        (34, 10, "no_skill", False),
        (34, 10, "past", False),
        (34, 10, "started", True),
        (34, 10, "keep_started", False),
        (34, 10, "two_required", False),
        (34, 10, "ambiguous", False),
    ],
)
def test_team_benchmark(
    source: int, recipient: int | None, condition: str, feasible: bool, review: bool
) -> None:
    data = sample()
    w = data.workload
    a, b = w.weeks
    req = data.requirements[0]
    team = data.team
    if condition == "ambiguous":
        team = (team[0], replace(team[1], name=team[0].name))
    if condition in ("wrong_skill", "no_skill"):
        req = replace(req, skills=("java",) if condition == "wrong_skill" else ())
    if condition in ("started", "keep_started"):
        req = replace(req, in_progress=True)
    data = replace(
        data,
        team=team,
        requirements=(req,),
        today=data.today + timedelta(days=7 if condition == "past" else 0),
        workload=replace(
            w,
            weeks=(replace(a, other_efforts=(source,)), replace(b, other_efforts=(recipient,))),
        ),
    )
    scope = ReassignmentScope(
        week=1,
        request_review=review,
        team_balance=TeamBalance(
            keep_started=condition == "keep_started",
            min_changes=2 if condition == "two_required" else 1,
        ),
    )
    result = compare_team(data, scope)
    assert bool(result.options) is feasible
    assert bool(result.review) is (review and feasible)
    if feasible:
        assert result.options[0].overload_after == max(0, source - 40)


def test_comparison_preserves_whole_alternatives_when_split_blocked() -> None:
    from pydantic import ValidationError

    from app.modules.people_capacity.application.reassignment import compare_strategies
    from tests.test_team_balance import pair
    from work_management_ai.agents.assignment.reassignment import parse_comparison
    from work_management_ai.agents.planning.decomposition import SplitComparison, SplitRequest

    request = SplitRequest(mode="COMPARE", target_week=2)
    scope = ReassignmentScope(week=1, split=request)
    for change in ({"request_review": True}, {"week": 2}, {"recipient": "Lan"}):
        with pytest.raises(ValidationError):
            ReassignmentScope.model_validate({**scope.model_dump(), **change})
    data = pair(move=True)
    result = compare_strategies(
        data, scope, SplitComparison(week=1, blocker="SPECIFY_ONE_OPEN_TASK"), False
    )
    assert result.schedule and result.schedule.options and result.transfers.options
    assert all(c.source == c.target for c in result.schedule.options[0].changes)
    assert all(c.source != c.target for c in result.transfers.options[0].changes)
    assert result.overload_before == 18
    assert parse_comparison(result.model_dump(mode="json"), scope) == result
    view = result.observation()
    assert view["split_evaluation"] == {
        "status": "NOT_EVALUATED",
        "required_input": "ONE_OPEN_TASK_TITLE",
        "feasibility": "UNKNOWN",
    }
    transfers, schedule = view["transfers"], view["schedule"]
    assert isinstance(transfers, dict) and "eligible_week_moves" not in transfers
    assert isinstance(schedule, dict) and "eligible_transfer_pairs" not in schedule
    assert str(data.workload.project_id) not in str(view)
    assert not result.review and not result.transfers.review and not result.schedule.review


def test_strategy_order_prioritizes_relief_then_exposure_then_changes() -> None:
    from work_management_ai.agents.assignment.reassignment import StrategyImpact

    best = StrategyImpact(
        strategy="transfers",
        overload_after=0,
        started_tasks=0,
        newly_full_slots=0,
        links=0,
        changes=1,
    )
    ordered = [
        best,
        best.model_copy(update={"changes": 3}),
        best.model_copy(update={"links": 1}),
        best.model_copy(update={"newly_full_slots": 1}),
        best.model_copy(update={"started_tasks": 1}),
        best.model_copy(update={"overload_after": 1}),
    ]
    assert sorted(reversed(ordered), key=StrategyImpact.rank) == ordered


@pytest.mark.parametrize(
    ("source", "recipient", "hours", "winner"),
    [
        (34, 10, (6, 4, 4), "transfers"),
        (34, 22, (6, 4, 4), "split"),  # whole transfer consumes the last free hour
        (34, 23, (6, 4, 4), "split"),
        (34, 28, (6, 4, 4), "split"),  # demo, both finish at capacity
        (34, 29, (6, 4, 4), None),
        (34, 28, (7, 7), None),  # aggregate capacity is enough, neither can take both
        (34, 28, (8, 6), "split"),
        (34, 28, (9, 5), None),
        (34, 28, (4, 4, 3, 3), "split"),
        (34, 28, (4, 3, 3, 2, 2), "split"),
        (34, 28, (4, 2, 2, 2, 2, 2), "split"),
        (35, 27, (9, 5), "split"),
        (36, 26, (6, 4, 4), "split"),
        (40, 22, (8, 6), "transfers"),
        (42, 10, (8, 6), "transfers"),  # partial relief only
    ],
)
def test_split_vs_transfer_benchmark(
    source: int, recipient: int, hours: tuple[int, ...], winner: str | None
) -> None:
    from app.modules.people_capacity.application.decomposition import Source, simulate_split
    from app.modules.people_capacity.application.reassignment import compare_strategies
    from work_management_ai.agents.planning.decomposition import (
        Breakdown,
        Part,
        SplitFacts,
        SplitRequest,
    )

    data = sample()
    w = data.workload
    task = w.tasks[0]
    assert task.due
    a, b = w.weeks
    data = replace(
        data,
        team=(replace(data.team[0], skills=("sql",)), data.team[1]),
        workload=replace(
            w,
            weeks=(
                replace(a, other_efforts=(source,)),
                replace(b, other_efforts=(recipient,)),
            ),
        ),
    )
    facts = SplitFacts(
        task=task.title,
        description="Import by warehouse",
        criteria=(),
        skills=("sql",),
        due=task.due,
        total=14,
        remaining=14,
        started=False,
        free_hours=(max(0, 40 - source), 36 - recipient),
    )
    draft = Breakdown(
        parts=tuple(
            Part(
                title=f"Warehouse {i}",
                deliverable=f"Report {i}",
                hours=h,
                skills=("sql",),
                depends_on=(),
            )
            for i, h in enumerate(hours)
        )
    )
    request = SplitRequest(mode="COMPARE")
    split = simulate_split(data, Source(task, facts, "a" * 64), request, draft, False)
    result = compare_strategies(data, ReassignmentScope(week=1, split=request), split, False)
    order = result.ranked()
    assert (order[0].strategy if order else None) == winner
    assert result.review is None
    if order:
        assert order[0].overload_after == max(0, source - 40)
