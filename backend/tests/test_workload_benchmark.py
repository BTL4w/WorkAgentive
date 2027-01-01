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
