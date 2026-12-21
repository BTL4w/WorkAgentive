import json
from uuid import uuid4

import pytest

from app.modules.risk.adapters.repository import input_hash
from app.modules.risk.domain.assessments import RiskFact, RiskInputs
from app.scripts.evaluate_risk_replay import load_cases, replay
from work_management_ai.agents.risk.assessment import RiskAssessmentAgent
from work_management_ai.model_gateway.mock import MockModelGateway


def baseline() -> str:
    inputs = RiskInputs(
        task_id=uuid4(),
        task_version=1,
        facts=(RiskFact(id="private-ref", kind="CAPACITY", values={"overload": None}),),
    )
    return json.dumps(
        {"model": "mock", "snapshot": inputs.model_dump(mode="json"), "hash": input_hash(inputs)}
    )


def test_replay_requires_distinct_unchanged_cases_and_same_model() -> None:
    line = baseline()
    with pytest.raises(ValueError):
        load_cases([line, line], "mock")
    with pytest.raises(ValueError):
        load_cases([line], "other")
    with pytest.raises(ValueError):
        load_cases([line.replace("private-ref", "different")], "mock")


@pytest.mark.asyncio
@pytest.mark.parametrize(("score", "band"), [(None, None), ("0", "LOW"), ("60", "HIGH")])
async def test_replay_keeps_abstention_distinct_and_omits_source_data(
    capsys: pytest.CaptureFixture[str], score: str | None, band: str | None
) -> None:
    decision = {
        "score": score,
        "factors": [{"source_id": "private-ref", "relevance": "uncertainty"}],
        "recommendations": [],
    }
    agent = RiskAssessmentAgent(MockModelGateway(fixtures={"risk.assess": decision}))
    await replay(agent, load_cases([baseline()], "mock"))
    output = capsys.readouterr().out
    assert "private-ref" not in output
    rows = [json.loads(line) for line in output.splitlines()]
    assert [row["trial"] for row in rows] == [1, 2, 3]
    assert all(
        row["score"] == score and row["band"] == band and row["capacity_cited"] for row in rows
    )
