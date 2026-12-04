"""Keep the optional live preview outside model requests, budgets and persisted state."""

import json
from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Protocol, cast

from pydantic import BaseModel
from pydantic_core import from_json

MAX_PREVIEW_CHARACTERS = 8_000
MAX_PREVIEW_BLOCKS = 8
_MAX_JSON_BYTES = 128 * 1024


class AnswerPreviewSink(Protocol):
    async def append(self, block_index: int, text: str) -> None: ...
    async def flush(self) -> None: ...
    async def abort(self) -> None: ...
    async def keep_text(self) -> str | None: ...


_PREVIEW = ContextVar[tuple[AnswerPreviewSink, type[BaseModel]] | None](
    "answer_preview", default=None
)


@contextmanager
def answer_preview_scope(sink: AnswerPreviewSink, schema: type[BaseModel]) -> Generator[None]:
    token = _PREVIEW.set((sink, schema))
    try:
        yield
    finally:
        _PREVIEW.reset(token)


def current_answer_preview(schema: type[BaseModel]) -> AnswerPreviewSink | None:
    binding = _PREVIEW.get()
    return binding[0] if binding is not None and binding[1] is schema else None


class _ObjectKeys:
    """Track keys incrementally, including in objects whose values are still open."""

    def __init__(self) -> None:
        self._containers: list[set[str] | None] = []
        self._expect_key = False
        self._quoted = False
        self._escaped = False
        self._key: list[str] | None = None

    def feed(self, chunk: str) -> None:
        for char in chunk:
            if self._quoted:
                if char == '"' and not self._escaped:
                    self._quoted = False
                    if self._key is not None:
                        keys = self._containers[-1]
                        assert keys is not None
                        key = cast(str, json.loads('"' + "".join(self._key) + '"'))
                        if key in keys:
                            raise ValueError("ambiguous preview JSON")
                        keys.add(key)
                        self._key = None
                elif self._key is not None:
                    self._key.append(char)
                self._escaped = char == "\\" and not self._escaped
            elif char == '"':
                self._quoted = True
                self._key = [] if self._expect_key else None
                self._expect_key = False
            elif char in "{[":
                self._expect_key = char == "{"
                self._containers.append(set() if self._expect_key else None)
            elif char in "}]":
                if not self._containers:
                    raise ValueError("unexpected preview JSON terminator")
                self._containers.pop()
                self._expect_key = False
            elif char == ",":
                self._expect_key = bool(self._containers) and self._containers[-1] is not None


class AnswerTextExtractor:
    """Extract only increasing prefixes of schema-ordered text from bounded JSON."""

    def __init__(self) -> None:
        self._json = bytearray()
        self._keys = _ObjectKeys()
        self._sent: dict[int, str] = {}
        self._characters = 0

    def feed(self, chunk: str) -> tuple[tuple[int, str], ...]:
        self._json.extend(chunk.encode("utf-8"))
        if len(self._json) > _MAX_JSON_BYTES:
            raise ValueError("preview JSON exceeds size limit")
        self._keys.feed(chunk)
        if not self._json.strip():
            return ()
        # Use the same JSON parser as Pydantic validation. Incomplete escape
        # sequences and half surrogate pairs are withheld by trailing-strings mode.
        parsed: object = from_json(
            self._json, allow_partial="trailing-strings", allow_inf_nan=False
        )
        if not isinstance(parsed, dict):
            raise ValueError("preview JSON must be an object")
        root = cast(dict[str, object], parsed)
        blocks = root.get("blocks")
        if blocks is None:
            return ()
        keys = list(root)
        if "outcome" not in root or keys.index("outcome") > keys.index("blocks"):
            raise ValueError("outcome must precede preview blocks")
        if root["outcome"] != "ANSWER":
            if self._sent:
                raise ValueError("preview outcome changed")
            return ()
        if not isinstance(blocks, list):
            raise ValueError("preview blocks must be an array")
        items = cast(list[object], blocks)
        if len(items) > MAX_PREVIEW_BLOCKS:
            raise ValueError("invalid preview block count")

        updates: list[tuple[int, str]] = []
        for index, item in enumerate(items):
            if not isinstance(item, dict):
                raise ValueError("invalid preview block")
            block = cast(dict[str, object], item)
            if "text" not in block:
                continue
            keys = list(block)
            if "kind" not in block or keys.index("kind") > keys.index("text"):
                raise ValueError("block kind must precede preview text")
            text = block["text"]
            already = self._sent.get(index, "")
            if block["kind"] != "text" or not isinstance(text, str):
                if already:
                    raise ValueError("preview text block changed")
                continue
            if not text.startswith(already):
                raise ValueError("preview text prefix changed")
            suffix = text[len(already) :]
            if not suffix:
                continue
            self._characters += len(suffix)
            if self._characters > MAX_PREVIEW_CHARACTERS:
                raise ValueError("preview exceeds output limit")
            self._sent[index] = text
            updates.append((index, suffix))
        return tuple(updates)
