from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ReadDependencyGraphInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    task_id: UUID
    direction: Literal["UPSTREAM", "DOWNSTREAM", "BOTH"]
    max_depth: int = Field(default=6, ge=1, le=6)
    limit: int = Field(default=5, ge=1, le=5)
    page: int = Field(default=1, ge=1, le=8)
