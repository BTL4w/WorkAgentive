import pytest
from pydantic import ValidationError

from work_management_ai.agents.planning.decomposition import Breakdown, Part, SplitChoice


def part(name: str, *dependencies: int) -> Part:
    return Part(
        title=name, hours=2, skills=("sql",), deliverable="Check totals", depends_on=dependencies
    )


def test_ordered_parts() -> None:
    result = Breakdown(parts=(part("A"), part("B", 1)))
    assert SplitChoice(breakdown=result, clarification=None).breakdown == result
    for invalid in (
        (part("A"),),
        (part("A"), part("a")),
        (part("A", 2), part("B", 1)),
        (part("A"), part("B", 2)),
    ):
        with pytest.raises(ValidationError):
            Breakdown(parts=invalid)
    with pytest.raises(ValidationError):
        SplitChoice(breakdown=result, clarification="why?")


@pytest.mark.asyncio
@pytest.mark.parametrize("fallback", [False, True])
async def test_planning_can_decline_ambiguous_breakdown(fallback: bool) -> None:
    import json
    from datetime import date
    from unittest.mock import AsyncMock

    from work_management_ai.agents.planning.breakdown import propose_parts
    from work_management_ai.agents.planning.decomposition import SplitFacts, SplitRequest
    from work_management_ai.model_gateway.mock import MockModelGateway
    from work_management_ai.runtime.contracts import AgentBudget

    gateway = MockModelGateway(
        fixtures={
            "planning_agent.en.decompose": {"breakdown": None, "clarification": "What remains?"}
        }
    )
    facts = SplitFacts(
        task="Import",
        description="Finish it",
        criteria=(),
        skills=("sql",),
        due=date(2030, 1, 12),
        total=8,
        remaining=4,
        started=True,
        free_hours=(4,),
    )
    capture = AsyncMock(wraps=gateway)
    result = await propose_parts(
        capture,
        AgentBudget(max_iterations=4, max_tool_calls=2, timeout_seconds=30),
        "en",
        "Split",
        SplitRequest(mode="IF_NEEDED" if fallback else "EXPLICIT"),
        facts,
    )
    assert result.breakdown is None and result.clarification
    payload = json.loads(capture.generate_structured.await_args.args[0].messages[-1].content)
    assert payload["original_request"] == (None if fallback else "Split")
    assert payload["task_data"]["task"] == facts.task
    assert payload["work_state"] == "IN_PROGRESS"


def test_fallback_only_normalizes_the_identical_whole_task_search() -> None:
    from work_management_ai.agents.assignment.reassignment import ReassignmentScope, TeamBalance
    from work_management_ai.agents.planning.decomposition import SplitRequest

    fallback = SplitRequest(mode="IF_NEEDED", redistribute=True)
    scope = ReassignmentScope(week=5, split=fallback, team_balance=TeamBalance())
    assert scope == ReassignmentScope(week=5, split=fallback)
    with pytest.raises(ValidationError):
        ReassignmentScope(week=5, split=fallback, team_balance=TeamBalance(keep_started=True))
    with pytest.raises(ValidationError):
        ReassignmentScope(week=5, split=SplitRequest(mode="EXPLICIT"), team_balance=TeamBalance())
    with pytest.raises(ValidationError):
        ReassignmentScope(week=5, split=fallback, request_review=True)


@pytest.mark.asyncio
async def test_plan_batch_scopes_each_task_in_one_call() -> None:
    import json
    from datetime import date
    from unittest.mock import AsyncMock

    from work_management_ai.agents.planning.breakdown import propose_batch
    from work_management_ai.agents.planning.decomposition import (
        BatchChoice,
        SplitFacts,
        SplitRequest,
        TaskChoice,
    )
    from work_management_ai.model_gateway.mock import MockModelGateway
    from work_management_ai.runtime.contracts import AgentBudget

    facts = SplitFacts(
        task="Audit",
        description="Two reports",
        criteria=(),
        skills=("sql",),
        total=4,
        remaining=4,
        started=False,
        due=date(2030, 1, 10),
        free_hours=(2, 2),
    )
    first = TaskChoice(
        task="Audit", breakdown=Breakdown(parts=(part("A"), part("B", 1))), clarification=None
    )
    second = TaskChoice(task="Test", breakdown=None, clarification="Which tests remain?")
    with pytest.raises(ValidationError):
        BatchChoice(choices=(first, first))
    with pytest.raises(ValidationError):
        SplitRequest(mode="EXPLICIT", max_tasks=2)
    with pytest.raises(ValidationError):
        SplitRequest(mode="IF_NEEDED", max_tasks=4)
    expected = BatchChoice(choices=(first, second))
    capture = AsyncMock(
        wraps=MockModelGateway(
            fixtures={"planning_agent.en.decompose_batch": expected.model_dump(mode="json")}
        )
    )
    result = await propose_batch(
        capture,
        AgentBudget(max_iterations=4, max_tool_calls=2, timeout_seconds=30),
        "en",
        SplitRequest(mode="IF_NEEDED", max_tasks=2),
        (facts, facts.model_copy(update={"task": "Test", "started": True})),
    )
    assert result == expected
    capture.generate_structured.assert_awaited_once()
    payload = json.loads(capture.generate_structured.await_args.args[0].messages[-1].content)
    assert [t["work_state"] for t in payload["tasks"]] == ["NOT_STARTED", "IN_PROGRESS"]
    assert set(payload) == {"tasks", "count_per_task"}
