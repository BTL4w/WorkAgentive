"""T57.3. A 56-hour owner and two qualified teammates with eight free hours each."""

from dataclasses import replace
from uuid import UUID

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
