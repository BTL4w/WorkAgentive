"""Public chat limits, independent of provider token budgets."""

import json
from collections.abc import Iterable, Mapping

MAX_ASSISTANT_TEXT = 20_000
MAX_PUBLIC_PAYLOAD_BYTES = 64 * 1024


def message_text_size(blocks: Iterable[Mapping[str, object]]) -> int:
    return sum(len(str(block.get("text", ""))) for block in blocks if block.get("kind") == "text")


def public_payload_bytes(value: object) -> int:
    return len(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8"))
