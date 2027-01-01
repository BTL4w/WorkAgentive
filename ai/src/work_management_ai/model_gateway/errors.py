"""Normalized Model Gateway failures."""

from __future__ import annotations

from functools import lru_cache
from typing import TYPE_CHECKING, Literal, cast

from pydantic import BaseModel, ValidationError

if TYPE_CHECKING:
    from work_management_ai.model_gateway.contracts import ModelUsage


class ModelGatewayError(RuntimeError):
    """Base class for failures exposed through the gateway contract."""


class ModelTimeoutError(ModelGatewayError):
    """The provider did not finish within the configured timeout."""


class ModelUnavailableError(ModelGatewayError):
    """The selected provider or deterministic fixture is unavailable."""

    def __init__(self, message: str, *, usage: ModelUsage | None = None) -> None:
        super().__init__(message)
        self.usage = usage


class ModelRequestRejectedError(ModelUnavailableError):
    """A non-transient provider rejection. Do not replay the same request."""


class ModelContextOverflowError(ModelRequestRejectedError):
    """The provider explicitly rejected the prompt for exceeding its context window."""


class ModelEmptyResponseError(ModelUnavailableError):
    """The provider stopped without generating a decision or spending output tokens."""


class ModelRateLimitError(ModelGatewayError):
    """The provider rejected the request because of a rate limit."""


type NativeFailureReason = Literal[
    "missing_final_call",
    "final_arguments",
    "final_schema",
    "invalid_json",
    "malformed_tool_call",
    "output_limit",
    "content_filter",
    "refusal",
    "empty_visible_answer",
    "unexpected_finish",
    "finish_mismatch",
]


class ModelInvalidOutputError(ModelGatewayError):
    """The provider response did not match the requested output schema."""

    def __init__(
        self,
        message: str,
        *,
        usage: ModelUsage | None = None,
        reason: NativeFailureReason | None = None,
        content_error: Literal["content_shape", "tool_markup"] | None = None,
        schema_issues: tuple[tuple[str, str], ...] = (),
    ) -> None:
        super().__init__(message)
        self.usage = usage
        self.reason = reason
        self.content_error = content_error
        self.schema_issues = schema_issues
        self.model_changed = False


@lru_cache(maxsize=64)
def _schema_field_names(schema: type[BaseModel]) -> frozenset[str]:
    names: set[str] = set()

    def walk(value: object) -> None:
        if isinstance(value, dict):
            node = cast(dict[str, object], value)
            if isinstance(properties := node.get("properties"), dict):
                names.update(cast(dict[str, object], properties))
            for child in node.values():
                walk(child)
        elif isinstance(value, list):
            for child in cast(list[object], value):
                walk(child)

    walk(schema.model_json_schema())
    return frozenset(names)


def output_schema_issues(error: object, schema: type[BaseModel]) -> tuple[tuple[str, str], ...]:
    """Extract validation locations and rule codes without model values or errors."""
    if isinstance(error, Exception) and isinstance(error.__cause__, ValidationError):
        error = error.__cause__
    if not isinstance(error, ValidationError):
        return ()
    names = _schema_field_names(schema)
    issues: list[tuple[str, str]] = []
    for issue in error.errors(include_input=False, include_context=False, include_url=False)[:12]:
        path = ""
        for index, part in enumerate(issue["loc"]):
            if isinstance(part, int):
                path += f"[{part}]"
                continue
            extra = issue["type"] == "extra_forbidden" and index == len(issue["loc"]) - 1
            key = index + 1 < len(issue["loc"]) and issue["loc"][index + 1] == "[key]"
            name = part if not extra and not key and part in names else "?"
            path = f"{path}.{name}" if path else name
        issues.append((path or "$", issue["type"]))
    return tuple(issues)


class ModelInvalidInputError(ModelGatewayError):
    """The request violates a deterministic input or output budget."""


def normalize_model_error(error: Exception) -> ModelGatewayError:
    """Map provider-shaped exceptions to stable project-owned failures."""

    if isinstance(error, ModelGatewayError):
        return error
    if isinstance(error, TimeoutError):
        return ModelTimeoutError("model request timed out")
    if getattr(error, "status_code", None) == 429:
        return ModelRateLimitError("model provider rate limit exceeded")
    return ModelUnavailableError("model provider unavailable")
