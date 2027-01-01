"""Public approval data. Only the server can supply the proposed change."""

from datetime import timedelta
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, PositiveInt

REVIEW_TTL = timedelta(minutes=30)


class WeekMoveDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    decision: Literal["APPROVE", "REJECT", "REVISE"]


class WeekMoveCard(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    id: UUID
    project: str
    task: str
    source_week: PositiveInt
    target_week: PositiveInt
    source_before: int
    source_after: int
    source_capacity: int
    target_before: int
    target_after: int
    target_capacity: int
    due: str | None
    expires_at: AwareDatetime
    status: Literal["PENDING", "REJECTED", "REVISE", "EXPIRED", "STALE", "APPLIED"]
    applied_version: PositiveInt | None = None
