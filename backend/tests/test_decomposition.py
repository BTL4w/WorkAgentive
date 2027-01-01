"""T55 regression fixtures. All members have independently verified skills."""

from dataclasses import replace
from uuid import uuid4

from app.modules.people_capacity.application.team_balance import compare_team
from app.modules.people_capacity.domain.reassignment import TeamMember, TransferSnapshot
from tests.test_reassignment import sample
from work_management_ai.agents.assignment.reassignment import ReassignmentScope, TeamBalance


def constrained() -> TransferSnapshot:
    data = sample()
    w = data.workload
    a, b = data.team
    c = TeamMember(uuid4(), "Hoa", ("sql",))
    return replace(
        data,
        team=(replace(a, skills=("sql",)), b, c),
        workload=replace(
            w,
            weeks=(
                w.weeks[0],
                replace(w.weeks[1], other_efforts=(30,)),
                replace(w.weeks[0], member=c.id, other_efforts=(34,)),
            ),
        ),
    )


def test_whole_task_baseline() -> None:
    scope = ReassignmentScope(week=1, team_balance=TeamBalance())
    assert not compare_team(constrained(), scope).options
    assert compare_team(sample(), scope).options[0].overload_after == 0
