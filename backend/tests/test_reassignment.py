from dataclasses import replace
from datetime import date
from uuid import uuid4

import pytest

from app.modules.people_capacity.domain.reassignment import (
    TaskRequirements,
    TeamMember,
    TransferSnapshot,
    simulate,
)
from app.modules.people_capacity.domain.workload_simulation import (
    RelatedTask,
    SimulationTask,
    WeekLoad,
    WorkloadSnapshot,
)
from work_management_ai.agents.assignment.reassignment import ReassignmentScope


def sample() -> TransferSnapshot:
    project, week, task, source, target = (uuid4() for _ in range(5))
    start, end = date(2030, 1, 7), date(2030, 1, 13)
    return TransferSnapshot(
        WorkloadSnapshot(
            project,
            1,
            (SimulationTask(task, project, 1, source, week, 14, True, end, "Load"),),
            (
                WeekLoad(source, week, 1, 40, 0, (34,), start, end),
                WeekLoad(target, week, 1, 40, 4, (10,), start, end),
            ),
            project_name="Launch",
        ),
        (TeamMember(source, "Minh", ()), TeamMember(target, "Lan", ("sql",))),
        (TaskRequirements(task, ("SQL",), False),),
        start,
    )


def test_transfer_keeps_week_and_counts_other_work_and_leave() -> None:
    data = sample()
    choices, _ = simulate(data, ReassignmentScope(week=1))
    option = choices[0].option
    assert (option.source_before - option.hours, option.target_before + option.hours) == (34, 24)
    assert option.target_capacity == 36
    assert not simulate(data, ReassignmentScope(week=2))[0]
    assert not simulate(data, ReassignmentScope(week=1, recipient="A"))[0]


@pytest.mark.parametrize(
    "case", ["skill", "missing", "overload", "unknown", "late", "link", "duplicate", "self"]
)
def test_ineligible(case: str) -> None:
    data = sample()
    work = data.workload
    src, dst = work.weeks
    if case in ("skill", "missing"):
        data = replace(
            data,
            requirements=(
                replace(data.requirements[0], skills=("java",) if case == "skill" else ()),
            ),
        )
    elif case in ("overload", "unknown"):
        work = replace(
            work, weeks=(src, replace(dst, other_efforts=(23,) if case == "overload" else (None,)))
        )
    elif case == "late":
        data = replace(data, today=date(2030, 1, 14))
    elif case == "link":
        work = replace(
            work, links=(RelatedTask(work.tasks[0].id, uuid4(), True, None, None, None),)
        )
    elif case == "duplicate":
        data = replace(data, team=(*data.team, replace(data.team[1], id=uuid4())))
    else:
        data = replace(data, team=data.team[:1])
    choices, reasons = simulate(replace(data, workload=work), ReassignmentScope(week=1))
    assert not choices and reasons


def test_comparison_limits_display_and_binds_review_to_verified_winner() -> None:
    from app.modules.people_capacity.application.reassignment import compare_options

    data = sample()
    others = tuple(TeamMember(uuid4(), name, ("sql",)) for name in ("A", "B", "C"))
    extra = tuple(replace(data.workload.weeks[1], member=m.id, other_efforts=(20,)) for m in others)
    data = replace(
        data,
        team=(*data.team, *others),
        workload=replace(data.workload, weeks=(*data.workload.weeks, *extra)),
    )
    result = compare_options(data, ReassignmentScope(week=1))
    assert result.eligible_count == 4 and len(result.options) == 3
    assert result.options[0].target == "Lan" and not result.review
    scope = ReassignmentScope(week=1, request_review=True)
    plan = compare_options(data, scope).review
    assert plan and plan.option == result.options[0] and plan.task_id == data.workload.tasks[0].id
    assert compare_options(data, scope).review == plan
    assert compare_options(replace(data, today=date(2030, 1, 8)), scope).review != plan
    assert not compare_options(
        data, ReassignmentScope(week=1, task_title="Other", request_review=True)
    ).review


def test_comparison_hides_rejected_pair_reasons_and_private_review_fields() -> None:
    from app.modules.people_capacity.application.reassignment import compare_options

    data = sample()
    other = TeamMember(uuid4(), "No matching skill", ())
    result = compare_options(
        replace(data, team=(*data.team, other)), ReassignmentScope(week=1, request_review=True)
    )
    assert result.review and result.blockers
    view = result.observation()
    assert view["blockers"] == [] and "review" not in view
    assert str(other.id) not in str(view) and str(result.review.target_id) not in str(view)
    options = view["options"]
    assert isinstance(options, list) and isinstance(options[0], dict)
    assert options[0]["verified_matching_skills"] == ["sql"]
    assert options[0]["source_after"] == 34 and options[0]["target_after"] == 24


def test_no_eligible_transfer_reports_blockers_without_review() -> None:
    from app.modules.people_capacity.application.reassignment import compare_options

    data = sample()
    result = compare_options(
        replace(data, team=data.team[:1]), ReassignmentScope(week=1, request_review=True)
    )
    view = result.observation()
    assert not result.review and view["options"] == []
    assert result.blockers and view["blockers"] == list(result.blockers)


def test_continuity_prefers_not_started_when_both_remove_overload() -> None:
    from app.modules.people_capacity.application.reassignment import compare_options

    data = sample()
    w = data.workload
    extra = replace(w.tasks[0], id=uuid4(), title="In progress", effort=16)
    source = replace(w.weeks[0], other_efforts=(18,))
    data = replace(
        data,
        workload=replace(w, tasks=(*w.tasks, extra), weeks=(source, w.weeks[1])),
        requirements=(*data.requirements, TaskRequirements(extra.id, ("sql",), True)),
    )
    assert compare_options(data, ReassignmentScope(week=1)).options[0].task_title == "In progress"
    assert (
        compare_options(data, ReassignmentScope(week=1, priority="CONTINUITY"))
        .options[0]
        .task_title
        == "Load"
    )


def test_team_plan_requires_distinct_tasks_and_valid_scope() -> None:
    from pydantic import ValidationError

    from work_management_ai.agents.assignment.reassignment import TeamBalance

    for limits in (
        {"min_changes": 2, "max_changes": 1},
        {"target_week": 1},
        {"allow_transfers": False},
        {"min_changes": 6, "max_changes": 5},
        {"max_changes": 41},
        {"max_options": 11},
        {"max_options": 0},
        {"max_changes": True},
    ):
        with pytest.raises(ValidationError):
            ReassignmentScope(week=1, team_balance=TeamBalance.model_validate(limits))
    with pytest.raises(ValidationError):
        ReassignmentScope(week=1, team_balance=TeamBalance(), recipient="Lan")
    assert "team_balance" not in ReassignmentScope(week=1).model_dump()
