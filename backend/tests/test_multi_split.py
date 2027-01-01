"""T57.3. A 56-hour owner and two qualified teammates with eight free hours each."""

from dataclasses import replace
from uuid import UUID

import pytest

from app.modules.people_capacity.application.decomposition import Source, simulate_split
from app.modules.people_capacity.application.team_balance import compare_team
from app.modules.people_capacity.domain.reassignment import TaskRequirements, TransferSnapshot
from tests.test_decomposition import constrained
from work_management_ai.agents.assignment.reassignment import ReassignmentScope, TeamBalance
from work_management_ai.agents.planning.decomposition import (
    Breakdown,
    Part,
    SplitFacts,
    SplitRequest,
)


def fixture() -> tuple[TransferSnapshot, tuple[Source, ...], tuple[Breakdown, ...]]:
    data = constrained()
    w = data.workload
    a, b, c = w.weeks
    tasks = tuple(
        replace(w.tasks[0], id=UUID(int=i), title=title, effort=hours)
        for i, (title, hours) in enumerate((("Audit", 14), ("Test", 12), ("Deploy", 30)), 1)
    )
    team = tuple(
        replace(m, skills=skills)
        for m, skills in zip(data.team, (("sql", "qa"), ("sql",), ("qa",)), strict=True)
    )
    requirements = tuple(
        TaskRequirements(t.id, (skill,), False)
        for t, skill in zip(tasks, ("sql", "qa", "cloud"), strict=True)
    )
    data = replace(
        data,
        team=team,
        requirements=requirements,
        workload=replace(
            w,
            tasks=tasks,
            weeks=(
                replace(a, other_efforts=()),
                replace(b, other_efforts=(28,)),
                replace(c, other_efforts=(32,)),
            ),
        ),
    )
    sources: list[Source] = []
    drafts: list[Breakdown] = []
    for task, req in zip(tasks[:2], requirements[:2], strict=True):
        assert task.due and task.effort
        facts = SplitFacts(
            task=task.title,
            total=task.effort,
            remaining=task.effort,
            skills=req.skills,
            description="Two independent reports",
            criteria=(),
            started=False,
            due=task.due,
            free_hours=(8, 0),
        )
        sources.append(Source(task, facts, str(task.id.int) * 64))
        drafts.append(
            Breakdown(
                parts=tuple(
                    Part(
                        title=f"{task.title} {i}",
                        deliverable=f"Report {i}",
                        hours=h,
                        skills=req.skills,
                        depends_on=(),
                    )
                    for i, h in enumerate((task.effort - 8, 8))
                )
            )
        )
    return data, tuple(sources), tuple(drafts)


def test_single_task_baseline_cannot_clear_sixteen_hours() -> None:
    data, sources, drafts = fixture()
    assert not compare_team(data, ReassignmentScope(week=1, team_balance=TeamBalance())).options
    for source, draft in zip(sources, drafts, strict=True):
        result = simulate_split(data, source, SplitRequest(mode="IF_NEEDED"), draft, False)
        assert result.blocker == "SOURCE_STILL_OVER_CAPACITY"


@pytest.mark.asyncio
async def test_candidate_selection_filters_skills_and_ambiguous_titles(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from unittest.mock import AsyncMock

    from sqlalchemy.ext.asyncio import AsyncSession

    from app.modules.people_capacity.application import multi_split

    data, sources, _ = fixture()
    lookup = AsyncMock(side_effect=sources)
    monkeypatch.setattr(multi_split, "source_for_split", lookup)
    req = SplitRequest(mode="IF_NEEDED", max_tasks=3)
    async with AsyncSession() as db:
        selection = await multi_split.select_sources(db, UUID(int=5), data, req)
        assert isinstance(selection, multi_split.Selection)
        assert selection.sources == sources and not selection.limited
        assert [call.args[3] for call in lookup.await_args_list] == ["Audit", "Test"]
        w = data.workload
        duplicate = replace(w.tasks[1], title="AUDIT")
        changed = replace(data, workload=replace(w, tasks=(w.tasks[0], duplicate, w.tasks[2])))
        assert (
            await multi_split.select_sources(db, UUID(int=5), changed, req)
            == "NO_ELIGIBLE_SPLIT_TASK"
        )


def test_joint_capacity_and_shared_recipient() -> None:
    from app.modules.people_capacity.application.multi_split import allocate

    data, sources, drafts = fixture()
    req = SplitRequest(mode="IF_NEEDED", max_tasks=2)
    pairs = tuple(zip(sources, drafts, strict=True))
    result, limited = allocate(data, pairs, req)
    assert result and not limited
    assert (result.overload_before, result.overload_after) == (16, 0)
    assert sorted((r.before, r.after) for r in result.loads) == [(28, 36), (32, 40), (56, 40)]
    assert [t.owners for t in result.tasks] == [(data.team[0].name, m.name) for m in data.team[1:]]
    a, b, c = data.team
    shared = replace(data, team=(a, replace(b, skills=a.skills), replace(c, skills=())))
    assert allocate(shared, pairs, req) == (None, False)


def test_rank_subsets_and_reject_out_of_scope_or_invalid_drafts() -> None:
    from app.modules.people_capacity.application.multi_split import Selection, simulate_batch
    from work_management_ai.agents.planning.decomposition import BatchChoice, TaskChoice

    data, sources, drafts = fixture()
    choice = BatchChoice(
        choices=tuple(
            TaskChoice(task=s.facts.task, breakdown=d, clarification=None)
            for s, d in zip(sources, drafts, strict=True)
        )
    )
    req = SplitRequest(mode="IF_NEEDED", max_tasks=3)
    selection = Selection(sources, True)
    assert [s.free_hours for s in selection.planning_facts(data)] == [(10, 8), (10, 8)]
    result = simulate_batch(data, selection, req, choice)
    assert result.bundle and len(result.bundle.tasks) == 2 and result.bundle.search_limited
    assert not result.review and "review" not in result.observation()
    assert (
        simulate_batch(data, selection, req, BatchChoice(choices=choice.choices[::-1])).blocker
        == "INVALID_SPLIT_SCOPE"
    )
    w = data.workload
    smaller = replace(
        data, workload=replace(w, tasks=(*w.tasks[:2], replace(w.tasks[2], effort=22)))
    )
    best = simulate_batch(smaller, selection, req, choice)
    # One parent would fill a recipient. Two leave headroom for everyone.
    assert best.bundle and len(best.bundle.tasks) == 2 and best.bundle.overload_after == 0
    assert all(row.after < row.capacity for row in best.bundle.loads)
    started = replace(sources[0], facts=sources[0].facts.model_copy(update={"started": True}))
    active = Selection((started, sources[1]), False)
    continuity = simulate_batch(smaller, active, req, choice, priority="CONTINUITY")
    assert continuity.bundle and [t.task for t in continuity.bundle.tasks] == ["Test"]
    assert continuity.bundle.overload_after == 0
    balanced = simulate_batch(smaller, active, req, choice)
    assert balanced.bundle and balanced.bundle.tasks == best.bundle.tasks
    for changes, reason in [
        ({"hours": 1}, "EFFORT_MISMATCH"),
        ({"skills": ("other",)}, "SKILL_REQUIREMENTS_CHANGED"),
        ({"title": "Deploy"}, "DUPLICATE_TASK_TITLE"),
    ]:
        a, b = drafts[0].parts
        invalid = Breakdown(parts=(a.model_copy(update=changes), b))
        altered = BatchChoice(
            choices=(choice.choices[0].model_copy(update={"breakdown": invalid}), choice.choices[1])
        )
        valid = simulate_batch(smaller, selection, req, altered)
        assert (
            valid.bundle
            and valid.bundle.blockers == (reason,)
            and valid.bundle.tasks[0].task == "Test"
        )


def test_three_parents_preserve_completed_work_and_scope() -> None:
    from app.modules.people_capacity.application.multi_split import Selection, simulate_batch
    from app.modules.people_capacity.domain.reassignment import TeamMember
    from work_management_ai.agents.assignment.reassignment import parse_comparison
    from work_management_ai.agents.planning.decomposition import BatchChoice, TaskChoice

    data, sources, drafts = fixture()
    w = data.workload
    a, b, c = data.team
    d = TeamMember(UUID(int=100), "Dan", ("cloud",))
    data = replace(
        data,
        team=(replace(a, skills=(*a.skills, "cloud")), b, c, d),
        requirements=(*data.requirements[:2], replace(data.requirements[2], in_progress=True)),
        workload=replace(
            w,
            weeks=(
                replace(w.weeks[0], other_efforts=(8,)),
                *w.weeks[1:],
                replace(w.weeks[0], member=d.id, other_efforts=(34,)),
            ),
        ),
    )
    deploy = Source(
        w.tasks[2],
        sources[0].facts.model_copy(
            update=dict(
                task="Deploy",
                total=30,
                remaining=28,
                skills=("cloud",),
                started=True,
                done_text="Setup",
            )
        ),
        "3" * 64,
    )
    draft = Breakdown(
        parts=tuple(
            Part(
                title=f"Deploy {h}", deliverable="Build", hours=h, skills=("cloud",), depends_on=()
            )
            for h in (22, 6)
        )
    )
    selection = Selection((*sources, deploy), False)
    choice = BatchChoice(
        choices=tuple(
            TaskChoice(task=s.facts.task, breakdown=parts, clarification=None)
            for s, parts in zip(selection.sources, (*drafts, draft), strict=True)
        )
    )
    req = SplitRequest(mode="IF_NEEDED", max_tasks=3)
    result = simulate_batch(data, selection, req, choice)
    assert result.bundle and len(result.bundle.tasks) == 3
    assert (result.bundle.overload_before, result.bundle.overload_after) == (24, 0)
    assert sum(r.before - r.after for r in result.bundle.loads) == 2
    payload = result.model_dump(mode="json")
    assert parse_comparison(payload, ReassignmentScope(week=1, split=req)) == result
    with pytest.raises(ValueError, match="COMPARISON_SCOPE_MISMATCH"):
        parse_comparison(
            payload, ReassignmentScope(week=1, split=SplitRequest(mode="IF_NEEDED", max_tasks=2))
        )
    payload["bundle"]["loads"][0]["after"] -= 1
    with pytest.raises(ValueError, match="INVALID_JOINT_LOAD"):
        parse_comparison(payload, ReassignmentScope(week=1, split=req))
