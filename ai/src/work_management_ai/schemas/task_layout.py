"""Presentation preferences only. A task layout grants no access to records."""

from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator


class TaskLayout(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: Literal["1"] = Field(default="1", description="Layout version.")
    blocks: tuple[Literal["table", "metrics", "bars", "pie", "donut", "line", "area"], ...] = Field(
        min_length=1, max_length=6, description="Unique blocks in reading order, including table."
    )
    columns: tuple[Literal["due_date", "status"], ...] = Field(
        min_length=1, max_length=2, description="Unique columns after the task title."
    )
    group_by: Literal["status"] | None = Field(
        default=None,
        description="Required for bars, pie or donut. Omit otherwise.",
        exclude_if=lambda v: v is None,
    )

    @model_validator(mode="after")
    def coherent(self) -> Self:
        if len(set(self.blocks)) != len(self.blocks) or len(set(self.columns)) != len(self.columns):
            raise ValueError("DUPLICATE_LAYOUT_ITEM")
        if "table" not in self.blocks or bool(
            {"bars", "pie", "donut"}.intersection(self.blocks)
        ) != (self.group_by == "status"):
            raise ValueError("INVALID_TASK_LAYOUT")
        return self

    @classmethod
    def read(cls, raw: object) -> Self | None:
        try:
            return cls.model_validate(raw) if raw is not None else None
        except ValidationError:
            return None
