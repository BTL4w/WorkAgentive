from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ReadBlockersInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    task_id: UUID
    status: Literal["ALL", "OPEN", "ACKNOWLEDGED", "RESOLVED"] = "ALL"
    page: int = Field(default=1, ge=1, le=1000)
