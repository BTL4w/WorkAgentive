from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ReadProjectDependenciesInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    project_id: UUID
    page: int = Field(default=1, ge=1, le=1000)
