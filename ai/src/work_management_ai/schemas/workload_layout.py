"""Untrusted presentation preferences. All data and actions belong to the host."""

from typing import Annotated, Literal, Self

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, ValidationError, model_validator

from .layout_tree import Container, bounded_tree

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


CURRENT_BLOCKS: frozenset[str] = frozenset(
    {"metrics", "bars", "table", "pie", "donut", "grouped", "stacked"}
)


class WorkloadLayout(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    root: Annotated[Container, BeforeValidator(bounded_tree)] | None = Field(
        description="Version 2 only. Leaves must match blocks.",
        default=None,
        exclude_if=lambda v: v is None,
    )
    version: Literal["1", "2"] = Field(default="1", description="Layout version.")
    blocks: tuple[Block, ...] = Field(
        min_length=1, max_length=8, description="Unique blocks in reading order."
    )
    columns: tuple[Column, ...] = Field(
        default=(), max_length=4, description="Table only. Unique hour columns in order."
    )
    group_by: Literal["week", "member"] = Field(default="week", description="Primary row grouping.")

    @model_validator(mode="after")
    def coherent(self) -> Self:
        if self.version == "1":
            if self.root or len(self.blocks) > 6:
                raise ValueError("INVALID_V1_LAYOUT")
        elif not self.root or self.root.leaves() != self.blocks:
            raise ValueError("INVALID_LAYOUT_ORDER")
        if len(set(self.blocks)) != len(self.blocks) or len(set(self.columns)) != len(self.columns):
            raise ValueError("DUPLICATE_LAYOUT_ITEM")
        if not {"bars", "table", "pie", "donut", "line", "area", "grouped", "stacked"}.intersection(
            self.blocks
        ):
            raise ValueError("LOAD_VIEW_REQUIRED")
        if ("table" in self.blocks) != bool(self.columns):
            raise ValueError("COLUMNS_REQUIRE_TABLE")
        return self

    def supports_current(self) -> bool:
        return set(self.blocks) <= CURRENT_BLOCKS

    @classmethod
    def read(cls, raw: object) -> Self | None:
        if raw is None:
            return None
        try:
            return cls.model_validate(raw)
        except ValidationError:
            return None
