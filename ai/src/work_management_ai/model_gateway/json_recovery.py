"""Bounded syntax recovery for model output only. Never repair tool arguments."""

import re
from collections.abc import Iterator

from json_repair import repair_json
from pydantic import BaseModel, ValidationError

# Compare technical JSON tokens, including braces and value types. Even strict
# json-repair may silently discard a duplicate field or complete a cut-off string.
_TOKEN = re.compile(
    r""""(?:[^"\\]|\\.)*+"|'(?:[^'\\]|\\.)*+'|(?P<key>[A-Za-z_]\w*)(?=\s*:)|[A-Za-z_]\w*|[-+0-9.eE]+|\S"""
)


def _tokens(text: str) -> Iterator[str]:
    previous = ""
    for match in _TOKEN.finditer(text):
        token = match.group()
        if token == ",":
            if previous in ("", ",", "[", "{", ":"):
                raise ValueError("unexpected separator")
        elif token.startswith("'"):
            yield '"' + token[1:-1] + '"'
        elif match.lastgroup == "key":
            yield '"' + token + '"'
        else:
            yield token
        previous = token


def repair_object(text: str) -> str:
    """Only accept quote and comma fixes on complete, bounded objects."""
    text = text.strip()
    if len(text) > 65_536 or not text.startswith("{") or not text.endswith("}"):
        raise ValueError("incomplete or oversized object")
    try:
        fixed = repair_json(text, skip_json_loads=True, strict=True, ensure_ascii=False)
        if list(_tokens(text)) == list(_tokens(fixed)):
            return fixed
    except (ValueError, TypeError, IndexError, RecursionError, OverflowError):
        pass
    raise ValueError("unsafe JSON repair")


def validate_json_output[T: BaseModel](schema: type[T], text: str) -> T:
    try:
        return schema.model_validate_json(text)
    except ValidationError as error:
        if not any(
            not issue["loc"] and issue["type"] == "json_invalid"
            for issue in error.errors(include_input=False)
        ):
            raise
        try:
            fixed = repair_object(text)
        except ValueError:
            raise error from None
        return schema.model_validate_json(fixed)
