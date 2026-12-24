"""Pinned text counters. Only 1017 is calibrated (evaluations/t17/T10.md)."""

import hashlib
import json
from collections import OrderedDict
from pathlib import Path
from typing import Any, Never

from jinja2.sandbox import ImmutableSandboxedEnvironment
from tokenizers import Tokenizer

from work_management_ai.runtime.request_budget import MeasurementProfile

MODEL = "deepseek/deepseek-v4.1-flash-1017"
ENDPOINT = "sail-research/fp4"
# T10 calibration applies only to this exact transport and prompt format.
PROVIDER = "openrouter"
POLICY = "native_tool_calling"
EFFORT = "low"
WINDOW = 1_048_576
RESERVED_OUTPUT = 8192
MARGIN = 512
REVISION = "08c8657f02291e11b6f6b63e0e16014f8e748518"


MODEL_1214 = "deepseek/deepseek-v4.1-flash-1214"
_FORMAT = "chat-completions/native-text-v1"
_TOKENIZER = "c90dfa01249db1be4245780a052ede752e1361c612ac6d08e2bdada7d599476b"
FIXED_1017 = MeasurementProfile(
    version="1017-v1",
    provider=PROVIDER,
    model=MODEL,
    endpoint=ENDPOINT,
    revision=REVISION,
    tokenizer_sha256=_TOKENIZER,
    template_sha256="95b7033a693b321ceaefb6f89ad07d1e0cf2b095305711f934a4ac649456739d",
    policy=POLICY,
    effort=EFFORT,
    request_format=_FORMAT,
    window=WINDOW,
    max_output_tokens=None,
    reserved_output=RESERVED_OUTPUT,
    margin=MARGIN,
)
# Official assets, independently verified. No route-wide error or output bound.
AUTO_1214 = MeasurementProfile(
    version="1214-auto-observe-v1",
    provider=PROVIDER,
    model=MODEL_1214,
    endpoint=None,
    revision="1589ebaad349c28fa53ee02584ff0b48c1728522",
    tokenizer_sha256=_TOKENIZER,
    template_sha256="fdcec095c496ddd4f7bf5272d906814a2f59c781a9a5075feefa6eae337b9910",
    policy=POLICY,
    effort=EFFORT,
    request_format=_FORMAT,
    window=1_048_576,
    max_output_tokens=None,
    reserved_output=None,
    margin=None,
)


def _read(path: Path, digest: str) -> str:
    if not path.is_file() or path.stat().st_size > 8 * 1024 * 1024:
        raise ValueError("Missing or oversized tokenizer asset")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("Unexpected DeepSeek asset digest")
    return data.decode("utf-8")


def _to_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False)


def _reject(message: str) -> Never:
    raise ValueError(message)


class DeepSeekCounter:
    """Use only with the pinned low-effort route, no fallbacks or response schema."""

    def __init__(self, directory: Path, profile: MeasurementProfile = FIXED_1017):
        if profile not in (FIXED_1017, AUTO_1214):
            raise ValueError("Unverified tokenizer profile")
        self.profile = profile
        self._counts: OrderedDict[bytes, int] = OrderedDict()
        env = ImmutableSandboxedEnvironment(trim_blocks=True, lstrip_blocks=True)
        env.filters["tojson"] = _to_json
        self.template = env.from_string(
            _read(
                directory / "chat_template.jinja",
                profile.template_sha256,
            )
        )
        self.tokenizer = Tokenizer.from_str(
            _read(
                directory / "tokenizer.json",
                profile.tokenizer_sha256,
            )
        )

    def clear_cache(self) -> None:
        self._counts.clear()

    def count(self, payload: dict[str, Any]) -> int:
        if payload.get("model") != self.profile.model or payload.keys() - {
            "model",
            "messages",
            "tools",
        }:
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
            raise_exception=_reject,
            messages=messages,
            tools=payload.get("tools"),
            add_generation_prompt=True,
            reasoning_effort=self.profile.effort,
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
