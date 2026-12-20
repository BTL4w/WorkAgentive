from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ReadProjectBlockersInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    project_id: UUID
    page: int = Field(default=1, ge=1, le=1000)
    status: Literal["ALL", "OPEN", "ACKNOWLEDGED", "RESOLVED"] = "ALL"
