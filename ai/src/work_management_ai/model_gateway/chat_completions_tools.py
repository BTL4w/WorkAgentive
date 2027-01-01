"""Stateless hosted native tool steps, isolated from the structured v1 gateway."""

import asyncio
import json
import logging
from collections.abc import AsyncGenerator, Callable, Mapping
from contextlib import aclosing, nullcontext
from copy import deepcopy
from functools import partial
from pathlib import Path
from time import monotonic
from typing import Literal, LiteralString, Protocol, TypedDict, cast
from uuid import uuid4

from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    BaseMessage,
    ChatMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.messages import ToolCall as NativeToolCall
from langchain_openai import ChatOpenAI
from openai import (
    AuthenticationError,
    BadRequestError,
    LengthFinishReasonError,
    PermissionDeniedError,
)
from pydantic import BaseModel, SecretStr, ValidationError

from work_management_ai.model_gateway import codex_proxy, deepseek_counter
from work_management_ai.model_gateway.answer_preview import (
    MAX_PREVIEW_CHARACTERS,
    AnswerPreviewSink,
    AnswerTextExtractor,
    current_answer_preview,
)
from work_management_ai.model_gateway.answer_text import DSML_MARKER, unique_fields
from work_management_ai.model_gateway.contracts import ModelUsage, ReasoningEffort
from work_management_ai.model_gateway.errors import (
    ModelContextOverflowError,
    ModelEmptyResponseError,
    ModelInvalidInputError,
    ModelInvalidOutputError,
    ModelRequestRejectedError,
    ModelUnavailableError,
    normalize_model_error,
    output_schema_issues,
)
from work_management_ai.model_gateway.json_recovery import validate_json_output
from work_management_ai.model_gateway.openrouter import (
    create_openrouter_chat_model,
    routing_options,
)
from work_management_ai.model_gateway.structured_output import private_provider_request
from work_management_ai.model_gateway.tool_contracts import (
    ModelInvalidToolCallsError,
    ToolCall,
    ToolItem,
    ToolModelRequest,
    ToolModelResponse,
    ToolSchema,
    validate_response_call_ids,
    validate_response_calls,
    validate_tool_batch_size,
)
from work_management_ai.runtime.request_budget import RequestBudget

logger = logging.getLogger(__name__)


class _Runnable(Protocol):
    async def ainvoke(self, messages: list[BaseMessage]) -> object: ...
    def astream(self, messages: list[BaseMessage]) -> AsyncGenerator[BaseMessage]: ...


class _BindingOptions(TypedDict, total=False):
    response_format: dict[str, object]
    stream_usage: bool


class _ChatModel(Protocol):
    def bind(
        self, *, response_format: dict[str, object] = ..., stream_usage: bool = ...
    ) -> _Runnable: ...

    def bind_tools(
        self,
        tools: list[dict[str, object]],
        *,
        strict: bool,
        parallel_tool_calls: bool,
        response_format: dict[str, object] = ...,
        stream_usage: bool = ...,
    ) -> _Runnable: ...


def _create_chat_model(
    *,
    model_name: str,
    api_key: SecretStr,
    timeout_seconds: float,
    max_output_tokens: int | None,
    use_responses_api: bool,
) -> object:
    return ChatOpenAI(
        model=model_name,
        api_key=api_key,
        timeout=timeout_seconds,
        max_retries=0,
        max_completion_tokens=max_output_tokens,
        use_responses_api=use_responses_api,
        store=False,
    )


_SCHEMA_KEYS = frozenset(
    {
        "type",
        "properties",
        "required",
        "additionalProperties",
        "items",
        "anyOf",
        "$defs",
        "$ref",
        "title",
        "description",
        "default",
        "enum",
        "const",
        "format",
        "pattern",
        "minLength",
        "maxLength",
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "multipleOf",
        "minItems",
        "maxItems",
    }
)

# Registry-owned wire names start with a lowercase letter.
_FINAL_TOOL_NAME = "_submit_final"


def _strict_schema(schema: Mapping[str, object], *, root: bool = False) -> dict[str, object]:
    """Compile the supported subset without silently removing validation rules.

    Missing optional nullable fields become required nullable fields on the wire.
    Open maps/unknown keywords cannot be faithfully represented and fail closed.
    Pydantic validation still applies after the provider responds.
    """

    if set(schema) - _SCHEMA_KEYS or (root and schema.get("type") != "object"):
        raise ValueError("unsupported native schema")
    if not any(key in schema for key in ("type", "$ref", "anyOf")):
        raise ValueError("unbounded native schema")
    output = {k: deepcopy(v) for k, v in schema.items() if k != "default"}
    for key in ("$defs", "properties"):
        if key not in schema:
            continue
        value = schema[key]
        if not isinstance(value, dict):
            raise ValueError("invalid schema map")
        compiled: dict[str, object] = {}
        for name, child in cast(dict[str, object], value).items():
            if not isinstance(child, dict):
                raise ValueError("invalid nested schema")
            compiled[name] = _strict_schema(cast(dict[str, object], child))
        output[key] = compiled
    if schema.get("type") == "object":
        if schema.get("additionalProperties", False) is not False:
            raise ValueError("open dictionaries are not supported")
        properties = cast(dict[str, object], output.get("properties", {}))
        output["properties"] = properties
        output["required"] = list(properties)
        output["additionalProperties"] = False
    if "items" in schema:
        items = schema["items"]
        if not isinstance(items, dict):
            raise ValueError("invalid array schema")
        output["items"] = _strict_schema(cast(dict[str, object], items))
    if "anyOf" in schema:
        alternatives = schema["anyOf"]
        if not isinstance(alternatives, list):
            raise ValueError("invalid union schema")
        branches: list[dict[str, object]] = []
        for branch in cast(list[object], alternatives):
            if not isinstance(branch, dict):
                raise ValueError("invalid union branch")
            branches.append(_strict_schema(cast(dict[str, object], branch)))
        output["anyOf"] = branches
    if "$ref" in schema and not str(schema["$ref"]).startswith("#/$defs/"):
        raise ValueError("external schema references are not supported")
    return output


def _decision_format(tools: tuple[ToolSchema, ...]) -> dict[str, object]:
    """One tagged alternative per admitted contract, plus an answer."""
    definitions: dict[str, object] = {}
    branches: list[dict[str, object]] = [
        {
            "type": "object",
            "properties": {"_answer": {"type": "string", "description": "Final Markdown answer"}},
        }
    ]
    for tool in tools:
        if tool.input_contract is None:
            raise ValueError("registered input contract required")
        params = dict(tool.parameters)
        # References in individual contracts now resolve against the envelope.
        for name, definition in cast(dict[str, object], params.pop("$defs", {})).items():
            if definitions.setdefault(name, definition) != definition:
                raise ValueError("conflicting decision definitions")
        branches.append(
            {
                "type": "object",
                "description": tool.description,
                "properties": {tool.wire_name: params},
            }
        )
    schema = _strict_schema(
        {"type": "object", "properties": {"decision": {"anyOf": branches}}, "$defs": definitions},
        root=True,
    )
    return {
        "type": "json_schema",
        "json_schema": {"name": "single_decision", "strict": True, "schema": schema},
    }


def _decode_decision(text: str) -> str | ToolCall:
    # Never repair JSON or infer an action from an ordinary Markdown response.
    data: object = json.loads(text, object_pairs_hook=unique_fields)
    if not isinstance(data, dict) or set(cast(dict[str, object], data)) != {"decision"}:
        raise ValueError("invalid decision envelope")
    decision = cast(dict[str, object], data)["decision"]
    if not isinstance(decision, dict) or len(cast(dict[str, object], decision)) != 1:
        raise ValueError("expected one decision")
    name, payload = next(iter(cast(dict[str, object], decision).items()))
    if DSML_MARKER in json.dumps(payload, ensure_ascii=False):
        raise ValueError("unexpected tool markup")
    if name == "_answer":
        if not isinstance(payload, str):
            raise ValueError("invalid answer")
        return payload
    return ToolCall.model_validate(
        {"call_id": f"call_{uuid4().hex}", "name": name, "arguments": payload}
    )


def _messages(items: tuple[ToolItem, ...]) -> list[BaseMessage]:
    result: list[BaseMessage] = []
    batch: list[NativeToolCall] = []
    for item in items:
        if item.kind == "tool_call":
            assert item.call is not None
            batch.append(
                {"id": item.call.call_id, "name": item.call.name, "args": item.call.arguments}
            )
            continue
        if batch:
            result.append(AIMessage(content="", tool_calls=batch))
            batch = []
        if item.kind == "message":
            assert isinstance(item.content, str)
            constructors = {"system": SystemMessage, "user": HumanMessage, "assistant": AIMessage}
            assert item.role is not None
            if item.role == "developer":
                result.append(ChatMessage(role="developer", content=item.content))
            else:
                result.append(constructors[item.role](content=item.content))
        else:
            assert item.call_id is not None
            result.append(
                ToolMessage(
                    content=item.content
                    if isinstance(item.content, str)
                    else json.dumps(item.content, ensure_ascii=False, allow_nan=False),
                    tool_call_id=item.call_id,
                )
            )
    return result


def _usage(raw: AIMessage) -> ModelUsage | None:
    metadata = raw.usage_metadata
    if metadata is None:
        return None
    return ModelUsage(metadata["input_tokens"], metadata["output_tokens"])


def _confirmed_empty_completion(raw: AIMessage, usage: ModelUsage | None) -> bool:
    # The SDK fills missing counts with zero. Only trust an explicit wire count.
    counts = raw.response_metadata.get("token_usage")
    if not isinstance(counts, dict):
        return False
    output = cast(dict[str, object], counts).get("completion_tokens")
    return (
        raw.response_metadata.get("finish_reason") == "stop"
        and raw.content == ""
        and not raw.additional_kwargs.get("tool_calls")
        and not raw.additional_kwargs.get("function_call")
        and usage is not None
        and usage.output_tokens == 0
        and type(output) is int
        and output == 0
    )


def _visible_text(raw: AIMessage, *, plain_answer: bool) -> str:
    if isinstance(raw.content, str):
        return raw.content
    if plain_answer and len(raw.content) == 1:
        block = raw.content[0]
        if (
            isinstance(block, dict)
            and block.keys() == {"type", "value"}
            and block.get("type") == "answer"
        ):
            value = block["value"]
            if not isinstance(value, str):
                raise ValueError("invalid answer block")
            return value
    text: list[str] = []
    for block in raw.content:
        if isinstance(block, str):
            text.append(block)
        elif block.get("type") in {"text", "output_text"}:
            value = block.get("text")
            if not isinstance(value, str):
                raise ValueError("invalid visible text")
            text.append(value)
        elif block.get("type") != "reasoning":
            raise ValueError("unsupported response content")
    return "\n".join(text)


async def _stream_final(
    runnable: _Runnable,
    messages: list[BaseMessage],
    preview: AnswerPreviewSink,
    *,
    plain_text: bool,
) -> AIMessageChunk:
    combined: AIMessageChunk | None = None
    usage = None
    finish_reason: object = None
    extractor = None if plain_text else AnswerTextExtractor()
    preview_active = True
    at_start = True
    preview_characters = 0
    pending = ""
    async with aclosing(runnable.astream(messages)) as stream:
        async for chunk in stream:
            if not isinstance(chunk, AIMessageChunk):
                raise ValidationError.from_exception_data("invalid native stream", [])
            usage = chunk.usage_metadata or usage
            reason: object = chunk.response_metadata.get("finish_reason")
            if reason is not None:
                finish_reason = reason if finish_reason in (None, reason) else "conflicting_finish"
            combined = chunk if combined is None else combined + chunk
            if not preview_active:
                continue
            if (
                chunk.invalid_tool_calls
                or chunk.additional_kwargs.get("refusal")
                or finish_reason not in (None, "stop", "tool_calls")
                or not isinstance(chunk.content, str)
            ):
                await preview.abort()
                preview_active = False
                continue
            if chunk.tool_call_chunks or chunk.tool_calls or finish_reason == "tool_calls":
                # The runner decides whether the text preceding this call belongs in chat.
                preview_active = False
                continue
            if not chunk.content:
                continue
            try:
                if extractor is None:
                    preview_characters += len(chunk.content)
                    if preview_characters > MAX_PREVIEW_CHARACTERS:
                        raise ValueError("preview exceeds output limit")
                    if at_start and chunk.content.strip():
                        at_start = False
                        # Envelopes must be decoded and validated before any field is visible.
                        if chunk.content.lstrip().startswith("{"):
                            await preview.abort()
                            preview_active = False
                            continue
                    text = pending + chunk.content
                    if DSML_MARKER in text:
                        raise ValueError("unexpected tool markup")
                    # Hold only a possible marker prefix across stream boundaries.
                    start = text.rfind("<")
                    pending = (
                        text[start:] if start >= 0 and DSML_MARKER.startswith(text[start:]) else ""
                    )
                    visible = text.removesuffix(pending)
                    parts = ((0, visible),) if visible else ()
                else:
                    parts = extractor.feed(chunk.content)
            except (ValueError, RecursionError):
                await preview.abort()
                preview_active = False
            else:
                for index, text in parts:
                    await preview.append(index, text)
    if combined is None:
        raise ValidationError.from_exception_data("empty native stream", [])
    if preview_active and pending:
        await preview.append(0, pending)
    # Trailing chunks can repeat both the finish reason and the aggregate usage.
    return combined.model_copy(
        update={
            "usage_metadata": usage,
            "response_metadata": {**combined.response_metadata, "finish_reason": finish_reason},
        }
    )


class ChatCompletionsToolGateway:
    def __init__(
        self,
        *,
        model_name: str,
        api_key: SecretStr,
        provider: Literal["openai", "openrouter", "codex_proxy"] = "openai",
        codex_proxy_url: str = codex_proxy.DEFAULT_URL,
        openrouter_endpoint: str = "",
        openrouter_reasoning_by_policy: Mapping[str, ReasoningEffort] | None = None,
        chat_model_factory: Callable[..., object] | None = None,
        tokenizer_assets: Path | None = None,
    ) -> None:
        self._model_name = model_name
        self._api_key = api_key
        self._provider = provider
        self._codex_proxy_url = codex_proxy_url
        self._endpoint = openrouter_endpoint.strip()
        self._reasoning_by_policy: dict[str, ReasoningEffort] = dict(
            openrouter_reasoning_by_policy or {}
        )
        self._tokenizer_assets = tokenizer_assets if chat_model_factory is None else None
        # This pinned route accepts replayed tool history with reasoning excluded.
        self._is_deepseek_1017_route = (
            provider,
            model_name,
            openrouter_endpoint.strip(),
        ) == (deepseek_counter.PROVIDER, deepseek_counter.MODEL, deepseek_counter.ENDPOINT)
        # Continuation support is independent of tokenizer calibration.
        self._is_deepseek_1214 = (
            provider == "openrouter" and model_name == deepseek_counter.MODEL_1214
        )
        self._supports_reasoning_continuation = (
            self._is_deepseek_1017_route or self._is_deepseek_1214
        )
        self._factory: Callable[..., object] = chat_model_factory or (
            partial(create_openrouter_chat_model, openrouter_endpoint=openrouter_endpoint)
            if provider == "openrouter"
            else codex_proxy.create_codex_chat_model
            if provider == "codex_proxy"
            else _create_chat_model
        )

    @property
    def model_name(self) -> str:
        return self._model_name

    async def request_budget[T: BaseModel](
        self, response_schema: type[T], *, model_ref: str, window: int | None
    ) -> RequestBudget[T] | None:
        """Bind a fresh counter to the actual transport and the run's qualified model pin."""
        if self._is_deepseek_1214:
            logger.info(
                "Prompt counter unavailable reason=%s",
                "ROUTES_UNVERIFIED" if not self._endpoint else "ENDPOINT_UNCALIBRATED",
            )
            return None
        profile = deepseek_counter.FIXED_1017
        if (
            model_ref != f"{profile.provider}:{profile.model}"
            or not self._is_deepseek_1017_route
            or self._reasoning_by_policy.get(profile.policy) != profile.effort
            or window != profile.window
            or profile.reserved_output is None
            or profile.margin is None
        ):
            logger.info("Prompt counter unavailable reason=PROFILE_MISMATCH")
            return None
        if self._tokenizer_assets is None:
            logger.info("Prompt counter unavailable reason=COUNTER_UNAVAILABLE")
            return None
        try:
            counter = await asyncio.to_thread(
                deepseek_counter.DeepSeekCounter, self._tokenizer_assets
            )
        except (OSError, ValueError):
            logger.warning("Prompt counter unavailable reason=ASSET_VERIFICATION_FAILED")
            return None

        def count(request: ToolModelRequest[T]) -> int | None:
            if (
                request.response_schema is not response_schema
                or request.model_policy != profile.policy
                or request.text_to_final is None
                or request.max_output_tokens != profile.max_output_tokens
                or request.parallel_tool_calls
            ):
                return None
            return counter.count(self.input_payload(request))

        return RequestBudget(
            model_ref=self._model_name,
            response_model_ref=model_ref,
            window=profile.window,
            reserved_output=profile.reserved_output,
            margin=profile.margin,
            count_input=count,
            profile=profile,
        )

    def _prepare_input[T: BaseModel](
        self, request: ToolModelRequest[T]
    ) -> tuple[
        list[BaseMessage], list[dict[str, object]], _BindingOptions, AnswerPreviewSink | None, bool
    ]:
        if not self._model_name.strip():
            raise ValueError("missing configured model")
        text_to_final = request.text_to_final
        final_schema = (
            _strict_schema(request.response_schema.model_json_schema(), root=True)
            if text_to_final is None
            else None
        )
        if (
            self._is_deepseek_1214
            and request.single_decision_repair
            and request.tools
            and not request.parallel_tool_calls
            and text_to_final is not None
        ):
            messages = _messages(request.items)
            messages.append(
                SystemMessage(
                    content=(
                        "For this retry use the decision schema instead of native calls "
                        "or plain text. Choose one tool with arguments or _answer with Markdown."
                    )
                )
            )
            return messages, [], {"response_format": _decision_format(request.tools)}, None, False
        declarations: list[dict[str, object]] = []
        for schema in request.tools:
            if schema.input_contract is None:
                raise ValueError("registered input contract required")
            declarations.append(
                {
                    "type": "function",
                    "function": {
                        "name": schema.wire_name,
                        "description": schema.description,
                        "strict": True,
                        "parameters": _strict_schema(schema.parameters, root=True),
                    },
                }
            )
        preview = (
            current_answer_preview(request.response_schema)
            if final_schema is None or not declarations
            else None
        )
        # Keep the same final function when a specialist runs out of read tools.
        # A streamed answer preview still needs text chunks to render.
        use_final_tool = (
            self._provider == "openrouter" and preview is None and final_schema is not None
        )
        if use_final_tool:
            declarations.append(
                {
                    "type": "function",
                    "function": {
                        "name": _FINAL_TOOL_NAME,
                        "description": (
                            "Call this function alone to return the final response or ask "
                            "for clarification. Put the response in the function arguments."
                        ),
                        "strict": True,
                        "parameters": final_schema,
                    },
                }
            )
        messages = _messages(request.items)
        options: _BindingOptions = {"stream_usage": True} if preview else {}
        if final_schema is not None and not use_final_tool:
            options["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": "orchestrator_final",
                    "strict": True,
                    "schema": final_schema,
                },
            }
        return messages, declarations, options, preview, use_final_tool

    def input_payload[T: BaseModel](self, request: ToolModelRequest[T]) -> dict[str, object]:
        """Build the SDK prompt fields offline without credentials or generation options."""
        from langchain_openai.chat_models import base as sdk

        messages, tools, options, _, _ = self._prepare_input(request)
        payload: dict[str, object] = {
            "model": self._model_name,
            "messages": [sdk._convert_message_to_dict(message) for message in messages],  # pyright: ignore[reportPrivateUsage,reportUnknownMemberType]
        }
        if tools:
            payload["tools"] = tools
            if self._provider in ("openai", "codex_proxy"):
                payload["parallel_tool_calls"] = request.parallel_tool_calls
        if "response_format" in options:
            fmt = options["response_format"]
            if tools:
                # bind_tools normalizes the schema again, unlike bind without tools.
                schema = cast(dict[str, dict[str, object]], fmt["json_schema"])["schema"]
                payload["response_format"] = sdk._convert_to_openai_response_format(  # pyright: ignore[reportPrivateUsage,reportUnknownMemberType]
                    schema, strict=True
                )
            else:
                payload["response_format"] = fmt
        return payload

    def prompt_bytes[T: BaseModel](self, request: ToolModelRequest[T]) -> int:
        """Compare the actual prompt fields, excluding IDs, timeouts and generation options."""
        return len(
            json.dumps(
                self.input_payload(request), ensure_ascii=False, separators=(",", ":")
            ).encode()
        )

    def _effort[T: BaseModel](self, request: ToolModelRequest[T]) -> ReasoningEffort | None:
        if self._provider != "openrouter" or (
            not self._supports_reasoning_continuation
            and any(item.kind == "tool_call" for item in request.items)
        ):
            return None
        return self._reasoning_by_policy.get(request.model_policy or "")

    def openrouter_payload[T: BaseModel](self, request: ToolModelRequest[T]) -> dict[str, object]:
        """Offline envelope for parity checks on the built-in non-streaming transport."""
        if self._provider != "openrouter" or current_answer_preview(request.response_schema):
            raise ValueError("Unsupported transport")
        payload = self.input_payload(request)
        payload.update(routing_options(self._endpoint, self._effort(request) or "off"))
        payload["stream"] = False
        if request.max_output_tokens is not None:
            payload["max_tokens"] = request.max_output_tokens
        return payload

    def _log_failure(self, reason: LiteralString, usage: ModelUsage | None = None) -> None:
        # SDK errors, finish strings, prompts and tool arguments can all contain private data.
        logger.warning(
            "Native model step failed provider=%s reason=%s input_tokens=%s output_tokens=%s",
            self._provider,
            reason,
            usage.input_tokens if usage else None,
            usage.output_tokens if usage else None,
            extra={"failure_reason": reason},
        )

    async def generate_step[OutputT: BaseModel](
        self,
        request: ToolModelRequest[OutputT],
    ) -> ToolModelResponse[OutputT]:
        try:
            request = type(request).model_validate(request)
        except (ValidationError, ValueError):
            raise ModelInvalidInputError("native model request is invalid") from None
        try:
            text_to_final = request.text_to_final
            messages, declarations, options, preview, use_final_tool = self._prepare_input(request)
        except (TypeError, ValueError, RecursionError):
            raise ModelUnavailableError("native tool protocol is unsupported") from None
        try:
            generation_options: dict[str, object] = {}
            effort = self._effort(request)
            if effort is not None:
                generation_options["reasoning_effort"] = effort
            started = monotonic()
            async with (
                codex_proxy.proxy_client(self._codex_proxy_url)
                if self._provider == "codex_proxy"
                else nullcontext()
            ) as client:
                if client is not None:
                    generation_options["client"] = client
                with private_provider_request():
                    chat = cast(
                        _ChatModel,
                        self._factory(
                            model_name=self._model_name,
                            api_key=self._api_key,
                            timeout_seconds=request.timeout_seconds,
                            max_output_tokens=request.max_output_tokens,
                            use_responses_api=False,
                            **generation_options,
                        ),
                    )
                    async with asyncio.timeout(request.timeout_seconds):
                        if declarations:
                            runnable = chat.bind_tools(
                                declarations,
                                strict=True,
                                parallel_tool_calls=request.parallel_tool_calls,
                                **options,
                            )
                        else:
                            runnable = chat.bind(**options)
                        raw = (
                            await _stream_final(
                                runnable, messages, preview, plain_text=text_to_final is not None
                            )
                            if preview is not None
                            else await runnable.ainvoke(messages)
                        )
        except (AuthenticationError, PermissionDeniedError):
            self._log_failure("provider_access_denied")
            raise ModelRequestRejectedError("provider access denied") from None
        except BadRequestError as error:
            # The SDK unwraps the top-level error object. OpenRouter uses a
            # numeric status plus metadata.error_type, OpenAI a string code.
            body = error.body
            if error.status_code == 400 and isinstance(body, dict):
                details = cast(dict[str, object], body)
                meta = details.get("metadata")
                if (
                    self._provider == "openrouter"
                    and details.get("code") == 400
                    and isinstance(meta, dict)
                    and cast(dict[str, object], meta).get("error_type") == "context_length_exceeded"
                ) or (
                    self._provider in ("openai", "codex_proxy")
                    and details.get("code") == "context_length_exceeded"
                ):
                    self._log_failure("context_overflow")
                    raise ModelContextOverflowError("model context exceeded") from None
            self._log_failure("bad_request")
            raise ModelRequestRejectedError("model request rejected") from None
        except LengthFinishReasonError as error:
            reported = error.completion.usage
            usage = (
                ModelUsage(reported.prompt_tokens, reported.completion_tokens) if reported else None
            )
            self._log_failure("output_limit", usage)
            raise ModelInvalidOutputError(
                "model output reached the output token limit", usage=usage, reason="output_limit"
            ) from None
        except ValidationError:
            self._log_failure("sdk_validation")
            raise ModelInvalidOutputError("model output failed schema validation") from None
        except Exception as error:
            normalized = normalize_model_error(error)
            self._log_failure("provider_request")
            raise type(normalized)("model provider request failed") from None

        usage: ModelUsage | None = None
        model_changed = False
        reason: LiteralString = "response_shape"
        try:
            if not isinstance(raw, AIMessage):
                raise ValueError("invalid native response")
            usage = (
                codex_proxy.proxy_usage(self._model_name, raw, request.max_output_tokens, started)
                if self._provider == "codex_proxy"
                else _usage(raw)
            )
            model_ref = f"{self._provider}:{self._model_name}"
            # Keep the configured pin for receipts. Only pass a mismatch bit to the runner.
            model_changed = any(
                raw.response_metadata.get(key) not in (None, self._model_name)
                for key in ("model_name", "model")
            )
            finish = raw.response_metadata.get("finish_reason")
            if finish == "error":
                self._log_failure("provider_error", usage)
                raise ModelUnavailableError("model provider reported an error", usage=usage)
            if finish not in (None, "stop", "tool_calls"):
                reason = "unexpected_finish"
                if finish == "length":
                    reason = "output_limit"
                elif finish == "content_filter":
                    reason = "content_filter"
                raise ValueError("incomplete native response")
            if raw.additional_kwargs.get("refusal"):
                reason = "refusal"
                raise ValueError("provider refusal")
            if raw.invalid_tool_calls:
                reason = "malformed_tool_call"
                raise ValueError("invalid native tool call")
            if finish is not None and (finish == "tool_calls") != bool(raw.tool_calls):
                reason = "finish_mismatch"
                raise ValueError("native finish state contradicts response")
            reason = "content_shape"
            text = _visible_text(raw, plain_answer=text_to_final is not None and not raw.tool_calls)
            # Native calls are the sole action source. Their accompanying text is
            # discarded below, even if the provider echoed DSML alongside them.
            if text_to_final is not None and not raw.tool_calls and DSML_MARKER in text:
                reason = "tool_markup"
                raise ValueError("unexpected tool markup")
            if text_to_final is not None and "response_format" in options:
                reason = "single_decision"
                if finish != "stop" or raw.tool_calls:
                    raise ValueError("unexpected native decision")
                decision = _decode_decision(text)
                if isinstance(decision, ToolCall):
                    validate_response_calls(request, (decision,), usage=usage)
                    return ToolModelResponse[OutputT](
                        tool_calls=(decision,),
                        model_ref=model_ref,
                        usage=usage,
                        model_changed=model_changed,
                    )
                text = decision
            if raw.tool_calls:
                reason = "tool_batch"
                validate_tool_batch_size(len(raw.tool_calls), usage=usage)
                reason = "tool_call_schema"
                calls = tuple(
                    ToolCall.model_validate(
                        {
                            "call_id": native_call["id"],
                            "name": native_call["name"],
                            "arguments": native_call["args"],
                        }
                    )
                    for native_call in raw.tool_calls
                )
                if text_to_final is None and text.strip():
                    try:
                        validate_json_output(request.response_schema, text)
                    except (ValidationError, ValueError):
                        pass
                    else:
                        reason = "mixed_final"
                        raise ValueError("call and final are mutually exclusive")
                if use_final_tool and any(call.name == _FINAL_TOOL_NAME for call in calls):
                    if len(calls) != 1:
                        reason = "mixed_final"
                        raise ValueError("native final function must be called alone")
                    reason = "final_arguments"
                    validate_response_call_ids(request.items, calls, usage=usage)
                    call = calls[0]
                    try:
                        final = request.response_schema.model_validate_json(
                            json.dumps(call.arguments, allow_nan=False)
                        )
                    except ValidationError as error:
                        issues = output_schema_issues(error, request.response_schema)
                        invalid_final = ModelInvalidToolCallsError.from_rejections(
                            calls, {call.call_id: ("TOOL_ARGUMENTS_INVALID", issues)}, usage=usage
                        )
                        invalid_final.reason = "final_arguments"
                        raise invalid_final from None
                    return ToolModelResponse[OutputT](
                        final=final, model_ref=model_ref, usage=usage, model_changed=model_changed
                    )
                reason = "tool_arguments"
                validate_response_calls(request, calls, usage=usage)
                reason = "response_schema"
                return ToolModelResponse[OutputT](
                    tool_calls=calls,
                    commentary=(text or None) if text_to_final is None else None,
                    model_ref=model_ref,
                    model_changed=model_changed,
                    usage=usage,
                )
            if use_final_tool:
                if _confirmed_empty_completion(raw, usage):
                    self._log_failure("empty_completion", usage)
                    raise ModelEmptyResponseError("model returned no decision", usage=usage)
                reason = "missing_final_call"
                raise ValueError("native final function call is required")
            if text_to_final is not None and not text.strip():
                reason = "empty_visible_answer"
                raise ModelInvalidOutputError(
                    "No visible answer",
                    reason="empty_visible_answer",
                    usage=usage,
                    schema_issues=(("text", "empty_visible_answer"),),
                )
            reason = "final_schema"
            final = (
                validate_json_output(request.response_schema, text)
                if text_to_final is None
                else text_to_final(text)
            )
            return ToolModelResponse[OutputT](
                final=final, model_ref=model_ref, usage=usage, model_changed=model_changed
            )
        except ModelInvalidToolCallsError as error:
            error.model_changed = model_changed
            self._log_failure("unknown_tool" if error.code == "UNKNOWN_TOOL" else reason, usage)
            raise
        except ModelInvalidOutputError as error:
            if error.usage is None:
                error.usage = usage
            error.model_changed = model_changed
            if error.schema_issues in (
                (("text", "too_many_characters"),),
                (("text", "too_many_bytes"),),
            ):
                reason = "answer_size_limit"
            elif error.content_error is not None:
                reason = "tool_markup" if error.content_error == "tool_markup" else "content_shape"
            elif reason in ("tool_arguments", "final_arguments"):
                reason = "duplicate_call_id"
            self._log_failure(reason, usage)
            raise
        except (TypeError, ValueError, KeyError) as error:
            issues = (
                output_schema_issues(error, request.response_schema)
                if reason == "final_schema"
                else ()
            )
            if any(rule == "json_invalid" for _, rule in issues):
                reason = "invalid_json"
            self._log_failure(reason, usage)
            invalid = ModelInvalidOutputError(
                "model output failed schema validation", usage=usage, schema_issues=issues
            )
            if reason in (
                "missing_final_call",
                "final_schema",
                "invalid_json",
                "malformed_tool_call",
                "output_limit",
                "content_filter",
                "refusal",
                "unexpected_finish",
                "finish_mismatch",
            ):
                invalid.reason = reason
            if reason == "content_shape":
                invalid.content_error = "content_shape"
            elif reason == "tool_markup":
                invalid.content_error = "tool_markup"
            invalid.model_changed = model_changed
            raise invalid from None
