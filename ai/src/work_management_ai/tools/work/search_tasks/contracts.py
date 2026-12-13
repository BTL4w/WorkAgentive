from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class SearchTasksInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)
    project_id: UUID
    title: str = Field(
        min_length=1, max_length=300, description="Literal title or distinctive title fragment."
    )
    assigned_to_me: bool = False
    page: int = Field(default=1, ge=1, le=1000)
