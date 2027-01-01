"""Immutable preview produced from one verified workload snapshot."""

from datetime import date
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, model_validator


class WeekMovePlan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    project_id: UUID
    project_version: PositiveInt
    project_name: str
    task_id: UUID
    task_version: PositiveInt
    task_title: str
    source_id: UUID
    target_id: UUID
    source_week: PositiveInt
    target_week: PositiveInt
    start: date
    end: date
    due: date | None
    hours: PositiveInt
    source_before: int = Field(ge=0)
    target_before: int = Field(ge=0)
    source_capacity: int = Field(ge=0)
    target_capacity: int = Field(ge=0)
    baseline_fingerprint: str = Field(pattern="^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def validate_move(self) -> "WeekMovePlan":
        if (
            self.source_id == self.target_id
            or self.source_week == self.target_week
            or self.hours > self.source_before
            or self.start > self.end
            or (self.due is not None and not self.start <= self.due <= self.end)
        ):
            raise ValueError("INVALID_WEEK_MOVE_PLAN")
        return self
