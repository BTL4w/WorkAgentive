"""Hosted structured output for configured model providers."""

import asyncio
import base64
import json
import logging
import math
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from functools import partial
from time import monotonic
from typing import Literal, Protocol, cast, override

from langchain_core.messages import AIMessage
from langchain_openai import ChatOpenAI
from langsmith import tracing_context  # pyright: ignore[reportUnknownVariableType]
from openai import LengthFinishReasonError
from pydantic import BaseModel, SecretStr, ValidationError

from work_management_ai.model_gateway import codex_proxy
from work_management_ai.model_gateway.contracts import (
    ModelUsage,
    ReasoningEffort,
    StructuredModelRequest,
    StructuredModelResponse,
    validate_request,
)
from work_management_ai.model_gateway.errors import (
    ModelInvalidOutputError,
    normalize_model_error,
    output_schema_issues,
)
from work_management_ai.model_gateway.json_recovery import repair_object
from work_management_ai.model_gateway.openrouter import create_openrouter_chat_model

_private_media_call: ContextVar[bool] = ContextVar("model_gateway_private_media", default=False)


class _PrivateMediaLogFilter(logging.Filter):
    """Block SDK request/response dumps only within the current image call."""

    @override
    def filter(self, record: logging.LogRecord) -> bool:
        return not _private_media_call.get()


# These SDK loggers can include full request bodies, response data or exceptions.
# ContextVar scope preserves logging for other concurrent calls and after timeout.
_media_log_filter = _PrivateMediaLogFilter()
for _logger_name in (
    "openai._base_client",
    "openai._response",
    "langchain_openai.chat_models.base",
):
    logging.getLogger(_logger_name).addFilter(_media_log_filter)


@contextmanager
def private_provider_request() -> Generator[None]:
    """Suppress SDK tracing and body/error dumps for a private provider call."""

    token = _private_media_call.set(True)
    try:
        with tracing_context(enabled=False):
            yield
    finally:
        _private_media_call.reset(token)


class _StructuredRunnable(Protocol):
    async def ainvoke(self, messages: object) -> object: ...


class _ChatModel(Protocol):
    def with_structured_output(
        self,
        schema: type[BaseModel],
        *,
        method: str,
        include_raw: bool,
    ) -> _StructuredRunnable: ...


_ChatModelFactory = Callable[..., _ChatModel]


def _reported_cost(value: object) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        cost = float(value)
        if math.isfinite(cost) and cost >= 0:
            return cost
    return None


def _create_chat_model(
    *,
    model_name: str,
    api_key: SecretStr,
    timeout_seconds: float,
    use_responses_api: bool,
    max_output_tokens: int | None = None,
) -> _ChatModel:
    """Create the external LangChain adapter without leaking it into contracts."""

    model = ChatOpenAI(
        model=model_name,
        api_key=api_key,
        timeout=timeout_seconds,
        max_retries=0,
        use_responses_api=use_responses_api,
        max_completion_tokens=max_output_tokens,
    )
    return cast(_ChatModel, model)


class StructuredOutputGateway:
    """Generate and validate typed output through a configured model provider."""

    def __init__(
        self,
        *,
        model_name: str,
        api_key: SecretStr,
        provider: Literal["openai", "openrouter", "codex_proxy"] = "openai",
        codex_proxy_url: str = codex_proxy.DEFAULT_URL,
        openrouter_endpoint: str = "",
        openrouter_reasoning_by_policy: Mapping[str, ReasoningEffort] | None = None,
        chat_model_factory: _ChatModelFactory | None = None,
    ) -> None:
        self._model_name = model_name
        self._api_key = api_key
        self._provider = provider
        self._codex_proxy_url = codex_proxy_url
        self._reasoning_by_policy = dict(openrouter_reasoning_by_policy or {})
        default_factory = (
            partial(
                cast(_ChatModelFactory, create_openrouter_chat_model),
                openrouter_endpoint=openrouter_endpoint,
            )
            if provider == "openrouter"
            else cast(_ChatModelFactory, codex_proxy.create_codex_chat_model)
            if provider == "codex_proxy"
            else _create_chat_model
        )
        self._chat_model_factory: _ChatModelFactory = chat_model_factory or default_factory

    async def generate_structured[StructuredOutputT: BaseModel](
        self,
        request: StructuredModelRequest[StructuredOutputT],
    ) -> StructuredModelResponse[StructuredOutputT]:
        """Invoke the configured model and normalize provider failures."""

        output_cap = validate_request(request)
        has_images = any(message.images for message in request.messages)
        private_request = has_images or self._provider != "openai"
        started = monotonic()
        try:
            generation_options: dict[str, object] = {}
            if output_cap is not None:
                generation_options["max_output_tokens"] = output_cap
            effort = self._reasoning_by_policy.get(request.model_policy or "")
            if self._provider == "openrouter" and effort is not None:
                generation_options["reasoning_effort"] = effort
            async with (
                codex_proxy.proxy_client(self._codex_proxy_url)
                if self._provider == "codex_proxy"
                else nullcontext()
            ) as client:
                if client is not None:
                    generation_options["client"] = client
                chat_model = self._chat_model_factory(
                    model_name=self._model_name,
                    api_key=self._api_key,
                    timeout_seconds=request.timeout_seconds,
                    use_responses_api=self._provider == "openai",
                    **generation_options,
                )
                method = "function_calling"
                messages: list[tuple[str, str | list[dict[str, object]]]] = []
                if self._provider in ("openrouter", "codex_proxy"):
                    method = "json_mode" if request.prefer_json_object else "json_schema"
                    if request.prefer_json_object:
                        schema = json.dumps(
                            request.output_schema.model_json_schema(), separators=(",", ":")
                        )
                        messages.append(
                            (
                                "system",
                                "Return one JSON object conforming to this schema. "
                                "Omit optional fields that are empty or unknown. "
                                "Use concise values and no surrounding prose. JSON schema: "
                                + schema,
                            )
                        )
                structured_model = chat_model.with_structured_output(
                    request.output_schema, method=method, include_raw=True
                )
                for message in request.messages:
                    if not message.images:
                        messages.append((message.role, message.content))
                        continue
                    blocks: list[dict[str, object]] = [{"type": "text", "text": message.content}]
                    blocks.extend(
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:{image.mime_type};base64,"
                                + base64.b64encode(image.data).decode("ascii")
                            },
                        }
                        for image in message.images
                    )
                    messages.append((message.role, blocks))
                # SDK tracing records runnable inputs unless disabled at the boundary.
                # Keep structured safe traces at the Harness, never export image bytes.
                with (
                    tracing_context(enabled=False),
                    private_provider_request() if private_request else nullcontext(),
                ):
                    async with asyncio.timeout(request.timeout_seconds):
                        raw_output = await structured_model.ainvoke(messages)
        except LengthFinishReasonError as error:
            reported = error.completion.usage
            raise ModelInvalidOutputError(
                "model output reached the output token limit",
                usage=ModelUsage(
                    reported.prompt_tokens,
                    reported.completion_tokens,
                    _reported_cost(getattr(reported, "cost", None)),
                )
                if reported is not None
                else None,
            ) from (None if private_request else error)
        except ValidationError as error:
            raise ModelInvalidOutputError(
                "model output failed schema validation",
                schema_issues=output_schema_issues(error, request.output_schema),
            ) from (None if private_request else error)
        except Exception as error:
            raise normalize_model_error(error) from (None if private_request else error)

        usage: ModelUsage | None = None
        parsing_error: object = None
        try:
            if not isinstance(raw_output, Mapping):
                raise ValueError("invalid structured response envelope")
            envelope = cast(Mapping[str, object], raw_output)
            raw_message = envelope.get("raw")
            metadata = getattr(raw_message, "usage_metadata", None)
            if self._provider == "codex_proxy":
                usage = codex_proxy.proxy_usage(self._model_name, raw_message, output_cap, started)
            elif metadata is not None:
                if not isinstance(metadata, Mapping):
                    raise ValueError("invalid usage metadata")
                counts = cast(Mapping[str, object], metadata)
                if (
                    type(counts.get("input_tokens")) is not int
                    or type(counts.get("output_tokens")) is not int
                ):
                    raise ValueError("invalid usage metadata")
                response_metadata: object = getattr(raw_message, "response_metadata", None)
                token_usage = (
                    cast(Mapping[str, object], response_metadata).get("token_usage")
                    if isinstance(response_metadata, Mapping)
                    else None
                )
                cost = (
                    _reported_cost(cast(Mapping[str, object], token_usage).get("cost"))
                    if isinstance(token_usage, Mapping)
                    else None
                )
                usage = ModelUsage(
                    cast(int, counts["input_tokens"]), cast(int, counts["output_tokens"]), cost
                )
            parsing_error = envelope.get("parsing_error")
            if parsing_error is not None or envelope.get("parsed") is None:
                if (
                    method == "function_calling"
                    or not isinstance(raw_message, AIMessage)
                    or not isinstance(raw_message.content, str)
                    or raw_message.response_metadata.get("finish_reason") != "stop"
                    or raw_message.additional_kwargs.get("refusal")
                    or raw_message.tool_calls
                    or raw_message.invalid_tool_calls
                ):
                    raise ValueError("invalid structured response")
                # A valid JSON document rejected by the SDK is not a syntax failure.
                try:
                    json.loads(raw_message.content)
                except json.JSONDecodeError:
                    parsing_error = None
                    parsed = request.output_schema.model_validate_json(
                        repair_object(raw_message.content)
                    )
                else:
                    raise ValueError("invalid structured response")
            else:
                parsed = request.output_schema.model_validate(envelope["parsed"])
        except (TypeError, ValidationError, ValueError, RecursionError) as error:
            raise ModelInvalidOutputError(
                "model output failed schema validation",
                usage=usage,
                schema_issues=output_schema_issues(
                    parsing_error if parsing_error is not None else error, request.output_schema
                ),
            ) from (None if private_request else error)

        return StructuredModelResponse(
            parsed=parsed,
            model_ref=f"{self._provider}:{self._model_name}",
            usage=usage,
        )
