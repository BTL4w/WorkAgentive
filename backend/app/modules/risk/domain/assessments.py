"""Typed contextual judgments; no factor points or model-granted authority."""

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from work_management_ai.schemas.risk import (
    RiskFact,
    RiskInputs,
    RiskJudgment,
    RiskObservation,
    validate_risk_judgment,
)

__all__ = [
    "Contract",
    "RiskAssessment",
    "RiskFact",
    "RiskInputs",
    "RiskJudgment",
    "RiskObservation",
    "RiskReviewCommand",
    "RiskReviewEvent",
    "Text",
    "WeeklyRisk",
    "risk_band",
    "validate_risk_judgment",
    "weekly_risk",
]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


Text = Annotated[str, Field(min_length=1, max_length=2000)]


def risk_band(score: Decimal | None) -> Literal["LOW", "MEDIUM", "HIGH"] | None:
    if score is None:
        return None
    if not score.is_finite() or not 0 <= score <= 100:
        raise ValueError("Invalid score")
    return "LOW" if score < 30 else "MEDIUM" if score < 60 else "HIGH"


class RiskAssessment(Contract):
    id: UUID
    task_id: UUID
    task_version: int
    state: Literal["PENDING", "READY", "UNAVAILABLE", "STALE"]
    evaluated_at: datetime
    input_snapshot: RiskInputs | None = None
    judgment: RiskJudgment | None = None
    band: Literal["LOW", "MEDIUM", "HIGH"] | None = None
    limitation: str = ""
    policy_version: Literal["risk.ai.v1"] = "risk.ai.v1"
    model_ref: str | None = None
    prompt_version: Literal["risk-assessment.v1", "risk-assessment.v2"] = "risk-assessment.v1"
    schema_version: Literal["risk-judgment.v1"] = "risk-judgment.v1"

    def with_judgment(self, proposed: RiskJudgment, model_ref: str) -> "RiskAssessment":
        """Bind a candidate to the original job snapshot before deriving state or severity."""
        inputs = self.input_snapshot
        if (
            inputs is None
            or inputs.task_id != self.task_id
            or inputs.task_version != self.task_version
        ):
            raise ValueError("RISK_CONTEXT_MISMATCH")
        judgment = validate_risk_judgment(inputs, proposed)
        return self.model_copy(
            update={
                "judgment": judgment,
                "band": risk_band(judgment.score),
                "state": "READY" if judgment.score is not None else "UNAVAILABLE",
                "limitation": "" if judgment.score is not None else "INSUFFICIENT_CONTEXT",
                "model_ref": model_ref,
            }
        )

    def invalidated(self, *, limited: bool) -> "RiskAssessment":
        """Apply the same freshness policy when finishing a job and reading its result."""
        return self.model_copy(
            update={
                "state": "UNAVAILABLE" if limited else "STALE",
                "judgment": None,
                "band": None,
                "input_snapshot": None if limited else self.input_snapshot,
                "limitation": "RISK_CONTEXT_LIMIT" if limited else "CONTEXT_CHANGED",
            }
        )


class RiskReviewCommand(Contract):
    disposition: Literal["NEEDS_FOLLOWUP", "ACCEPTED_EXPLANATION", "RESOLVED"]
    reason: Text

    @field_validator("reason")
    @classmethod
    def meaningful_reason(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Review reason required")
        return value.strip()


class RiskReviewEvent(RiskReviewCommand):
    id: UUID
    risk_id: UUID
    actor_membership_id: UUID
    at: datetime


class WeeklyRisk(Contract):
    project_week_id: UUID
    state: Literal["READY", "PARTIAL", "UNAVAILABLE"]
    score: Decimal | None
    band: Literal["LOW", "MEDIUM", "HIGH"] | None
    task_count: int
    assessed_count: int
    unavailable_task_ids: tuple[UUID, ...]


def weekly_risk(
    week_id: UUID, tasks: tuple[UUID, ...], results: tuple[RiskAssessment, ...]
) -> WeeklyRisk:
    known = {
        r.task_id: r.judgment.score
        for r in results
        if r.task_id in tasks and r.state == "READY" and r.judgment and r.judgment.score is not None
    }
    score = max(known.values()) if known else None
    missing = tuple(t for t in tasks if t not in known)
    return WeeklyRisk(
        project_week_id=week_id,
        state="UNAVAILABLE" if score is None else "PARTIAL" if missing else "READY",
        score=score,
        band=risk_band(score),
        task_count=len(tasks),
        assessed_count=len(known),
        unavailable_task_ids=missing,
    )
