"""Offline T6b calibration for the demo's text-only native root. No provider calls."""

import hashlib
import json
from collections import OrderedDict
from pathlib import Path
from typing import Any, Never

from jinja2.sandbox import ImmutableSandboxedEnvironment
from tokenizers import Tokenizer

MODEL = "deepseek/deepseek-v4.1-flash-1017"
ENDPOINT = "sail-research/fp4"
REVISION = "08c8657f02291e11b6f6b63e0e16014f8e748518"


def _read(path: Path, digest: str) -> str:
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("Unexpected DeepSeek asset digest")
    return data.decode("utf-8")


def _reject(message: str) -> Never:
    raise ValueError(message)


class DeepSeekCounter:
    """Use only with the pinned low-effort route, no fallbacks or response schema."""

    def __init__(self, directory: Path):
        self._counts: OrderedDict[bytes, int] = OrderedDict()
        env = ImmutableSandboxedEnvironment(trim_blocks=True, lstrip_blocks=True)
        env.globals["raise_exception"] = _reject
        env.filters["tojson"] = lambda value: json.dumps(value, ensure_ascii=False)
        self.template = env.from_string(
            _read(
                directory / "chat_template.jinja",
                "95b7033a693b321ceaefb6f89ad07d1e0cf2b095305711f934a4ac649456739d",
            )
        )
        self.tokenizer = Tokenizer.from_str(
            _read(
                directory / "tokenizer.json",
                "c90dfa01249db1be4245780a052ede752e1361c612ac6d08e2bdada7d599476b",
            )
        )

    def clear_cache(self) -> None:
        self._counts.clear()

    def count(self, payload: dict[str, Any]) -> int:
        if payload.get("model") != MODEL or payload.keys() - {"model", "messages", "tools"}:
            raise ValueError("Unsupported payload")
        # The reference template takes mappings. The SDK sends JSON strings.
        messages = json.loads(json.dumps(payload["messages"]))
        for message in messages:
            if message["role"] not in ("user", "assistant", "tool", "system"):
                raise ValueError("Unsupported role")
            if message.get("content") is not None and not isinstance(message["content"], str):
                raise ValueError("Only text is calibrated")
            for call in message.get("tool_calls", []):
                function = call["function"]
                arguments = json.loads(function["arguments"])
                if not isinstance(arguments, dict):
                    raise ValueError("Expected an argument object")
                function["arguments"] = arguments
        rendered = self.template.render(
            messages=messages,
            tools=payload.get("tools"),
            add_generation_prompt=True,
            reasoning_effort="low",
        )
        # Each instance owns one verified template/tokenizer pair. Keep no prompt text.
        digest = hashlib.sha256(rendered.encode()).digest()
        if digest in self._counts:
            self._counts.move_to_end(digest)
            return self._counts[digest]
        count = len(self.tokenizer.encode(rendered, add_special_tokens=False).ids)
        self._counts[digest] = count
        if len(self._counts) > 256:
            self._counts.popitem(last=False)
        return count
