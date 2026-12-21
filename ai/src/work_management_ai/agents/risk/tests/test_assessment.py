"""Assessment decisions never get to supply their own facts or persist a score."""

from decimal import Decimal
from uuid import uuid4

import pytest

from work_management_ai.agents.risk.assessment import RiskAssessmentAgent
from work_management_ai.model_gateway.errors import ModelInvalidOutputError
from work_management_ai.model_gateway.mock import MockModelGateway
from work_management_ai.schemas.risk import RiskContextLimit, RiskFact, RiskInputs


def capacity(available: str | None = "40", known: str = "0", unknown: int = 2) -> RiskInputs:
    return RiskInputs(
        task_id=uuid4(),
        task_version=1,
        facts=(
            RiskFact(
                id="capacity:1",
                kind="CAPACITY",
                values={
                    "available_hours": available,
                    "known_remaining_hours": known,
                    "unknown_tasks": unknown,
                    "overload": None,
                },
            ),
        ),
        missing=("CAPACITY",) if unknown or available is None else (),
    )


def agent(*sources: str, score: str | None = "78", locale: str = "vi") -> RiskAssessmentAgent:
    decision = {
        "score": score,
        "factors": [{"source_id": key, "relevance": "uncertainty"} for key in sources],
        "recommendations": [],
    }
    return RiskAssessmentAgent(MockModelGateway(fixtures={"risk.assess": decision}), locale)


@pytest.mark.asyncio
async def test_sao_mai_capacity_and_workload_are_not_interchangeable() -> None:
    result, _ = await agent("capacity:1").assess(capacity())
    assert result.score == Decimal("78")
    (observation,) = result.observations
    assert observation.source_ids == ("capacity:1",)
    assert "Giờ khả dụng 40" in observation.text
    assert "Giờ công còn lại đã biết 0" in observation.text
    assert "chưa rõ khối lượng 2" in observation.text
    assert "Quá tải chưa rõ" in observation.text
    assert result.limitations


@pytest.mark.asyncio
@pytest.mark.parametrize(("available", "expected"), [(None, "unknown"), ("0", "0")])
async def test_unknown_and_zero_capacity(available: str | None, expected: str) -> None:
    result, _ = await agent("capacity:1", locale="en").assess(capacity(available, "8"))
    assert f"Available hours {expected}." in result.observations[0].text
    assert "Known remaining hours 8." in result.observations[0].text


@pytest.mark.asyncio
@pytest.mark.parametrize("sources", [(), ("foreign",), ("capacity:1", "capacity:1")])
async def test_reject_unverified_score(sources: tuple[str, ...]) -> None:
    with pytest.raises(ValueError):
        await agent(*sources).assess(capacity())


@pytest.mark.asyncio
async def test_abstention_preserves_null_and_no_synthetic_score() -> None:
    result, _ = await agent(score=None).assess(capacity())
    assert result.score is None and not result.observations


@pytest.mark.asyncio
async def test_provider_cannot_forge_the_observation_or_band() -> None:
    gateway = MockModelGateway(
        fixtures={
            "risk.assess": {
                "score": "0",
                "band": "LOW",
                "rationale": "Zero available hours",
                "factors": [{"source_id": "capacity:1", "relevance": "concern"}],
                "recommendations": [],
            }
        }
    )
    with pytest.raises(ModelInvalidOutputError):
        await RiskAssessmentAgent(gateway).assess(capacity())


@pytest.mark.asyncio
async def test_input_byte_limit_precedes_provider_dispatch() -> None:
    inputs = capacity().model_copy(
        update={"facts": (RiskFact(id="b", kind="BLOCKER", values={"text": "ệ" * 4200}),)}
    )
    with pytest.raises(RiskContextLimit):
        await RiskAssessmentAgent(MockModelGateway(fixtures={})).assess(inputs)


def test_explanation_rejects_ambiguous_observation_ids() -> None:
    from work_management_ai.agents.risk.contracts import (
        RiskExplanationInput,
        RiskExplanationSelection,
    )
    from work_management_ai.agents.risk.evaluators.grounding import ground_explanation
    from work_management_ai.agents.risk.tests.test_harness import Tools

    context = RiskExplanationInput.model_validate(Tools().snapshot)
    repeated = context.model_copy(update={"observations": context.observations * 2})
    selection = RiskExplanationSelection(
        observation_explanations=(), limitations=(), recommendations=(), replan_requested=False
    )
    with pytest.raises(ValueError, match="DUPLICATE_OBSERVATIONS"):
        ground_explanation(repeated, selection)
