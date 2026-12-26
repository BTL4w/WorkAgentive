"""Current-context read and exact fingerprint revalidation."""

from typing import Literal
from uuid import UUID

from pydantic import Field, RootModel, ValidationInfo, field_validator

from work_management_ai.agents.risk.contracts import Contract, RiskExplanationInput


class RiskToolInput(Contract):
    task_reference: str = Field(min_length=1, max_length=300)
    expected_fingerprint: str | None = None

    @field_validator("expected_fingerprint", mode="before")
    @classmethod
    def normalize_missing_fingerprint(cls, value: object) -> object:
        return None if value == "null" else value


class RiskToolOutput(RiskExplanationInput):
    pass


MAX_RISK_BATCH = 20


class RiskScoreBatchInput(Contract):
    task_ids: tuple[UUID, ...] = Field(min_length=2, max_length=MAX_RISK_BATCH)

    @field_validator("task_ids")
    @classmethod
    def distinct(cls, ids: tuple[UUID, ...]) -> tuple[UUID, ...]:
        if len(set(ids)) != len(ids):
            raise ValueError("DUPLICATE_RISK_TARGET")
        return ids


class RiskScore(Contract):
    task_id: UUID
    task_version: int = Field(ge=1)
    fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")
    state: Literal["READY", "PENDING", "STALE", "UNAVAILABLE"]
    scope: Literal["MANAGER", "OWN_WORK"]
    score: str | None
    limitations: tuple[str, ...]

    @field_validator("score")
    @classmethod
    def visible_score(cls, value: str | None, info: ValidationInfo) -> str | None:
        if info.data.get("state") == "READY" and info.data.get("scope") == "MANAGER":
            return value
        return None


class RiskScoreBatchOutput(Contract):
    scores: tuple[RiskScore, ...] = Field(min_length=2, max_length=MAX_RISK_BATCH)


class RiskReadInput(RootModel[RiskToolInput | RiskScoreBatchInput]):
    """The runtime may group scoped reads. Model calls still use RiskToolInput."""


class RiskReadOutput(RootModel[RiskToolOutput | RiskScoreBatchOutput]):
    """One full assessment or compact score rows in request order."""
