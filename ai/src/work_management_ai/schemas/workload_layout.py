"""Untrusted presentation preferences. All data and actions belong to the host."""

from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

type Block = Literal[
    "metrics",
    "bars",
    "table",
    "timeline",
    "comparison",
    "recommendation",
    "pie",
    "donut",
    "line",
    "area",
    "grouped",
    "stacked",
]
type Column = Literal["before", "after", "capacity", "spare"]


class WorkloadLayout(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: Literal["1"] = Field(default="1", description="Layout version.")
    blocks: tuple[Block, ...] = Field(
        min_length=1, max_length=6, description="Unique blocks in reading order."
    )
    columns: tuple[Column, ...] = Field(
        default=(), max_length=4, description="Table only. Unique hour columns in order."
    )
    group_by: Literal["week", "member"] = Field(default="week", description="Primary row grouping.")

    @model_validator(mode="after")
    def coherent(self) -> Self:
        if len(set(self.blocks)) != len(self.blocks) or len(set(self.columns)) != len(self.columns):
            raise ValueError("DUPLICATE_LAYOUT_ITEM")
        if not {"bars", "table", "pie", "donut", "line", "area", "grouped", "stacked"}.intersection(
            self.blocks
        ):
            raise ValueError("LOAD_VIEW_REQUIRED")
        if ("table" in self.blocks) != bool(self.columns):
            raise ValueError("COLUMNS_REQUIRE_TABLE")
        return self

    @classmethod
    def read(cls, raw: object) -> Self | None:
        if raw is None:
            return None
        try:
            return cls.model_validate(raw)
        except ValidationError:
            return None
