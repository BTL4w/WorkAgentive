"""Shared evidence and judgment contracts for the Risk worker and assessment agent."""

from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator


class _Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


Text = Annotated[str, Field(min_length=1, max_length=2000)]


class RiskContextLimit(ValueError):
    """The supplied snapshot cannot fit in a single assessment."""


class RiskFact(_Contract):
    id: str
    kind: Literal["TASK", "PROGRESS", "BLOCKER", "DEPENDENCY", "CAPACITY", "WARNING", "BASELINE"]
    values: dict[str, JsonValue]


class RiskInputs(_Contract):
    task_id: UUID
    task_version: int
    facts: tuple[RiskFact, ...] = Field(max_length=100)
    missing: tuple[str, ...] = ()


class RiskObservation(_Contract):
    text: Text
    source_ids: tuple[str, ...] = Field(min_length=1, max_length=20)


# Keep the decimal schema portable for structured output providers.
RiskScore = Annotated[
    Decimal | None,
    Field(
        ge=0,
        le=100,
        allow_inf_nan=False,
        json_schema_extra={
            "anyOf": [
                {
                    "type": "string",
                    "pattern": r"^(?:100(?:\.0+)?|(?:[0-9]|[1-9][0-9])(?:\.[0-9]+)?)$",
                },
                {"type": "null"},
            ]
        },
    ),
]


class RiskJudgment(_Contract):
    score: RiskScore
    rationale: Text
    observations: tuple[RiskObservation, ...] = Field(default=(), max_length=10)
    limitations: tuple[Text, ...] = Field(default=(), max_length=10)
    recommendations: tuple[Text, ...] = Field(default=(), max_length=5)

    @field_validator("rationale")
    @classmethod
    def nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Rationale required")
        return value.strip()


def validate_risk_judgment(inputs: RiskInputs, judgment: RiskJudgment) -> RiskJudgment:
    judgment = RiskJudgment.model_validate(judgment.model_dump())
    sources = {f.id for f in inputs.facts}
    if len(sources) != len(inputs.facts):
        raise ValueError("Duplicate sources")
    if judgment.score is not None and not judgment.observations:
        raise ValueError("Score needs sources")
    if any(not set(o.source_ids).issubset(sources) for o in judgment.observations):
        raise ValueError("Unauthorized sources")
    return judgment
