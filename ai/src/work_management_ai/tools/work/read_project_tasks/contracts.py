"""Bounded Project Task reads through the Work application."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from work_management_ai.agents.work_intelligence.contracts import EvidenceItem


class ReadProjectTasksInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    project_id: UUID
    page: int = Field(default=1, ge=1, le=1000)
    limit: int = Field(default=10, ge=1, le=20)
    assigned_to_me: bool = False


class ReadProjectTasksOutput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    resolution: Literal["UNIQUE", "NOT_FOUND"]
    evidence: tuple[EvidenceItem, ...] = Field(max_length=20)
    next_page: int | None = Field(default=None, ge=2, le=1000)
