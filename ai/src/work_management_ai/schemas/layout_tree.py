"""Presentation tree. Leaves name existing blocks in reading order."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt


class Container(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    type: Literal["column", "row", "grid", "section", "tabs", "collapsible"]
    children: tuple[str | Container, ...] = Field(min_length=1, max_length=8)
    weights: tuple[StrictInt, ...] | None = Field(default=None, exclude_if=lambda v: v is None)
    columns: StrictInt | None = Field(default=None, exclude_if=lambda v: v is None)

    def leaves(self) -> tuple[str, ...]:
        return tuple(
            leaf
            for child in self.children
            for leaf in ((child,) if isinstance(child, str) else child.leaves())
        )
