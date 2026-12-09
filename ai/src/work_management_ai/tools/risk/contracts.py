"""Current-context read and exact fingerprint revalidation."""

from pydantic import Field, field_validator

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
