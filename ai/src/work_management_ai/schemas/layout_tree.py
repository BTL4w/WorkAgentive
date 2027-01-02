"""Presentation tree. Leaves name existing blocks in reading order."""

from __future__ import annotations

from typing import Literal, TypeGuard, cast

from pydantic import BaseModel, ConfigDict, Field, StrictInt


class Container(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    type: Literal["column", "row", "grid", "section", "tabs", "collapsible"] = Field(
        description="Group presentation blocks."
    )
    children: tuple[str | Container, ...] = Field(
        min_length=1, max_length=8, description="Block names or nested containers in reading order."
    )
    weights: tuple[StrictInt, ...] | None = Field(
        description="Row only. One weight per child, 1-3.",
        default=None,
        exclude_if=lambda v: v is None,
    )
    columns: StrictInt | None = Field(
        description="Grid only. Required column count, 1-3.",
        default=None,
        exclude_if=lambda v: v is None,
    )

    def leaves(self) -> tuple[str, ...]:
        return tuple(
            leaf
            for child in self.children
            for leaf in ((child,) if isinstance(child, str) else child.leaves())
        )


def _sequence(value: object) -> TypeGuard[list[object] | tuple[object, ...]]:
    return isinstance(value, (list, tuple))


def bounded_tree(raw: object) -> object:
    """Bound traversal before recursive parsing. Depth includes leaves."""
    pending = [(raw, 1, False)]
    remaining = 20
    while pending:
        node, depth, hidden = pending.pop()
        remaining -= 1
        if depth > 4 or remaining < 0:
            raise ValueError("LAYOUT_BUDGET")
        if hidden and node in ("comparison", "recommendation"):
            raise ValueError("HIDDEN_PLAN_CONTROL")
        if not isinstance(node, dict):
            continue
        node = cast(dict[str, object], node)
        children = node.get("children")
        if not _sequence(children) or len(children) > remaining:
            raise ValueError("LAYOUT_CHILDREN")
        kind = node.get("type")
        if (kind == "row" and len(children) > 3) or (kind == "tabs" and len(children) > 5):
            raise ValueError("LAYOUT_WIDTH")
        hidden = hidden or kind in ("tabs", "collapsible")
        if "weights" in node:
            weights = node["weights"]
            if (
                kind != "row"
                or not _sequence(weights)
                or len(weights) != len(children)
                or any(type(w) is not int or not 1 <= w <= 3 for w in weights)
            ):
                raise ValueError("LAYOUT_WEIGHTS")
        if kind == "grid":
            if node.get("columns") not in (1, 2, 3):
                raise ValueError("LAYOUT_GRID")
        elif "columns" in node:
            raise ValueError("LAYOUT_COLUMNS")
        pending.extend((child, depth + 1, hidden) for child in children)
    return raw
