"""T57.6. Equal relief with unequal headroom and effective weekly capacity."""

from dataclasses import replace
from uuid import UUID

import pytest

from app.modules.people_capacity.application.reassignment import compare_options
from app.modules.people_capacity.application.team_balance import compare_team
from app.modules.people_capacity.domain.reassignment import TeamMember, TransferSnapshot
from tests.test_reassignment import sample
from work_management_ai.agents.assignment.reassignment import ReassignmentScope, TeamBalance


def workload(trang: int = 32, minh: int = 24, leave: int = 0) -> TransferSnapshot:
    data = sample()
    w = data.workload
    a, b = w.weeks
    people = (
        TeamMember(a.member, "Quân", ("sql",)),
        TeamMember(UUID(int=1), "Trang", ("sql",)),
        TeamMember(UUID(int=2), "Minh", ("sql",)),
    )
    return replace(
        data,
        team=people,
        workload=replace(
            w,
            tasks=(replace(w.tasks[0], effort=8),),
            weeks=(
                replace(a, other_efforts=(40,)),
                replace(
                    b, member=people[1].id, other_efforts=(trang,) if trang else (), leave=leave
                ),
                replace(b, member=people[2].id, other_efforts=(minh,), leave=0),
            ),
        ),
    )


@pytest.mark.parametrize(
    ("trang", "minh", "leave", "expected"),
    [
        (32, 24, 0, "Minh"),  # Both choices leave the source at 100%.
        (0, 24, 32, "Minh"),  # Filling an eight-hour week has lower squared cost.
        (32, 33, 0, "Trang"),  # Exact fit is the only safe option.
        (29, 24, 0, "Minh"),  # Same peak and no newly full weeks.
    ],
)
def test_equal_relief(trang: int, minh: int, leave: int, expected: str) -> None:
    data = workload(trang, minh, leave)
    scope = ReassignmentScope(week=1, request_review=True)
    single = compare_options(data, scope)
    team = compare_team(data, scope.model_copy(update={"team_balance": TeamBalance(max_changes=1)}))
    assert single.review and team.review
    assert (single.review.option.target, team.review.option.changes[0].target) == (
        expected,
        expected,
    )
    assert team.options[0].overload_after == 0
