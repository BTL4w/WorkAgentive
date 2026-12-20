"""Select a page of recent, revalidated observations in one authorized Work scope."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class RecallEvidenceInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    scope_type: Literal["PROJECT", "TASK"] = Field(description="Kind of observed scope.")
    scope_id: UUID = Field(description="Observed project or task UUID from this investigation.")
    resource_type: Literal["TASK", "BLOCKER", "DEPENDENCY"] = Field(
        description="Which prior observations to recover. Links include their observed tasks."
    )
    page: int = Field(default=1, ge=1, le=32, description="One-based page for identical filters.")
