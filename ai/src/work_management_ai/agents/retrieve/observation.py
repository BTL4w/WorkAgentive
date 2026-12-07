"""Bound model history by keeping evidence text in complete excerpts or passages."""

import json

from work_management_ai.model_gateway.tool_contracts import ToolItem
from work_management_ai.runtime.contracts import JsonValue


def _sources(item: ToolItem) -> tuple[dict[str, JsonValue], ...]:
    content = item.content
    if not isinstance(content, dict) or not isinstance(
        sources := content.get("untrusted_data"), list
    ):
        return ()
    return tuple(source for source in sources if isinstance(source, dict))


def _evidence_priority(item: ToolItem) -> int:
    return max(
        (
            2 if source.get("passages") else int(bool(source.get("highlight")))
            for source in _sources(item)
        ),
        default=0,
    )


def has_page_passages(history: tuple[ToolItem, ...]) -> bool:
    return any(_evidence_priority(item) == 2 for item in history)


def evidence_within_budget(history: tuple[ToolItem, ...], text_budget: int) -> tuple[ToolItem, ...]:
    """Fit page passages first and preserve the order of calls and observations."""
    items = list(history)
    ranked = sorted(
        enumerate(history), key=lambda entry: (-_evidence_priority(entry[1]), -entry[0])
    )
    for index, item in ranked:
        sources = _sources(item)
        if not sources:
            continue
        content = item.content
        assert isinstance(content, dict)
        selected: list[JsonValue] = []
        for source in sources:
            view = dict(source)
            shorter = view.pop("fallback_highlight", None)
            if isinstance(highlight := view.pop("highlight", None), str):
                cost = _value_cost(highlight, "highlight")
                if cost <= text_budget:
                    text_budget -= cost
                    view["highlight"] = highlight
                else:
                    view["content_omitted"] = True
                    if isinstance(shorter, str):
                        cost = _value_cost(shorter, "highlight")
                        if cost <= text_budget:
                            text_budget -= cost
                            view["highlight"] = shorter
            elif isinstance(passages := view.pop("passages", None), list):
                kept: list[tuple[int, dict[str, JsonValue]]] = []
                # Internally passages are stored by rank. The model sees source order.
                for passage in passages:
                    assert isinstance(passage, dict)
                    start = passage["start"]
                    assert isinstance(start, int)
                    cost = _value_cost(passage, "passages")
                    if cost <= text_budget:
                        text_budget -= cost
                        kept.append((start, passage))
                if kept:
                    view["passages"] = list[JsonValue](
                        passage for _, passage in sorted(kept, key=lambda entry: entry[0])
                    )
                if len(kept) < len(passages):
                    view["content_omitted"] = True
            selected.append(view)
        items[index] = item.model_copy(update={"content": {**content, "untrusted_data": selected}})
    return tuple(items)


def _value_cost(value: JsonValue, field: str) -> int:
    # Include the field name and delimiters; charging these per passage also
    # covers the array wrapper and separators when several passages fit.
    return len(json.dumps({field: value}, ensure_ascii=False, separators=(",", ":")).encode())
