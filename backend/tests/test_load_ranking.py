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


def test_sparse_metrics_include_unchanged_slots_and_zero_capacity() -> None:
    from math import inf

    from app.modules.people_capacity.domain.load_ranking import LoadProfile

    profile = LoadProfile(
        {"a": 48, "b": 32, "c": 24, "d": 38}, {"a": 40, "b": 40, "c": 40, "d": 40}
    )
    assert profile.measure({"a": 32, "b": 34}).peak == 0.95
    assert profile.measure({"a": 40, "b": 40}).newly_full == 1
    assert profile.measure({"a": 40, "c": 32}).newly_full == 0
    assert (
        profile.measure({"a": 40, "c": 32}).pressure_delta
        < profile.measure({"a": 40, "b": 40}).pressure_delta
    )
    zero = LoadProfile({"a": 8, "b": 0}, {"a": 0, "b": 40})
    assert zero.measure({"a": 1}).peak == inf
    assert zero.measure({"a": 0, "b": 8}).peak == 0.2


def test_priority_and_relief_precede_optional_headroom() -> None:
    from app.modules.people_capacity.domain.load_ranking import LoadImpact

    full = LoadImpact(1, 1, 0)
    spare = LoadImpact(0, 0.9, -1)
    assert full.rank(0, 1, "BALANCE") < spare.rank(1, 0, "BALANCE")
    assert spare.rank(0, 1, "BALANCE") < full.rank(0, 0, "BALANCE")
    assert full.rank(0, 0, "CONTINUITY") < spare.rank(0, 1, "CONTINUITY")
    assert spare.rank(0, 0, "BALANCE") < LoadImpact(0, 0.95, -10).rank(0, 0, "BALANCE")


def test_single_and_batch_assignments_preserve_headroom_after_leave() -> None:
    from app.modules.people_capacity.application.decomposition import Source, simulate_split
    from app.modules.people_capacity.application.multi_split import allocate
    from work_management_ai.agents.planning.decomposition import (
        Breakdown,
        Part,
        SplitFacts,
        SplitRequest,
    )

    data = workload(0, 29, 32)
    w = data.workload
    task = replace(w.tasks[0], effort=10)
    assert task.due
    data = replace(data, workload=replace(w, tasks=(task,)))
    facts = SplitFacts(
        task=task.title,
        total=10,
        remaining=10,
        description="Reports",
        criteria=(),
        skills=("sql",),
        due=task.due,
        started=False,
        free_hours=(11, 8, 0),
    )
    source = Source(task, facts, "a" * 64)
    draft = Breakdown(
        parts=tuple(
            Part(
                title=f"Report {h}",
                deliverable="Report",
                hours=h,
                skills=facts.skills,
                depends_on=(),
            )
            for h in (8, 2)
        )
    )
    single = simulate_split(
        data, source, SplitRequest(mode="EXPLICIT", redistribute=True), draft, True
    )
    batch, _ = allocate(data, ((source, draft),), SplitRequest(mode="IF_NEEDED", max_tasks=2))
    assert single.review and batch
    assert single.review.option.owners == batch.tasks[0].owners == ("Minh", "Trang")
    assert sorted((r.after, r.capacity) for r in batch.loads) == [(2, 8), (37, 40), (40, 40)]


def test_ranking_evidence_explains_the_remaining_hours_in_both_views() -> None:
    data = workload()
    scope = ReassignmentScope(week=1)
    options = compare_options(data, scope).observation()["options"]
    assert isinstance(options, list) and len(options) == 2
    assert isinstance(options[0], dict) and options[0]["target_spare_hours"] == 8
    assert isinstance(options[1], dict) and options[1]["target_spare_hours"] == 0
    team = compare_team(data, ReassignmentScope(week=1, team_balance=TeamBalance(max_changes=1)))
    for condensed in (True, False):
        view = team.observation(summaries=condensed)["options"]
        assert isinstance(view, list) and len(view) == 2
        assert isinstance(view[0], dict) and view[0]["newly_full_slots"] == 0
        assert isinstance(view[1], dict) and view[1]["newly_full_slots"] == 1


def test_strategy_comparison_uses_common_baseline_and_survives_replay() -> None:
    from app.modules.people_capacity.application.decomposition import Source, simulate_split
    from app.modules.people_capacity.application.reassignment import compare_strategies
    from work_management_ai.agents.assignment.reassignment import StrategyComparison
    from work_management_ai.agents.planning.decomposition import (
        Breakdown,
        Part,
        SplitFacts,
        SplitRequest,
    )

    data = workload(24, 24)
    task = data.workload.tasks[0]
    assert task.due
    facts = SplitFacts(
        task=task.title,
        total=8,
        remaining=8,
        description="Reports",
        criteria=(),
        skills=("sql",),
        due=task.due,
        started=False,
        free_hours=(16, 16, 0),
    )
    source = Source(task, facts, "a" * 64)
    draft = Breakdown(
        parts=tuple(
            Part(title=name, deliverable="Report", hours=4, skills=facts.skills, depends_on=())
            for name in ("East", "West")
        )
    )
    req = SplitRequest(mode="COMPARE")
    split = simulate_split(data, source, req, draft, False)
    scope = ReassignmentScope(week=1, split=req)
    result = compare_strategies(data, scope, split, False)
    assert result.strategy_order == ("split", "transfers")
    from app.modules.assistant.domain.workload_view import WorkloadView, present, workload_preview

    view = workload_preview(result.model_dump(mode="json"))
    assert isinstance(view, WorkloadView)
    layout = {"blocks": ["recommendation", "table"], "columns": ["spare"]}
    assert present(view, layout)[1] is not None
    assert present(view, {**layout, "action": "approve"}) == (view, None)
    single = view.model_copy(update={"options": view.options[:1]})
    assert present(single, layout) == (single, None)
    assert present(single, {"blocks": ["bars"]})[1] is not None
    assert tuple(o.method for o in view.options) == result.strategy_order
    assert len(view.options[0].splits) == len(view.options[1].changes) == 1
    assert (
        StrategyComparison.model_validate_json(result.model_dump_json()).ranked()[0].strategy
        == "split"
    )
    payload = result.model_dump(mode="json")
    payload["strategy_order"] = ["split", "split"]
    with pytest.raises(ValueError, match="INVALID_STRATEGY_ORDER"):
        StrategyComparison.model_validate(payload)


@pytest.mark.parametrize("started", [False, True])
def test_equal_load_tie_exposes_fewer_handoffs_only_when_decisive(started: bool) -> None:
    data = workload(32, 37)
    w = data.workload
    task = w.tasks[0]
    tasks = (task, *(replace(task, id=UUID(int=i), title=f"Part {i}", effort=4) for i in (11, 12)))
    data = replace(
        data,
        workload=replace(
            w, tasks=tasks, weeks=(replace(w.weeks[0], other_efforts=(32,)), *w.weeks[1:])
        ),
        requirements=tuple(
            replace(data.requirements[0], id=t.id, in_progress=started and t.id != task.id)
            for t in tasks
        ),
    )
    result = compare_team(data, ReassignmentScope(week=1, team_balance=TeamBalance(max_changes=2)))
    assert len(result.options[0].changes) == 1
    assert len(result.options[1].changes) == 2
    for summary in (True, False):
        view = result.observation(summaries=summary)
        if started:
            assert "same_load_more_changes_options" not in view
        else:
            assert view["same_load_more_changes_options"] == [2]
        rows = view["options"]
        assert isinstance(rows, list) and isinstance(rows[0], dict) and isinstance(rows[1], dict)
        assert (rows[0]["change_count"], rows[1]["change_count"]) == (1, 2)
        assert rows[1]["started_tasks"] == (2 if started else 0)


def test_backend_ranking_reason_matches_deciding_criterion_and_legacy_fallback() -> None:
    from app.modules.assistant.domain.week_moves import TeamTable
    from app.modules.assistant.domain.workload_view import WorkloadView, workload_preview

    # 1. Equal-load tie broken by FEWER_CHANGES.
    data = workload(32, 37)
    w = data.workload
    task = w.tasks[0]
    tasks = (task, *(replace(task, id=UUID(int=i), title=f"Part {i}", effort=4) for i in (11, 12)))
    data = replace(
        data,
        workload=replace(
            w, tasks=tasks, weeks=(replace(w.weeks[0], other_efforts=(32,)), *w.weeks[1:])
        ),
        requirements=tuple(
            replace(data.requirements[0], id=t.id, in_progress=False) for t in tasks
        ),
    )
    fewer_changes = compare_team(
        data, ReassignmentScope(week=1, team_balance=TeamBalance(max_changes=2))
    )
    assert fewer_changes.ranking_reason == "FEWER_CHANGES"
    projected = workload_preview(fewer_changes.model_dump(mode="json"))
    assert isinstance(projected, TeamTable)
    assert projected.ranking_reason == "FEWER_CHANGES"

    # Legacy saved payload (missing ranking_reason) still derives provable FEWER_CHANGES.
    legacy_payload = fewer_changes.model_dump(mode="json", exclude={"ranking_reason"})
    legacy_projected = workload_preview(legacy_payload)
    assert isinstance(legacy_projected, TeamTable)
    assert legacy_projected.ranking_reason == "FEWER_CHANGES"

    # 2. Equal relief broken by FEWER_NEWLY_FULL.
    full_vs_spare = compare_team(
        workload(), ReassignmentScope(week=1, team_balance=TeamBalance(max_changes=1))
    )
    assert full_vs_spare.ranking_reason == "FEWER_NEWLY_FULL"

    # 3. Equal relief & newly_full broken by LOWER_PEAK_LOAD on live run,
    #    while legacy payload without full-team baseline does NOT guess.
    peak_case = compare_team(
        workload(29, 24, 0), ReassignmentScope(week=1, team_balance=TeamBalance(max_changes=1))
    )
    assert peak_case.ranking_reason in ("LOWER_PEAK_LOAD", "MORE_EVEN_LOAD")
    legacy_peak = workload_preview(peak_case.model_dump(mode="json", exclude={"ranking_reason"}))
    assert isinstance(legacy_peak, TeamTable)
    assert legacy_peak.ranking_reason is None

    # 4. Strategy comparison carries verified ranking_reason into WorkloadView.
    from app.modules.people_capacity.application.decomposition import Source, simulate_split
    from app.modules.people_capacity.application.reassignment import compare_strategies
    from work_management_ai.agents.planning.decomposition import (
        Breakdown,
        Part,
        SplitFacts,
        SplitRequest,
    )

    s_data = workload(24, 24)
    s_task = s_data.workload.tasks[0]
    assert s_task.due
    facts = SplitFacts(
        task=s_task.title,
        total=8,
        remaining=8,
        description="Reports",
        criteria=(),
        skills=("sql",),
        due=s_task.due,
        started=False,
        free_hours=(16, 16, 0),
    )
    source = Source(s_task, facts, "a" * 64)
    draft = Breakdown(
        parts=tuple(
            Part(title=name, deliverable="Report", hours=4, skills=facts.skills, depends_on=())
            for name in ("East", "West")
        )
    )
    req = SplitRequest(mode="COMPARE")
    split = simulate_split(s_data, source, req, draft, False)
    strat = compare_strategies(s_data, ReassignmentScope(week=1, split=req), split, False)
    assert strat.ranking_reason is not None
    strat_view = workload_preview(strat.model_dump(mode="json"))
    assert isinstance(strat_view, WorkloadView)
    assert strat_view.ranking_reason == strat.ranking_reason
