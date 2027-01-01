"""T55 regression fixtures. All members have independently verified skills."""

from dataclasses import replace
from uuid import uuid4

import pytest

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


def test_conserve_confirmed_remainder_and_requirements() -> None:
    from datetime import date

    from app.modules.people_capacity.application.decomposition import validate_parts
    from work_management_ai.agents.planning.decomposition import (
        Breakdown,
        Part,
        SplitFacts,
        SplitRequest,
    )

    facts = SplitFacts(
        task="Load",
        description="Import",
        criteria=(),
        skills=("sql",),
        due=date(2030, 1, 11),
        total=14,
        remaining=8,
        started=True,
        free_hours=(4, 4),
    )
    request = SplitRequest(mode="EXPLICIT", count=2)
    first = Part(title="Extract", deliverable="Rows", skills=("sql",), hours=4, depends_on=())
    second = first.model_copy(update={"title": "Check"})

    def validate(**updates: object) -> str | None:
        return validate_parts(
            facts, request, Breakdown(parts=(first, second.model_copy(update=updates)))
        )

    assert validate() is None
    assert validate(hours=10) == "EFFORT_MISMATCH"
    assert validate(skills=("java",)) == "SKILL_REQUIREMENTS_CHANGED"
    assert validate(title="Load") == "DUPLICATE_TASK_TITLE"


def test_split_relieves_overload_with_no_single_recipient() -> None:
    from app.modules.people_capacity.application.decomposition import Source, simulate_split
    from work_management_ai.agents.planning.decomposition import (
        Breakdown,
        Part,
        SplitFacts,
        SplitRequest,
    )

    data = constrained()
    task = data.workload.tasks[0]
    assert task.due
    source = Source(
        task,
        SplitFacts(
            task=task.title,
            description="Import",
            criteria=(),
            skills=("sql",),
            due=task.due,
            total=14,
            remaining=14,
            started=False,
            free_hours=(6, 6, 6),
        ),
        "a" * 64,
    )
    draft = Breakdown(
        parts=tuple(
            Part(title=name, deliverable=name, skills=("sql",), hours=h, depends_on=())
            for name, h in (("Extract", 6), ("Clean", 4), ("Check", 4))
        )
    )
    request = SplitRequest(mode="EXPLICIT", redistribute=True)
    result = simulate_split(data, source, request, draft, True)
    assert result.review and result.option
    assert len(set(result.option.owners)) == 3
    assert all(r.after <= r.capacity for r in result.option.loads)
    assert sum(r.after - r.before for r in result.option.loads) == 0
    preview = simulate_split(data, source, request, draft, False)
    assert not preview.review and result.observation() == preview.observation()
    assert str(task.id) not in str(preview.observation())
    assert (
        simulate_split(data, source, SplitRequest(mode="EXPLICIT"), draft, True).blocker
        == "INSUFFICIENT_CAPACITY"
    )
    unskilled = replace(data, team=tuple(replace(m, skills=()) for m in data.team))
    assert simulate_split(unskilled, source, request, draft, True).blocker == "NO_VERIFIED_ASSIGNEE"


@pytest.mark.asyncio
async def test_split_requires_known_load_deadline_and_dependencies() -> None:
    from datetime import timedelta

    from sqlalchemy.ext.asyncio import AsyncSession

    from app.modules.people_capacity.application.decomposition import source_for_split
    from app.modules.people_capacity.domain.workload_simulation import RelatedTask
    from work_management_ai.agents.planning.decomposition import SplitRequest

    data = constrained()
    w = data.workload
    task = w.tasks[0]
    assert task.due
    request = SplitRequest(mode="EXPLICIT")
    link = RelatedTask(task.id, uuid4(), True, None, None, None)
    unknown = replace(w.weeks[-1], capacity=None)
    async with AsyncSession() as db:

        async def blocked(snapshot: TransferSnapshot, reason: str) -> None:
            assert await source_for_split(db, uuid4(), snapshot, task.title, request) == reason

        await blocked(
            replace(data, today=task.due + timedelta(days=1)), "DEADLINE_UNVERIFIED_OR_PAST"
        )
        await blocked(
            replace(data, workload=replace(w, weeks=(*w.weeks[:-1], unknown))),
            "INCOMPLETE_TEAM_LOAD",
        )
        for edge in (link, replace(link, is_predecessor=False)):
            await blocked(
                replace(data, workload=replace(w, links=(edge,))), "DEPENDENCY_CONFLICT_OR_UNKNOWN"
            )
