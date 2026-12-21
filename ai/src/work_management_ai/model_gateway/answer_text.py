"""Strict compatibility for text-only answer envelopes, never tool arguments."""

import json

from work_management_ai.model_gateway.errors import ModelInvalidOutputError

DSML_MARKER = "<\uff5cDSML\uff5c"


def _unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate answer field")
    return fields


def _decode(text: str) -> dict[str, object]:
    try:
        return json.loads(text, object_pairs_hook=_unique_fields)
    except json.JSONDecodeError as error:
        # Only remove a parser-rejected comma immediately before the outer brace.
        if text[error.pos : error.pos + 1] != "," or text[error.pos + 1 :].strip(" \t\r\n") != "}":
            raise
        return json.loads(text[: error.pos] + "}", object_pairs_hook=_unique_fields)


def answer_markdown(text: str) -> str:
    """Leave Markdown (including fenced JSON examples) intact."""
    if DSML_MARKER in text:
        raise ModelInvalidOutputError("unexpected tool markup", content_error="tool_markup")
    if not text.lstrip().startswith("{"):
        return text
    try:
        data = _decode(text.strip())
        match data:
            case {"answer": str(answer)} | {"text": str(answer)} | {"result": str(answer)} if (
                len(data) == 1
            ):
                pass
            case {"result": str(answer), "confidence": int() | float() as score} if (
                len(data) == 2 and not isinstance(score, bool) and 0 <= score <= 1
            ):
                pass
            case {"type": "answer", "value": str(answer)} if len(data) == 2:
                pass
            case _:
                raise ValueError("unsupported answer envelope")
        if not answer.strip() or answer.lstrip().startswith("{") or "\x00" in answer:
            raise ValueError("invalid answer text")
        answer.encode("utf-8")
    except (ValueError, RecursionError):
        raise ModelInvalidOutputError(
            "invalid answer envelope", content_error="content_shape"
        ) from None
    if DSML_MARKER in answer:
        raise ModelInvalidOutputError("unexpected tool markup", content_error="tool_markup")
    return answer
