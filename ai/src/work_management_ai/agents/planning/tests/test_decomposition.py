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
