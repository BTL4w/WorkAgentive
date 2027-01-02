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


def test_explicit_mixed_strategy_cannot_fall_back_to_two_transfers() -> None:
    data = pair(move=True)
    limits = TeamBalance(target_week=2, require_both=True)
    scope = ReassignmentScope(week=1, team_balance=limits, request_review=True)
    plan = compare_team(data, scope).review
    assert plan and {e.move_week for e in plan.edits} == {True, False}
    w = data.workload
    dated = replace(w, tasks=(w.tasks[0], replace(w.tasks[1], due=w.tasks[0].due)))
    data = replace(data, workload=dated)
    transfers = compare_team(data, ReassignmentScope(week=1, team_balance=TeamBalance()))
    assert transfers.options[0].overload_after == 0
    declined = compare_team(data, scope)
    assert not declined.options and not declined.review
    conflict = declined.deadline_conflict
    assert conflict and conflict.latest_due < conflict.target_start
    assert conflict.tasks_due_before_start == 2 and conflict.affected[0].member == "Minh"
    assert conflict.affected[0].hours == 58
    assert declined.observation()["transfer_only_impact_evaluated"] is False
    assert declined.eligible_transfer_pairs == 2 and declined.eligible_week_moves == 0
    assert set(declined.blockers) == {"NO_ELIGIBLE_WEEK_MOVE", "MIXED_PLAN_REQUIRED"}


def test_bounded_search_reports_pruning_and_excludes_duplicate_tasks() -> None:
    data = pair()
    w = data.workload
    tasks = tuple(replace(w.tasks[0], id=uuid4(), title=f"Import {i}", effort=2) for i in range(18))
    data = replace(
        data,
        workload=replace(w, tasks=tasks),
        requirements=tuple(replace(data.requirements[0], id=t.id) for t in tasks),
    )
    scope = ReassignmentScope(week=1, team_balance=TeamBalance(min_changes=5), request_review=True)
    result = compare_team(data, scope)
    assert result.search_limited and result.review and len(result.options) == 3
    assert len({e.task_id for e in result.review.edits}) == 5
    assert result == compare_team(data, scope)


def test_requested_limits_and_summary_preserve_full_review() -> None:
    import json

    data = pair()
    w = data.workload
    tasks = tuple(replace(w.tasks[0], id=uuid4(), title=f"Import {i}", effort=1) for i in range(40))
    weeks = (
        replace(w.weeks[0], other_efforts=(40,)),
        replace(w.weeks[1], capacity=40, leave=0, other_efforts=()),
    )
    data = replace(
        data,
        workload=replace(w, tasks=tasks, weeks=weeks),
        requirements=tuple(replace(data.requirements[0], id=t.id) for t in tasks),
    )

    def compare(limits: TeamBalance):
        return compare_team(
            data, ReassignmentScope(week=1, team_balance=limits, request_review=True)
        )

    assert "max_options" not in TeamBalance().model_dump()
    assert [len(o.changes) for o in compare(TeamBalance()).options] == [5] * 3
    result = compare(TeamBalance(min_changes=20, max_changes=20, max_options=10))
    assert len(result.options) == 10 and result.review and len(result.review.edits) == 20
    summary = result.observation(summaries=True)
    assert len(json.dumps(summary)) < 16384 < len(json.dumps(result.observation()))
    assert "review" not in summary and summary["summary_only"]
    assert len(json.loads(json.dumps(summary))["options"]) == 10
    largest = compare(TeamBalance(min_changes=40, max_changes=40))
    assert largest.review and len(largest.review.edits) == 40
    assert largest.review.option.overload_after == 0


@pytest.mark.parametrize("reverse", [True, False])
@pytest.mark.parametrize("swap", [True, False])
def test_joint_capacity_and_standalone_safety(reverse: bool, swap: bool) -> None:
    from uuid import UUID

    from app.modules.people_capacity.domain.reassignment import TeamMember, simulate

    data = pair()
    w = data.workload
    a, b = data.team
    c = TeamMember(uuid4(), "Hoa", ("etl",))
    a = replace(a, skills=("etl",) if swap else ())
    first = replace(w.tasks[0], id=UUID(int=2 if reverse else 1), effort=20)
    second = replace(w.tasks[1], id=UUID(int=1 if reverse else 2), member=b.id, effort=10)
    weeks = (
        replace(w.weeks[0], other_efforts=(30 if swap else 40,)),
        replace(w.weeks[1], leave=0, other_efforts=(20,)),
        replace(w.weeks[0], member=c.id, other_efforts=(20,)),
    )
    data = replace(
        data,
        team=(a, b) if swap else (a, b, c),
        workload=replace(w, tasks=(first, second), weeks=weeks[:2] if swap else weeks),
        requirements=(
            replace(data.requirements[0], id=first.id),
            replace(data.requirements[1], id=second.id, skills=("etl",)),
        ),
    )
    assert not simulate(data, ReassignmentScope(week=1))[0]
    scope = ReassignmentScope(week=1, team_balance=TeamBalance(), request_review=True)
    result = compare_team(data, scope)
    assert result.review and len(result.review.edits) == 2
    plan = result.review.option
    assert plan.overload_after == 0 and all(r.after <= r.capacity for r in plan.loads)
    assert plan.overload_before == (10 if swap else 20)
    assert {(e.source_id, e.target_id) for e in result.review.edits} == {
        (a.id, b.id),
        (b.id, a.id if swap else c.id),
    }
    limited = compare_team(data, ReassignmentScope(week=1, team_balance=TeamBalance(max_changes=1)))
    assert all(
        r.after <= r.capacity for o in limited.options for r in o.loads if r.member == b.name
    )


def test_handoff_evidence_survives_summary() -> None:
    import json

    data = sample()
    task = replace(data.workload.tasks[0], due=data.today)
    data = replace(
        data,
        workload=replace(data.workload, tasks=(task,)),
        requirements=(replace(data.requirements[0], in_progress=True),),
    )
    result = compare_team(data, ReassignmentScope(week=1, team_balance=TeamBalance()))
    for summary in (True, False):
        view = json.loads(json.dumps(result.observation(summaries=summary)))
        option = view["options"][0]
        assert option["earliest_due"] == view["as_of"] == data.today.isoformat()
        assert option["started_tasks"] == option["due_today"] == 1
        assert option["open_links"] == option["undated"] == 0


def test_recommendation_reflects_priority_and_equal_relief_alternative() -> None:
    data = pair()
    w = data.workload
    data = replace(
        data,
        workload=replace(w, weeks=(replace(w.weeks[0], other_efforts=(24,)), w.weeks[1])),
        requirements=(replace(data.requirements[0], in_progress=True), data.requirements[1]),
    )
    scope = ReassignmentScope(week=1, team_balance=TeamBalance(max_changes=1))
    balanced = compare_team(data, scope)
    assert balanced.options[0].changes[0].in_progress
    for summary in (True, False):
        advice = balanced.observation(summaries=summary)
        assert advice["recommended_option"] == 1
        assert advice["same_relief_fewer_started_option"] == 2
    continuity = compare_team(data, scope.model_copy(update={"priority": "CONTINUITY"}))
    assert continuity.observation()["priority"] == "CONTINUITY"
    assert not continuity.options[0].changes[0].in_progress
    assert "same_relief_fewer_started_option" not in continuity.observation()
    blocked = compare_team(replace(data, team=data.team[:1]), scope)
    assert "recommended_option" not in blocked.observation()


def test_early_deadlines_skip_simulation_without_excluding_undated_tasks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from unittest.mock import Mock

    from app.modules.people_capacity.application import team_balance

    data = pair(move=True)
    review = Mock(wraps=team_balance.review_plan)
    monkeypatch.setattr(team_balance, "review_plan", review)
    scope = ReassignmentScope(week=1, team_balance=TeamBalance(target_week=2, require_both=True))
    result = compare_team(data, scope)
    assert result.options and result.deadline_conflict is None
    assert review.call_count == 1
    w = data.workload
    dated = replace(w, tasks=(w.tasks[0], replace(w.tasks[1], due=data.today)))
    blocked = compare_team(replace(data, workload=dated), scope)
    assert blocked.deadline_conflict and not blocked.options
    assert blocked.deadline_conflict.earliest_due == data.today
    assert blocked.deadline_conflict.latest_due == w.tasks[0].due
    assert review.call_count == 1


def test_current_team_load_includes_other_work_and_leave_without_simulating() -> None:
    from app.modules.people_capacity.application.reassignment import current_team_load

    data = sample().workload
    source, target = data.weeks
    week = replace(
        data, weeks=(replace(source, display_name="Minh"), replace(target, display_name="Lan"))
    )
    current = current_team_load(week, 1, 1)
    assert current and current.project_tasks == 1
    assert [(r.member, r.allocated, r.capacity) for r in current.rows] == [
        ("Minh", 48, 40),
        ("Lan", 10, 36),
    ]
    assert str(source.member) not in current.model_dump_json()
    assert current_team_load(week, 2, 1) is None
    assert current_team_load(data, 1, 1) is None
    partial = replace(week, weeks=(replace(week.weeks[0], capacity=None, other_efforts=(None,)),))
    unknown = current_team_load(partial, 1, 1)
    assert unknown and unknown.rows[0].capacity is None
    assert unknown.rows[0].unknown_efforts == 1 and unknown.rows[0].allocated == 14
