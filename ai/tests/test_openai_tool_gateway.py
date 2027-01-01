"""Hosted native adapter contracts using stubs and the installed SDK offline."""

import json
import logging
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal, cast

import httpx
import pytest
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from work_management_ai.agents.retrieve.contracts import RetrieveFinalResponse
from work_management_ai.model_gateway.chat_completions_tools import ChatCompletionsToolGateway
from work_management_ai.model_gateway.contracts import ModelUsage
from work_management_ai.model_gateway.errors import (
    ModelEmptyResponseError,
    ModelInvalidOutputError,
    ModelTimeoutError,
    ModelUnavailableError,
)
from work_management_ai.model_gateway.tool_contracts import (
    ModelInvalidToolCallsError,
    ToolCall,
    ToolItem,
    ToolModelRequest,
    ToolSchema,
)
from work_management_ai.runtime.contracts import AgentId
from work_management_ai.runtime.delegation import filtered_delegate_v2_tool_schema
from work_management_ai.runtime.manifests import ToolManifestV2, load_tool_manifest_resource
from work_management_ai.runtime.tool_registry import ToolRegistry
from work_management_ai.tools.context import contracts as context_contracts
from work_management_ai.tools.web.contracts import WebReadPagesInput, WebSearchInput


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1)


class ProjectRead(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_reference: str
    section: str | None = None


def request() -> ToolModelRequest[Answer]:
    return ToolModelRequest[Answer](
        invocation_key="turn-1.step-2",
        items=(ToolItem(kind="message", role="user", content="Đọc mục tiêu dự án đào tạo."),),
        tools=(
            ToolSchema(
                reference="automation.preview@1",
                description="Read preview",
                input_contract=ProjectRead,
            ),
        ),
        response_schema=Answer,
        timeout_seconds=5,
        max_output_tokens=120,
    )


class StubChat:
    def __init__(self, outcome: object) -> None:
        self.outcome = outcome
        self.binding: dict[str, object] = {}
        self.messages: list[BaseMessage] | None = None
        self.calls = 0

    def bind(self, **kwargs: object) -> "StubChat":
        self.binding = kwargs
        return self

    def bind_tools(
        self,
        tools: list[dict[str, object]],
        *,
        strict: bool,
        parallel_tool_calls: bool,
        response_format: dict[str, object] | None = None,
    ) -> "StubChat":
        self.binding = dict(
            tools=tools,
            strict=strict,
            parallel_tool_calls=parallel_tool_calls,
        )
        if response_format is not None:
            self.binding["response_format"] = response_format
        return self

    async def ainvoke(self, messages: list[BaseMessage]) -> object:
        self.calls += 1
        self.messages = messages
        logging.getLogger("openai._base_client").debug("private-sdk-body")
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def gateway(
    outcome: object,
    *,
    provider: Literal["openai", "openrouter"] = "openai",
    model_name: str = "configured-model",
) -> tuple[ChatCompletionsToolGateway, StubChat, dict[str, object]]:
    stub = StubChat(outcome)
    config: dict[str, object] = {}

    def factory(**kwargs: object) -> StubChat:
        config.update(kwargs)
        return stub

    return (
        ChatCompletionsToolGateway(
            model_name=model_name,
            api_key=SecretStr("fake-key"),
            chat_model_factory=factory,
            provider=provider,
        ),
        stub,
        config,
    )


def final_message() -> AIMessage:
    return AIMessage(
        content='{"text":"20 nhân viên"}',
        response_metadata={"finish_reason": "stop"},
        usage_metadata={"input_tokens": 20, "output_tokens": 5, "total_tokens": 25},
    )


@pytest.mark.asyncio
async def test_tool_result_roundtrip_uses_call_id() -> None:
    adapter, stub, config = gateway(final_message())
    call = ToolCall(
        call_id="call-7",
        name="automation__preview",
        arguments={"project_reference": "project-a", "section": None},
    )
    req = request().model_copy(
        update={
            "items": (
                *request().items,
                ToolItem(kind="tool_call", call=call),
                ToolItem(kind="tool_result", call_id="call-7", content={"goal": "20 employees"}),
            )
        }
    )
    result = await adapter.generate_step(req)
    assert result.final == Answer(text="20 nhân viên")
    assert result.usage == ModelUsage(20, 5)
    assert result.model_ref == "openai:configured-model"
    assert adapter.model_name == config["model_name"] == "configured-model"
    assert config["max_output_tokens"] == 120
    messages = stub.messages
    assert messages is not None
    assert isinstance(messages[-2], AIMessage)
    assert messages[-2].tool_calls[0]["id"] == "call-7"
    assert isinstance(messages[-1], ToolMessage)
    assert messages[-1].tool_call_id == "call-7"
    assert json.loads(str(messages[-1].content)) == {"goal": "20 employees"}


@pytest.mark.asyncio
async def test_parallel_disabled_and_strict_schema() -> None:
    adapter, stub, _ = gateway(final_message())
    req = request()
    before = req.tools[0].model_copy(deep=True)
    await adapter.generate_step(req)
    assert stub.binding["parallel_tool_calls"] is False
    assert stub.binding["strict"] is True
    tools = cast(list[dict[str, object]], stub.binding["tools"])
    function = cast(dict[str, object], tools[0]["function"])
    assert function["name"] == "automation__preview"
    assert function["strict"] is True
    schema = cast(dict[str, object], function["parameters"])
    assert schema["required"] == ["project_reference", "section"]
    assert schema["additionalProperties"] is False
    properties = cast(dict[str, dict[str, object]], schema["properties"])
    alternatives = cast(list[object], properties["section"]["anyOf"])
    assert {"type": "null"} in alternatives
    assert "default" not in properties["section"]
    assert req.tools[0] == before


@pytest.mark.asyncio
async def test_goal_delegation_reaches_strict_provider_as_flat_scoped_input() -> None:
    registry = ToolRegistry.from_resources(
        (("work_management_ai.tools.delegation", "delegate.v2.yaml"),)
    )
    (base,) = registry.candidate_schemas(("delegate_agent@2",))
    schema = filtered_delegate_v2_tool_schema(
        base, allowed_specialists=((AgentId.RISK, "Explain verified risks."),)
    )
    adapter, stub, _ = gateway(final_message())
    await adapter.generate_step(request().model_copy(update={"tools": (schema,)}))
    tools = cast(list[dict[str, object]], stub.binding["tools"])
    function = cast(dict[str, object], tools[0]["function"])
    assert "Explain verified risks." in str(function["description"])
    parameters = cast(dict[str, object], function["parameters"])
    assert parameters["additionalProperties"] is False
    assert set(cast(list[str], parameters["required"])) == {
        "agent_id",
        "objective",
        "context_ref_ids",
        "constraints",
        "expected_result",
    }
    assert "anyOf" not in json.dumps(parameters)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "content", ["", "Here is my answer", '{"wrong":1}', '{"text":""}', '{"text":"ok","extra":true}']
)
async def test_final_schema_validated(content: str) -> None:
    adapter, _, _ = gateway(AIMessage(content=content))
    with pytest.raises(ModelInvalidOutputError):
        await adapter.generate_step(request())


@pytest.mark.asyncio
async def test_one_native_call_and_commentary_excludes_provider_reasoning() -> None:
    response = AIMessage(
        content=[
            {"type": "reasoning", "text": "private-reasoning"},
            {"type": "text", "text": "Tôi sẽ đọc dữ liệu."},
        ],
        tool_calls=[
            {
                "id": "call-1",
                "name": "automation__preview",
                "args": {"project_reference": "project-a", "section": None},
            }
        ],
        additional_kwargs={
            "reasoning_content": "private-reasoning",
            "system_prompt": "private-system",
        },
        response_metadata={"finish_reason": "tool_calls"},
    )
    adapter, _, _ = gateway(response)
    result = await adapter.generate_step(request())
    assert result.tool_call is not None
    assert result.tool_call.call_id == "call-1"
    assert result.commentary == "Tôi sẽ đọc dữ liệu."
    assert "private-" not in result.model_dump_json()
    assert result.final is None


@pytest.mark.asyncio
async def test_native_batch_returns_calls_in_provider_order() -> None:
    adapter, _, _ = gateway(
        AIMessage(
            content="",
            tool_calls=[
                {
                    "id": "call-b",
                    "name": "automation__preview",
                    "args": {"project_reference": "project-b"},
                },
                {
                    "id": "call-a",
                    "name": "automation__preview",
                    "args": {"project_reference": "project-a"},
                },
            ],
            response_metadata={"finish_reason": "tool_calls"},
        )
    )

    result = await adapter.generate_step(request())
    assert [call.call_id for call in result.tool_calls] == ["call-b", "call-a"]
    assert result.final is None
    assert result.tool_call is None


@pytest.mark.asyncio
async def test_batch_history_sends_one_assistant_message_and_ordered_observations() -> None:
    adapter, stub, _ = gateway(final_message())
    calls = tuple(
        ToolCall(
            call_id=f"call-{index}",
            name="automation__preview",
            arguments={"project_reference": f"project-{index}"},
        )
        for index in range(2)
    )
    req = request().model_copy(
        update={
            "items": (
                *request().items,
                *(ToolItem(kind="tool_call", call=call) for call in calls),
                *(ToolItem(kind="tool_result", call_id=call.call_id, content={}) for call in calls),
            )
        }
    )

    await adapter.generate_step(req)
    assert stub.messages is not None
    _, batch, first, second = stub.messages
    assert isinstance(batch, AIMessage)
    assert [call["id"] for call in batch.tool_calls] == ["call-0", "call-1"]
    assert isinstance(first, ToolMessage) and first.tool_call_id == "call-0"
    assert isinstance(second, ToolMessage) and second.tool_call_id == "call-1"


INVALID_CALLS: list[object] = [
    AIMessage(
        content="",
        invalid_tool_calls=[
            {
                "id": "c1",
                "name": "automation__preview",
                "args": "{project_reference: 'p1'}",
                "error": "invalid arguments",
            }
        ],
    ),
    AIMessage(content="", tool_calls=[{"id": "c1", "name": "unknown", "args": {}}]),
    AIMessage(
        content="", tool_calls=[{"id": "c1", "name": "automation__preview", "args": {"wrong": 1}}]
    ),
    AIMessage(
        content="",
        tool_calls=[
            {"id": "c1", "name": "automation__preview", "args": {"project_reference": "a"}},
            {"id": "c1", "name": "automation__preview", "args": {"project_reference": "b"}},
        ],
    ),
    AIMessage(
        content='{"text":"final"}',
        tool_calls=[
            {
                "id": "c1",
                "name": "automation__preview",
                "args": {"project_reference": "p", "section": None},
            }
        ],
    ),
    AIMessage(
        content="",
        invalid_tool_calls=[
            {"id": "c1", "name": "automation__preview", "args": "{", "error": "private error"}
        ],
    ),
    AIMessage(content='{"text":"partial"}', response_metadata={"finish_reason": "length"}),
    AIMessage(content=[{"type": "refusal", "refusal": "private refusal"}]),
    AIMessage(content='{"text":"ok"}', response_metadata={"finish_reason": "tool_calls"}),
    AIMessage(
        content="",
        response_metadata={"finish_reason": "stop"},
        tool_calls=[
            {
                "id": "c1",
                "name": "automation__preview",
                "args": {"project_reference": "p", "section": None},
            }
        ],
    ),
]


@pytest.mark.asyncio
async def test_native_call_schema_error_preserves_safe_field_details_and_usage() -> None:
    adapter, _, _ = gateway(
        AIMessage(
            content="",
            tool_calls=[
                {
                    "id": "call-invalid",
                    "name": "automation__preview",
                    "args": {"section": ["private-argument"]},
                }
            ],
            response_metadata={"finish_reason": "tool_calls"},
            usage_metadata={"input_tokens": 20, "output_tokens": 5, "total_tokens": 25},
        )
    )

    req = request()
    with pytest.raises(ModelInvalidToolCallsError) as caught:
        await adapter.generate_step(req)

    assert caught.value.usage == ModelUsage(20, 5)
    assert caught.value.schema_issues == (
        ("project_reference", "missing"),
        ("section", "string_type"),
    )

    next_adapter, stub, _ = gateway(final_message())
    repaired = await next_adapter.generate_step(
        req.model_copy(update={"items": (*req.items, *caught.value.items)})
    )
    assert repaired.final == Answer(text="20 nhân viên")
    assert stub.messages is not None
    call, result = stub.messages[-2:]
    assert isinstance(call, AIMessage) and call.tool_calls[0]["id"] == "call-invalid"
    assert call.tool_calls[0]["args"] == {}
    assert isinstance(result, ToolMessage) and result.tool_call_id == "call-invalid"
    assert json.loads(str(result.content)) == {
        "status": "REJECTED",
        "safe_code": "TOOL_ARGUMENTS_INVALID",
        "issues": [
            {"field": "project_reference", "rule": "missing"},
            {"field": "section", "rule": "string_type"},
        ],
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", INVALID_CALLS)
async def test_invalid_native_response_never_returns_dispatchable_call(outcome: object) -> None:
    adapter, _, _ = gateway(outcome)
    with pytest.raises(ModelInvalidOutputError):
        await adapter.generate_step(request())


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    [
        ConnectionError("private-provider-key-and-context"),
        ModelUnavailableError("private-provider-key-and-context"),
    ],
)
async def test_provider_failure_is_redacted(
    caplog: pytest.LogCaptureFixture, error: Exception
) -> None:
    adapter, stub, _ = gateway(error)
    with caplog.at_level(logging.DEBUG), pytest.raises(ModelUnavailableError) as caught:
        await adapter.generate_step(request())
    formatted = "".join(traceback.format_exception(caught.value))
    assert "private-provider-key-and-context" not in formatted
    assert "private-sdk-body" not in caplog.text
    assert stub.calls == 1


@pytest.mark.asyncio
async def test_provider_timeout_is_normalized() -> None:
    adapter, _, _ = gateway(TimeoutError("private timeout"))
    with pytest.raises(ModelTimeoutError):
        await adapter.generate_step(request())


@pytest.mark.asyncio
async def test_unusable_model_fails_closed() -> None:
    attempts: list[str] = []

    def factory(**kwargs: object) -> StubChat:
        attempts.append(str(kwargs["model_name"]))
        raise NotImplementedError("private model not supported")

    adapter = ChatCompletionsToolGateway(
        model_name="configured-model", api_key=SecretStr("fake"), chat_model_factory=factory
    )
    with pytest.raises(ModelUnavailableError):
        await adapter.generate_step(request())
    assert attempts == ["configured-model"]


@pytest.mark.asyncio
async def test_unbounded_schema_fails_before_provider_creation() -> None:
    class Unbounded(BaseModel):
        values: dict[str, str]

    adapter, stub, config = gateway(final_message())
    with pytest.raises(ModelUnavailableError):
        await adapter.generate_step(
            ToolModelRequest[Unbounded](
                invocation_key="unsupported",
                items=request().items,
                tools=request().tools,
                response_schema=Unbounded,
            )
        )
    assert not config and stub.calls == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("with_call", [False, True])
@pytest.mark.parametrize("max_output_tokens", [120, None])
async def test_installed_sdk_sends_strict_stateless_payload_offline(
    with_call: bool,
    max_output_tokens: int | None,
    monkeypatch: pytest.MonkeyPatch,
    record_property: Callable[[str, object], None],
) -> None:
    wire_sizes: list[int] = []
    captured: list[dict[str, object]] = []

    class DocumentedSection(BaseModel):
        key: str = Field(description="Section key from the available catalog.")

    class DocumentedInput(BaseModel):
        sections: list[DocumentedSection] = Field(description="Sections to inspect.")

    monkeypatch.setattr(context_contracts, "DocumentedInput", DocumentedInput, raising=False)
    actor = load_tool_manifest_resource("work_management_ai.tools.context", "actor.yaml")
    assert isinstance(actor, ToolManifestV2)
    nested = actor.model_copy(
        update={
            "name": "test_documented_nested",
            "input_contract": "work_management_ai.tools.context.contracts.DocumentedInput",
        }
    )
    registry = ToolRegistry([actor, nested])
    schemas = registry.candidate_schemas(("read_actor_context@1", "test_documented_nested@1"))

    def respond(req: httpx.Request) -> httpx.Response:
        assert req.url.path.endswith("/chat/completions")
        wire_sizes.append(len(req.content))
        captured.append(json.loads(req.content))
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-test",
                "object": "chat.completion",
                "created": 0,
                "model": "configured-model",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "tool_calls" if with_call else "stop",
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "call-next",
                                    "type": "function",
                                    "function": {
                                        "name": "automation__preview",
                                        "arguments": json.dumps(
                                            {"project_reference": "project-a", "section": None}
                                        ),
                                    },
                                }
                            ],
                        }
                        if with_call
                        else {"role": "assistant", "content": '{"text":"ok"}'},
                    }
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 3, "total_tokens": 13},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:

        def factory(**kwargs: object) -> object:
            return ChatOpenAI(
                model=str(kwargs["model_name"]),
                api_key=SecretStr("fake"),
                http_async_client=client,
                use_responses_api=False,
                store=False,
                max_retries=0,
                max_completion_tokens=cast(int | None, kwargs["max_output_tokens"]),
            )

        adapter = ChatCompletionsToolGateway(
            model_name="configured-model", api_key=SecretStr("fake"), chat_model_factory=factory
        )
        previous = ToolCall(
            call_id="call-previous",
            name="automation__preview",
            arguments={"project_reference": "project-a", "section": None},
        )
        req = request().model_copy(
            update={
                "tools": (*request().tools, *schemas),
                "max_output_tokens": max_output_tokens,
                "items": (
                    *request().items,
                    ToolItem(kind="tool_call", call=previous),
                    ToolItem(
                        kind="tool_result",
                        call_id="call-previous",
                        content={"goal": "20 employees"},
                    ),
                ),
            }
        )
        result = await adapter.generate_step(req)
        if with_call:
            assert result.tool_call is not None and result.tool_call.call_id == "call-next"
        else:
            assert result.final == Answer(text="ok")
    assert len(captured) == 1
    (wire_bytes,) = wire_sizes
    request_bytes = len(req.model_dump_json(exclude_none=True).encode())
    assert wire_bytes > 0 and request_bytes > 0
    record_property("sdk_bytes", (request_bytes, wire_bytes))
    payload = captured[0]
    assert adapter.input_payload(req) == {
        key: payload[key]
        for key in ("model", "messages", "tools", "response_format", "parallel_tool_calls")
    }
    assert payload["model"] == "configured-model"
    assert payload["parallel_tool_calls"] is False
    assert payload["store"] is False
    assert "previous_response_id" not in payload
    assert "reasoning" not in payload
    if max_output_tokens is None:
        assert "max_completion_tokens" not in payload
    else:
        assert payload["max_completion_tokens"] == max_output_tokens
    functions = {
        function["name"]: function
        for row in cast(list[dict[str, object]], payload["tools"])
        for function in (cast(dict[str, object], row["function"]),)
    }
    actor_wire = functions["read_actor_context"]
    assert actor_wire["description"] == actor.description
    assert actor_wire["strict"] is True
    actor_parameters = cast(dict[str, object], actor_wire["parameters"])
    assert actor_parameters["required"] == ["sections"]
    assert actor_parameters["additionalProperties"] is False
    actor_fields = cast(dict[str, dict[str, object]], actor_parameters["properties"])
    assert actor_fields["sections"]["description"] == (
        context_contracts.ReadActorInput.model_fields["sections"].description
    )
    nested_wire = cast(dict[str, object], functions["test_documented_nested"]["parameters"])
    nested_defs = cast(dict[str, dict[str, object]], nested_wire["$defs"])
    nested_object = nested_defs["DocumentedSection"]
    assert nested_object["required"] == ["key"]
    assert nested_object["additionalProperties"] is False
    nested_fields = cast(dict[str, dict[str, object]], nested_object["properties"])
    assert nested_fields["key"]["description"] == "Section key from the available catalog."
    messages = cast(list[dict[str, object]], payload["messages"])
    calls = cast(list[dict[str, object]], messages[-2]["tool_calls"])
    assert calls[0]["id"] == messages[-1]["tool_call_id"] == "call-previous"
    assert json.loads(str(messages[-1]["content"])) == {"goal": "20 employees"}
    fmt = payload["response_format"]
    assert isinstance(fmt, dict)
    assert fmt["json_schema"]["strict"] is True


@pytest.mark.asyncio
async def test_default_factory_preserves_model_and_disables_provider_storage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import work_management_ai.model_gateway.chat_completions_tools as module

    config: dict[str, object] = {}

    def create(**kwargs: object) -> StubChat:
        config.update(kwargs)
        return StubChat(final_message())

    monkeypatch.setattr(module, "ChatOpenAI", create)
    adapter = ChatCompletionsToolGateway(model_name="configured-model", api_key=SecretStr("fake"))
    await adapter.generate_step(request())
    assert config["model"] == "configured-model"
    assert config["max_retries"] == 0
    assert config["store"] is False
    assert config["use_responses_api"] is False
    assert config["max_completion_tokens"] == 120
    assert config["timeout"] == 5


@pytest.mark.asyncio
async def test_deadline_cancels_provider_await() -> None:
    import asyncio

    cancelled: list[bool] = []

    class Slow(StubChat):
        async def ainvoke(self, messages: list[BaseMessage]) -> object:
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.append(True)

    def factory(**kwargs: object) -> Slow:
        return Slow(None)

    adapter = ChatCompletionsToolGateway(
        model_name="configured-model",
        api_key=SecretStr("fake"),
        chat_model_factory=factory,
    )
    with pytest.raises(ModelTimeoutError):
        await adapter.generate_step(request().model_copy(update={"timeout_seconds": 0.01}))
    assert cancelled == [True]


@pytest.mark.asyncio
async def test_current_public_block_union_is_not_silently_weakened_for_provider() -> None:
    from work_management_ai.agents.orchestrator.tool_loop_contracts import OrchestratorFinalResponse

    adapter, stub, config = gateway(final_message())
    req = ToolModelRequest[OrchestratorFinalResponse](
        invocation_key="public-schema",
        items=(),
        tools=(),
        response_schema=OrchestratorFinalResponse,
    )
    with pytest.raises(ModelUnavailableError):
        await adapter.generate_step(req)
    assert not config and stub.calls == 0


@pytest.mark.asyncio
async def test_text_observation_is_not_double_json_encoded() -> None:
    adapter, stub, _ = gateway(final_message())
    call = ToolCall(
        call_id="text-read",
        name="automation__preview",
        arguments={"project_reference": "p", "section": None},
    )
    req = request().model_copy(
        update={
            "items": (
                ToolItem(kind="tool_call", call=call),
                ToolItem(
                    kind="tool_result", call_id="text-read", content="Không tìm thấy dữ liệu."
                ),
            )
        }
    )
    await adapter.generate_step(req)
    assert stub.messages is not None
    assert stub.messages[-1].content == "Không tìm thấy dữ liệu."


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("model", "endpoint", "supports_continuation"),
    [
        ("deepseek/deepseek-v4.1-flash-1017", "", False),
        ("deepseek/deepseek-v4.1-flash-1017", "sail-research/fp4", True),
        ("deepseek/deepseek-v4.1-flash-1214", "primalabs/mxfp4", True),
        ("deepseek/deepseek-v4.1-flash-1214", "", True),
        ("deepseek/deepseek-v4.1-flash-1214", "another/endpoint", True),
        ("other/vendor-model", "primalabs/mxfp4", False),
        ("other/vendor-model", "sail-research/fp4", False),
    ],
)
@pytest.mark.parametrize("configured", [False, True], ids=["default", "by_policy"])
async def test_openrouter_uses_typed_completions_and_private_routing(
    monkeypatch: pytest.MonkeyPatch,
    model: str,
    endpoint: str,
    supports_continuation: bool,
    configured: bool,
) -> None:
    from work_management_ai.model_gateway.contracts import ModelMessage, StructuredModelRequest
    from work_management_ai.model_gateway.structured_output import StructuredOutputGateway

    captured: list[dict[str, object]] = []

    async def send(
        client: httpx.AsyncClient, req: httpx.Request, **kwargs: object
    ) -> httpx.Response:
        assert req.url == httpx.URL("https://openrouter.ai/api/v1/chat/completions")
        assert req.headers["Authorization"] == "Bearer router-fixture"
        captured.append(json.loads(req.content))
        batch = len(captured) <= 3
        message: dict[str, object] = {"role": "assistant", "content": '{"text":"ok"}'}
        if batch:
            message.update(
                content=None,
                tool_calls=[
                    {
                        "id": f"call-{index}",
                        "type": "function",
                        "function": {
                            "name": "automation__preview",
                            "arguments": json.dumps({"project_reference": f"project-{index}"}),
                        },
                    }
                    for index in range(2)
                ],
            )
        if len(captured) in (2, 3):
            message["tool_calls"] = [
                {
                    "id": "call-final",
                    "type": "function",
                    "function": {"name": "_submit_final", "arguments": '{"text":"ok"}'},
                }
            ]
        return httpx.Response(
            200,
            request=req,
            json={
                "id": "chatcmpl-test",
                "object": "chat.completion",
                "created": 0,
                "model": model,
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "tool_calls" if batch else "stop",
                        "message": message,
                    }
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 3, "total_tokens": 13},
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    credential = SecretStr("router-fixture")
    reasoning: dict[str, Literal["low", "on"]] = (
        {"native_tool_calling": "low", "structured_proposal_only": "on"} if configured else {}
    )
    native = ChatCompletionsToolGateway(
        model_name=model,
        api_key=credential,
        provider="openrouter",
        openrouter_endpoint=endpoint,
        openrouter_reasoning_by_policy=reasoning,
    )
    structured = StructuredOutputGateway(
        model_name=model,
        api_key=credential,
        provider="openrouter",
        openrouter_endpoint=endpoint,
        openrouter_reasoning_by_policy=reasoning,
    )
    native_request = request().model_copy(
        update={"model_policy": "native_tool_calling", "parallel_tool_calls": True}
    )
    native_result = await native.generate_step(native_request)
    continued_items = (
        *native_request.items,
        *(ToolItem(kind="tool_call", call=call) for call in native_result.tool_calls),
        *(
            ToolItem(kind="tool_result", call_id=call.call_id, content={"status": "ok"})
            for call in native_result.tool_calls
        ),
        ToolItem(kind="message", role="developer", content="Repair the rejected tool call."),
    )
    final_result = await native.generate_step(
        native_request.model_copy(update={"items": continued_items})
    )
    final_without_tools = await native.generate_step(
        native_request.model_copy(
            update={"items": continued_items, "tools": (), "parallel_tool_calls": False}
        )
    )
    structured_result = await structured.generate_structured(
        StructuredModelRequest(
            invocation_key="specialist-fixture",
            messages=(ModelMessage(role="user", content="Return the typed answer."),),
            output_schema=Answer,
            timeout_seconds=5,
            model_policy="structured_proposal_only",
        )
    )

    assert [call.call_id for call in native_result.tool_calls] == ["call-0", "call-1"]
    assert (
        final_result.final
        == final_without_tools.final
        == structured_result.parsed
        == Answer(text="ok")
    )
    assert final_result.tool_calls == ()
    assert final_result.usage == ModelUsage(10, 3)
    assert native_result.model_ref == structured_result.model_ref == f"openrouter:{model}"
    assert len(captured) == 4
    for candidate, body in zip(
        (
            native_request,
            native_request.model_copy(update={"items": continued_items}),
            native_request.model_copy(
                update={"items": continued_items, "tools": (), "parallel_tool_calls": False}
            ),
        ),
        captured[:3],
        strict=True,
    ):
        assert native.openrouter_payload(candidate) == body
        assert native.input_payload(candidate) == {
            key: body[key] for key in ("model", "messages", "tools")
        }
    assert captured[0]["max_tokens"] == 120
    expected_routing: dict[str, object] = {
        "require_parameters": True,
        "data_collection": "deny",
        "zdr": True,
    }
    if endpoint:
        expected_routing["only"] = [endpoint]
    for payload in captured:
        assert payload["model"] == model
        assert payload["provider"] == expected_routing
        assert "model_policy" not in payload
        assert "max_completion_tokens" not in payload
        assert "parallel_tool_calls" not in payload
    disabled = {"enabled": False}
    enabled = {"effort": "low", "exclude": True}
    continuation = enabled if configured and supports_continuation else disabled
    assert [payload["reasoning"] for payload in captured] == [
        enabled if configured else disabled,
        continuation,
        continuation,
        {"enabled": True, "exclude": True} if configured else disabled,
    ]
    for payload in captured[:2]:
        assert "response_format" not in payload
        functions = [
            tool["function"] for tool in cast(list[dict[str, dict[str, object]]], payload["tools"])
        ]
        assert [function["name"] for function in functions] == [
            "automation__preview",
            "_submit_final",
        ]
        assert all(function["strict"] is True for function in functions)
        schema = cast(dict[str, object], functions[1]["parameters"])
        assert schema["required"] == ["text"]
        assert schema["additionalProperties"] is False
    final_only = captured[2]
    assert "response_format" not in final_only
    declarations = cast(list[dict[str, dict[str, object]]], final_only["tools"])
    assert [tool["function"]["name"] for tool in declarations] == ["_submit_final"]
    assert "tools" not in captured[3]
    assert cast(dict[str, object], captured[3]["response_format"])["type"] == "json_schema"


@pytest.mark.asyncio
async def test_openrouter_rejects_final_tool_mixed_with_an_action() -> None:
    adapter, _, _ = gateway(
        AIMessage(
            content="",
            tool_calls=[
                {"name": "_submit_final", "args": {"text": "valid"}, "id": "final"},
                {"name": "automation__preview", "args": {"project_reference": "a"}, "id": "read"},
            ],
            response_metadata={"finish_reason": "tool_calls"},
            usage_metadata={"input_tokens": 20, "output_tokens": 5, "total_tokens": 25},
        ),
        provider="openrouter",
    )
    with pytest.raises(ModelInvalidOutputError) as exc:
        await adapter.generate_step(request())
    assert type(exc.value) is ModelInvalidOutputError
    assert exc.value.usage == ModelUsage(20, 5)


@pytest.mark.asyncio
@pytest.mark.parametrize("final_only", [False, True], ids=["tool-loop", "final-only"])
async def test_openrouter_final_tool_schema_error_can_be_repaired(final_only: bool) -> None:
    adapter, stub, _ = gateway(
        AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "_submit_final",
                    "args": {"text": ["private-value"], "private-field": "private-value"},
                    "id": "invalid-final",
                },
            ],
            response_metadata={"finish_reason": "tool_calls"},
            usage_metadata={"input_tokens": 20, "output_tokens": 5, "total_tokens": 25},
        ),
        provider="openrouter",
    )
    req = request()
    with pytest.raises(ModelInvalidToolCallsError) as caught:
        await adapter.generate_step(req)
    error = caught.value
    assert error.reason == "final_arguments"
    assert error.code == "TOOL_ARGUMENTS_INVALID"
    assert error.usage == ModelUsage(20, 5)
    assert set(error.schema_issues) == {("text", "string_type"), ("?", "extra_forbidden")}

    stub.outcome = AIMessage(
        content="",
        tool_calls=[{"name": "_submit_final", "args": {"text": "repaired"}, "id": "new-final"}],
        response_metadata={"finish_reason": "tool_calls"},
    )
    result = await adapter.generate_step(
        req.model_copy(
            update={"items": (*req.items, *error.items), "tools": () if final_only else req.tools}
        )
    )
    assert result.final == Answer(text="repaired")
    assert result.tool_calls == ()
    assert "response_format" not in stub.binding
    assert stub.messages is not None
    call, observation = stub.messages[-2:]
    assert isinstance(call, AIMessage)
    assert call.tool_calls[0]["name"] == "_submit_final"
    assert call.tool_calls[0]["id"] == "invalid-final"
    assert call.tool_calls[0]["args"] == {}
    assert isinstance(observation, ToolMessage) and observation.tool_call_id == "invalid-final"
    assert json.loads(str(observation.content)) == {
        "status": "REJECTED",
        "safe_code": "TOOL_ARGUMENTS_INVALID",
        "issues": [{"field": field, "rule": rule} for field, rule in error.schema_issues],
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("with_web_tools", [True, False], ids=["tool-loop", "final-only"])
async def test_openrouter_retrieve_final_wire_format(
    monkeypatch: pytest.MonkeyPatch, with_web_tools: bool
) -> None:
    evidence_id = "029a4dd8-44ae-4b26-bb21-d78383635855"
    final_json = json.dumps(
        {
            "decision": "ANSWER",
            "answer_mode": "SUMMARY",
            "summary": {
                "claims": [
                    {
                        "text": "Release notes describe Python 3.13.",
                        "evidence_ids": [evidence_id],
                        "quote": None,
                    },
                ],
                "limitations": [],
                "insufficient_evidence": False,
            },
            "question": None,
        }
    )
    captured: list[dict[str, object]] = []

    async def send(
        client: httpx.AsyncClient, req: httpx.Request, **kwargs: object
    ) -> httpx.Response:
        captured.append(json.loads(req.content))
        message: dict[str, object] = {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call-final",
                    "type": "function",
                    "function": {"name": "_submit_final", "arguments": final_json},
                }
            ],
        }
        return httpx.Response(
            200,
            request=req,
            json={
                "id": "chatcmpl-test",
                "object": "chat.completion",
                "created": 0,
                "model": "configured-model",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "tool_calls",
                        "message": message,
                    }
                ],
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    adapter = ChatCompletionsToolGateway(
        model_name="configured-model",
        api_key=SecretStr("router-fixture"),
        provider="openrouter",
        openrouter_endpoint="sail-research/fp4",
    )
    tools = (
        ToolSchema(
            reference="web.search@1",
            description="Search the web",
            input_contract=WebSearchInput,
        ),
        ToolSchema(
            reference="web.read_pages@1",
            description="Read public pages",
            input_contract=WebReadPagesInput,
        ),
    )
    search = ToolCall(call_id="call-search", name="web__search", arguments={"query": "Python 3.13"})
    result = await adapter.generate_step(
        ToolModelRequest[RetrieveFinalResponse](
            invocation_key="retrieve.step:2",
            items=(
                ToolItem(kind="message", role="user", content="Summarize the Python 3.13 release."),
                ToolItem(kind="tool_call", call=search),
                ToolItem(
                    kind="tool_result",
                    call_id=search.call_id,
                    content={"untrusted_data": [{"evidence_id": evidence_id}]},
                ),
            ),
            tools=tools if with_web_tools else (),
            response_schema=RetrieveFinalResponse,
        )
    )
    (payload,) = captured
    declarations = cast(list[dict[str, dict[str, object]]], payload["tools"])
    functions = {row["function"]["name"]: row["function"] for row in declarations}
    assert set(functions) == (
        {"web__search", "web__read_pages", "_submit_final"} if with_web_tools else {"_submit_final"}
    )
    assert all(function["strict"] is True for function in functions.values())
    assert "response_format" not in payload
    assert result.final is not None and result.final.summary is not None
    assert str(result.final.summary.claims[0].evidence_ids[0]) == evidence_id
    assert result.tool_calls == ()


class Preview:
    def __init__(self) -> None:
        self.parts: list[tuple[int, str]] = []
        self.aborted = False

    async def append(self, block_index: int, text: str) -> None:
        self.parts.append((block_index, text))

    async def flush(self) -> None:
        pass

    async def abort(self) -> None:
        self.aborted = True

    async def keep_text(self) -> str | None:
        raise AssertionError("the gateway cannot commit preview text")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("ending", "aborted"),
    [(None, False), (None, True), ("\n\nRất vui được gặp bạn.", False), ("ệ" * 10_888, True)],
    ids=["tool-selected", "tool-with-dsml", "short-answer", "answer-longer-than-preview"],
)
async def test_markdown_stream_preserves_final_decision_when_preview_stops(
    ending: str | None,
    aborted: bool,
) -> None:
    from collections.abc import AsyncIterator

    from langchain_core.messages import AIMessageChunk

    from work_management_ai.agents.orchestrator.tool_loop_contracts import ModelFinalResponse
    from work_management_ai.model_gateway.answer_preview import answer_preview_scope

    preview = Preview()

    class StreamingChat(StubChat):
        def bind_tools(self, tools: list[dict[str, object]], **kwargs: object) -> "StreamingChat":
            assert tools
            assert "response_format" not in kwargs
            assert kwargs["stream_usage"] is True
            return self

        async def astream(self, messages: list[BaseMessage]) -> AsyncIterator[AIMessageChunk]:
            yield AIMessageChunk(content="**Chào Lâm!**")
            assert preview.parts == [(0, "**Chào Lâm!**")]
            if ending is None:
                if aborted:
                    yield AIMessageChunk(content="<\uff5cDS")
                    yield AIMessageChunk(content='ML\uff5c invoke name="delegate_agent">')
                yield AIMessageChunk(
                    content="",
                    tool_call_chunks=[
                        {
                            "name": "automation__preview",
                            "args": '{"project_reference":"p1"}',
                            "id": "c1",
                            "index": 0,
                        }
                    ],
                    response_metadata={"finish_reason": "tool_calls"},
                )
                yield AIMessageChunk(content="Suppressed tool commentary")
            else:
                yield AIMessageChunk(
                    content=ending,
                    response_metadata={"finish_reason": "stop"},
                )

    stub = StreamingChat(AssertionError("preview should use astream"))

    def factory(**_: object) -> StreamingChat:
        return stub

    adapter = ChatCompletionsToolGateway(
        model_name="configured-model",
        api_key=SecretStr("fake-key"),
        chat_model_factory=factory,
    )
    req = ToolModelRequest[ModelFinalResponse](
        invocation_key="turn-1.step-1",
        items=request().items,
        tools=request().tools,
        response_schema=ModelFinalResponse,
        text_to_final=ModelFinalResponse.from_markdown,
    )
    with answer_preview_scope(preview, ModelFinalResponse):
        result = await adapter.generate_step(req)
    if ending is None:
        assert result.tool_call and result.tool_call.name == "automation__preview"
        assert result.final is None
        assert result.commentary is None
        assert preview.aborted is aborted
        assert preview.parts == [(0, "**Chào Lâm!**")]
    else:
        assert result.final and result.final.blocks[0].text == "**Chào Lâm!**" + ending
        assert preview.aborted is aborted
        if not aborted:
            assert preview.parts == [(0, "**Chào Lâm!**"), (0, ending)]


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["openai", "openrouter"])
async def test_only_native_final_text_streams_before_schema_validation(
    provider: Literal["openai", "openrouter"],
) -> None:
    from collections.abc import AsyncIterator

    from langchain_core.messages import AIMessageChunk

    from work_management_ai.agents.orchestrator.tool_loop_contracts import ModelFinalResponse
    from work_management_ai.model_gateway.answer_preview import answer_preview_scope

    preview = Preview()

    class StreamingChat(StubChat):
        def bind(self, **kwargs: object) -> "StreamingChat":
            assert kwargs["stream_usage"] is True
            return self

        async def astream(self, messages: list[BaseMessage]) -> AsyncIterator[AIMessageChunk]:
            yield AIMessageChunk(content='{"outcome":"ANSWER","summary":"Private summary",')
            assert preview.parts == []
            yield AIMessageChunk(content='"blocks":[{"kind":"text","text":"Xin')
            assert preview.parts == [(0, "Xin")]
            yield AIMessageChunk(content=r"\n\uD83D")
            assert "".join(text for _, text in preview.parts) == "Xin\n"
            yield AIMessageChunk(
                content=r'\uDE00"}],"artifact_state":"NONE","stop_reason":"DONE"}',
                response_metadata={"finish_reason": "stop"},
                usage_metadata={"input_tokens": 20, "output_tokens": 5, "total_tokens": 25},
            )
            # Providers can repeat finish reason and usage in a trailing metadata chunk.
            yield AIMessageChunk(
                content="",
                response_metadata={"finish_reason": "stop"},
                usage_metadata={"input_tokens": 20, "output_tokens": 5, "total_tokens": 25},
            )

    stub = StreamingChat(AssertionError("eligible request should use astream"))

    def factory(**_: object) -> StreamingChat:
        return stub

    adapter = ChatCompletionsToolGateway(
        model_name="configured-model",
        api_key=SecretStr("fake-key"),
        provider=provider,
        chat_model_factory=factory,
    )
    req = ToolModelRequest[ModelFinalResponse](
        invocation_key="turn-1.step-2",
        items=request().items,
        tools=(),
        response_schema=ModelFinalResponse,
    )
    with answer_preview_scope(preview, ModelFinalResponse):
        measured = adapter.input_payload(req)
        assert "response_format" in measured and "tools" not in measured
        result = await adapter.generate_step(req)
    assert not preview.aborted
    assert "".join(text for _, text in preview.parts) == "Xin\n😀"
    assert result.final and result.final.blocks[0].text == "Xin\n😀"
    assert result.usage == ModelUsage(20, 5)
    assert stub.calls == 0

    guarded = Preview()
    stub.outcome = (
        AIMessage(
            content="",
            tool_calls=[
                {"id": "preview-final", "name": "_submit_final", "args": result.final.model_dump()}
            ],
        )
        if provider == "openrouter"
        else AIMessage(content=result.final.model_dump_json())
    )
    with answer_preview_scope(guarded, ModelFinalResponse):
        await adapter.generate_step(req.model_copy(update={"tools": request().tools}))
    assert not guarded.parts
    assert stub.calls == 1


def test_preview_extractor_ignores_other_blocks_and_rejects_ambiguous_prefixes() -> None:
    from work_management_ai.model_gateway.answer_preview import AnswerTextExtractor

    extractor = AnswerTextExtractor()
    assert extractor.feed('{"outcome":"NEEDS_INPUT","blocks":[{"kind":"question","text":"Why') == ()
    extractor = AnswerTextExtractor()
    assert (
        extractor.feed(
            '{"outcome":"ANSWER","summary":"hidden","blocks":[{"kind":"work_evidence","text":"summary"},'
        )
        == ()
    )
    assert extractor.feed('{"kind":"text","text":"Actual') == ((1, "Actual"),)

    with pytest.raises(ValueError):
        AnswerTextExtractor().feed('{"blocks":[{"kind":"text","text":"Result')
    with pytest.raises(ValueError):
        AnswerTextExtractor().feed('{"outcome":"ANSWER","blocks":[{"text":"out of order')
    with pytest.raises(ValueError):
        AnswerTextExtractor().feed('{"outcome":"ANSWER","outcome":"ANSWER","blocks":[]}')

    with pytest.raises(ValueError):
        AnswerTextExtractor().feed(
            '{"outcome":"NEEDS_INPUT","outcome":"ANSWER","blocks":[{"kind":"text","text":"No'
        )
    extractor = AnswerTextExtractor()
    assert extractor.feed('{"outcome":"ANSWER","blocks":[{"kind":"work_evidence",') == ()
    with pytest.raises(ValueError):
        extractor.feed(r'"k\u0069nd":"text","text":"Unverified evidence')


@pytest.mark.asyncio
@pytest.mark.parametrize("valid", [True, False])
async def test_dsml_cannot_supply_or_override_native_arguments(valid: bool) -> None:
    from work_management_ai.agents.orchestrator.tool_loop_contracts import ModelFinalResponse

    adapter, stub, _ = gateway(
        AIMessage(
            content='<\uff5cDSML\uff5c invoke name="delegate_agent">{"project_reference":"other"}',
            tool_calls=[
                {
                    "id": "native-1",
                    "name": "automation__preview",
                    "args": {"project_reference": "p1"} if valid else {},
                }
            ],
            response_metadata={"finish_reason": "tool_calls"},
        ),
        provider="openrouter",
    )
    req = ToolModelRequest[ModelFinalResponse](
        invocation_key="turn-1.step-1",
        items=request().items,
        tools=request().tools,
        response_schema=ModelFinalResponse,
        text_to_final=ModelFinalResponse.from_markdown,
    )
    if not valid:
        with pytest.raises(ModelInvalidToolCallsError):
            await adapter.generate_step(req)
        return
    result = await adapter.generate_step(req)
    assert stub.calls == 1
    assert result.final is None and result.commentary is None
    assert result.tool_calls == (
        ToolCall(
            call_id="native-1", name="automation__preview", arguments={"project_reference": "p1"}
        ),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [True, False])
async def test_dsml_tool_markup_is_never_published_as_markdown(stream: bool) -> None:
    from collections.abc import AsyncIterator
    from contextlib import nullcontext

    from langchain_core.messages import AIMessageChunk

    from work_management_ai.agents.orchestrator.tool_loop_contracts import ModelFinalResponse
    from work_management_ai.model_gateway.answer_preview import answer_preview_scope

    pieces = [
        "Status\n<",
        "\uff5cDS",
        "ML\uff5c calls>",
        '<\uff5cDSML\uff5c invoke name="delegate_agent">',
    ]
    preview = Preview()

    class StreamingChat(StubChat):
        async def astream(self, messages: list[BaseMessage]) -> AsyncIterator[AIMessageChunk]:
            for part in pieces:
                yield AIMessageChunk(content=part)
            yield AIMessageChunk(
                content="",
                response_metadata={"finish_reason": "stop"},
                usage_metadata={"input_tokens": 5, "output_tokens": 7, "total_tokens": 12},
            )

    stub = StreamingChat(
        AIMessage(
            content="".join(pieces),
            usage_metadata={"input_tokens": 5, "output_tokens": 7, "total_tokens": 12},
        )
    )

    def factory(**_: object) -> StreamingChat:
        return stub

    adapter = ChatCompletionsToolGateway(
        model_name="configured-model",
        api_key=SecretStr("fake-key"),
        chat_model_factory=factory,
    )
    req = ToolModelRequest[ModelFinalResponse](
        invocation_key="turn-1.step-1",
        items=request().items,
        tools=(),
        response_schema=ModelFinalResponse,
        text_to_final=ModelFinalResponse.from_markdown,
    )
    scope = answer_preview_scope(preview, ModelFinalResponse) if stream else nullcontext()
    with scope, pytest.raises(ModelInvalidOutputError) as error:
        await adapter.generate_step(req)
    assert error.value.usage == ModelUsage(5, 7)
    assert error.value.content_error == "tool_markup"
    if stream:
        assert preview.aborted
        assert "".join(text for _, text in preview.parts) == "Status\n"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("finish", "tokens", "expected", "reason"),
    [
        ("stop", 0, ModelEmptyResponseError, "empty_completion"),
        ("error", 0, ModelUnavailableError, "provider_error"),
        ("length", 0, ModelInvalidOutputError, "output_limit"),
        ("stop", 10, ModelInvalidOutputError, "missing_final_call"),
        ("content_filter", 0, ModelInvalidOutputError, "content_filter"),
    ],
)
async def test_openrouter_no_decision_through_sdk(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    finish: str,
    tokens: int,
    expected: type[Exception],
    reason: str,
) -> None:
    async def send(
        client: httpx.AsyncClient, req: httpx.Request, **kwargs: object
    ) -> httpx.Response:
        return httpx.Response(
            200,
            request=req,
            json={
                "id": "chatcmpl-test",
                "object": "chat.completion",
                "created": 0,
                "model": "test",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": finish,
                        "message": {"role": "assistant", "content": None},
                    }
                ],
                "usage": {
                    "prompt_tokens": 10,
                    "completion_tokens": tokens,
                    "total_tokens": 10 + tokens,
                },
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    adapter = ChatCompletionsToolGateway(
        model_name="test", api_key=SecretStr("fixture"), provider="openrouter"
    )
    with pytest.raises(expected) as caught:
        await adapter.generate_step(request())
    assert type(caught.value) is expected
    if isinstance(caught.value, ModelInvalidOutputError):
        assert caught.value.reason == reason
    assert getattr(caught.value, "usage", None) == ModelUsage(10, tokens)
    assert reason in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("message", "reason"),
    [
        (AIMessage(content="private-body"), "invalid_json"),
        (AIMessage(content='{"private-key":"private-value"}'), "final_schema"),
        (
            AIMessage(content="", response_metadata={"finish_reason": "private-code"}),
            "unexpected_finish",
        ),
        (
            AIMessage(
                content="",
                invalid_tool_calls=[
                    {"name": "private-name", "args": "private-args", "error": "private-report"}
                ],
            ),
            "malformed_tool_call",
        ),
        (
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "private-id",
                        "name": "automation__preview",
                        "args": {"project_reference": 123},
                    }
                ],
            ),
            "tool_arguments",
        ),
    ],
)
async def test_diagnostics_exclude_model_values(
    caplog: pytest.LogCaptureFixture, message: AIMessage, reason: str
) -> None:
    adapter, _, _ = gateway(message)
    with pytest.raises(ModelInvalidOutputError) as caught:
        await adapter.generate_step(request())
    assert f"reason={reason}" in caplog.text
    if reason == "malformed_tool_call":
        assert caught.value.reason == reason
    assert "private-" not in caplog.text + str(caught.value.schema_issues)
    assert "đào tạo" not in caplog.text


@pytest.mark.asyncio
async def test_zero_filled_by_sdk_is_not_confirmation_of_empty_completion() -> None:
    adapter, _, _ = gateway(
        AIMessage(
            content="",
            response_metadata={"finish_reason": "stop", "token_usage": {"prompt_tokens": 10}},
            usage_metadata={"input_tokens": 10, "output_tokens": 0, "total_tokens": 10},
        ),
        provider="openrouter",
    )
    with pytest.raises(ModelInvalidOutputError):
        await adapter.generate_step(request())


@pytest.mark.asyncio
async def test_model_alias_disables_measurement_even_on_repair() -> None:
    message = final_message()
    message.response_metadata["model_name"] = "provider-alias"
    adapter, _, _ = gateway(message)
    result = await adapter.generate_step(request())
    assert result.model_changed and result.model_ref == "openai:configured-model"
    assert "provider-alias" not in result.model_dump_json()
    message.content = "invalid"
    with pytest.raises(ModelInvalidOutputError) as invalid:
        await adapter.generate_step(request())
    assert invalid.value.model_changed


@pytest.mark.asyncio
async def test_request_budget_checks_actual_route_and_request_format(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from work_management_ai.model_gateway import deepseek_counter
    from work_management_ai.runtime.request_budget import MeasurementUnavailable

    model = deepseek_counter.MODEL
    route = f"openrouter:{model}"
    payloads: list[dict[str, object]] = []

    class TestCounter:
        def __init__(self, directory: Path) -> None:
            assert directory == tmp_path

        def count(self, payload: dict[str, object]) -> int:
            payloads.append(payload)
            return 1000

    monkeypatch.setattr(deepseek_counter, "DeepSeekCounter", TestCounter)

    def adapter(
        name: str = model,
        provider: Literal["openai", "openrouter"] = "openrouter",
        factory: Callable[..., object] | None = None,
    ) -> ChatCompletionsToolGateway:
        return ChatCompletionsToolGateway(
            model_name=name,
            provider=provider,
            api_key=SecretStr("offline"),
            openrouter_endpoint=deepseek_counter.ENDPOINT,
            openrouter_reasoning_by_policy={"native_tool_calling": "low"},
            tokenizer_assets=tmp_path,
            chat_model_factory=factory,
        )

    native = adapter()
    for transport, pin in (
        (native, model),
        (native, "openrouter:alias"),
        (native, f"openai:{model}"),
        (adapter("alias"), "openrouter:alias"),
        (adapter(provider="openai"), f"openai:{model}"),
        (adapter(factory=object), route),
    ):
        assert await transport.request_budget(Answer, model_ref=pin, window=1_048_576) is None

    def parse(text: str) -> Answer:
        return Answer(text=text)

    req = request().model_copy(
        update=dict(model_policy="native_tool_calling", text_to_final=parse, max_output_tokens=None)
    )
    budget = await native.request_budget(Answer, model_ref=route, window=1_048_576)
    assert budget and budget.measure(req) == 1000
    assert payloads == [native.input_payload(req)]
    invalid: tuple[dict[str, object], ...] = (
        {"model_policy": None},
        {"text_to_final": None},
        {"max_output_tokens": 120},
        {"parallel_tool_calls": True},
        {"response_schema": ProjectRead},
    )
    for changes in invalid:
        other = await native.request_budget(Answer, model_ref=route, window=1_048_576)
        assert other
        with pytest.raises(MeasurementUnavailable):
            other.measure(req.model_copy(update=changes))
        assert other.disabled_reason == "COUNTER_UNAVAILABLE"
    assert len(payloads) == 1 and budget.enabled_for(model)


@pytest.mark.asyncio
async def test_native_oversized_group_reports_only_counts_and_keeps_usage() -> None:
    adapter, _, _ = gateway(
        AIMessage(
            content="",
            tool_calls=[
                {
                    "id": f"private-id-{i}",
                    "name": "automation__preview",
                    "args": {"project_reference": f"private-value-{i}"},
                }
                for i in range(5)
            ],
            response_metadata={"finish_reason": "tool_calls"},
            usage_metadata={"input_tokens": 20, "output_tokens": 5, "total_tokens": 25},
        )
    )
    req = request()
    with pytest.raises(ModelInvalidToolCallsError) as caught:
        await adapter.generate_step(req)
    error = caught.value
    assert error.code == "TOOL_BATCH_LIMIT"
    assert error.usage == ModelUsage(20, 5)
    (feedback,) = error.items
    assert feedback.kind == "message" and feedback.role == "developer"
    assert isinstance(feedback.content, str)
    assert json.loads(feedback.content) == {
        "status": "REJECTED",
        "safe_code": "TOOL_BATCH_LIMIT",
        "max_calls_per_response": 4,
        "proposed_calls": 5,
        "dispatched": 0,
    }
    next_adapter, stub, _ = gateway(final_message())
    repaired = await next_adapter.generate_step(
        req.model_copy(update={"items": (*req.items, feedback)})
    )
    assert repaired.final == Answer(text="20 nhân viên")
    assert stub.messages and "private-" not in str(stub.messages)


@pytest.mark.asyncio
async def test_invalid_content_block_is_distinct_from_tool_markup(
    caplog: pytest.LogCaptureFixture,
) -> None:
    adapter, _, _ = gateway(
        AIMessage(
            content=[{"type": "unsupported", "text": "private-payload"}],
            usage_metadata={"input_tokens": 5, "output_tokens": 7, "total_tokens": 12},
        )
    )
    with pytest.raises(ModelInvalidOutputError) as error:
        await adapter.generate_step(request())
    assert error.value.content_error == "content_shape"
    assert error.value.usage == ModelUsage(5, 7)
    assert "reason=content_shape" in caplog.text
    assert "private-payload" not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "raw",
    [
        AIMessage(content='{"answer":"Đã đọc"}'),
        AIMessage(content="{answer: 'Đã đọc'}"),
        AIMessage(content='{"result":"Đã đọc" "confidence":0.95}'),
        AIMessage(content='{"text":"Đã đọc",  }'),
        AIMessage(content='{"result":"Đã đọc","confidence":0.9}'),
        AIMessage(content='{"type":"answer","value":"Đã đọc"}'),
        AIMessage(content=[{"type": "answer", "value": "Đã đọc"}]),
    ],
)
async def test_answer_envelope_uses_one_request(raw: AIMessage) -> None:
    from work_management_ai.agents.orchestrator.tool_loop_contracts import ModelFinalResponse

    adapter, stub, _ = gateway(raw)
    result = await adapter.generate_step(
        ToolModelRequest[ModelFinalResponse](
            invocation_key="answer",
            items=request().items,
            tools=(),
            response_schema=ModelFinalResponse,
            text_to_final=ModelFinalResponse.from_markdown,
        )
    )
    assert result.final == ModelFinalResponse.from_markdown("Đã đọc")
    assert stub.calls == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body",
    [
        '{"answer":"private","answer":"other"}',
        '{"answer":"private","answer":"other",}',
        '{"answer":"private}',
        '{"answer":"private" garbage}',
        '{"answer":"private","tool_calls":}',
        '{"answer":"private"}{"answer":"other"}',
        '{"answer":"private","tool_calls":[]}',
        '{"answer":"private","citations":[]}',
        '{"result":"private","confidence":true}',
        '{"result":"private","confidence":NaN}',
        '{"answer":"private"',
        '{"answer":null}',
        '{"answer":"  "}',
        '{"answer":"private"} trailing',
        '{"unsupported":"private"}',
        r'{"answer":"\ud800"}',
        r'{"answer":"\u003c\uff5cDSML\uff5c private"}',
    ],
)
async def test_invalid_envelope_is_rejected_without_leaking_content(
    body: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from work_management_ai.agents.orchestrator.tool_loop_contracts import ModelFinalResponse

    adapter, _, _ = gateway(
        AIMessage(
            content=body, usage_metadata={"input_tokens": 5, "output_tokens": 7, "total_tokens": 12}
        )
    )
    with pytest.raises(ModelInvalidOutputError) as error:
        await adapter.generate_step(
            ToolModelRequest[ModelFinalResponse](
                invocation_key="answer",
                items=request().items,
                tools=(),
                response_schema=ModelFinalResponse,
                text_to_final=ModelFinalResponse.from_markdown,
            )
        )
    assert error.value.content_error == ("tool_markup" if "DSML" in body else "content_shape")
    assert error.value.usage == ModelUsage(5, 7)
    assert "private" not in caplog.text + str(error.value)


@pytest.mark.asyncio
async def test_streamed_envelope_waits_for_validation() -> None:
    from collections.abc import AsyncIterator

    from langchain_core.messages import AIMessageChunk

    from work_management_ai.agents.orchestrator.tool_loop_contracts import ModelFinalResponse
    from work_management_ai.model_gateway.answer_preview import answer_preview_scope

    class StreamingChat(StubChat):
        async def astream(self, messages: list[BaseMessage]) -> AsyncIterator[AIMessageChunk]:
            for part in ["  {", '"answer":"Đã đọc', '",}']:
                yield AIMessageChunk(content=part)

    def factory(**_: object) -> StreamingChat:
        return StreamingChat(None)

    adapter = ChatCompletionsToolGateway(
        model_name="configured-model",
        api_key=SecretStr("fake-key"),
        chat_model_factory=factory,
    )
    preview = Preview()
    with answer_preview_scope(preview, ModelFinalResponse):
        result = await adapter.generate_step(
            ToolModelRequest[ModelFinalResponse](
                invocation_key="answer",
                items=request().items,
                tools=(),
                response_schema=ModelFinalResponse,
                text_to_final=ModelFinalResponse.from_markdown,
            )
        )
    assert result.final and result.final.summary == "Đã đọc"
    assert preview.aborted and not preview.parts


@pytest.mark.asyncio
async def test_native_json_recovery_validates_original_output_contract() -> None:
    adapter, stub, _ = gateway(AIMessage(content="{text: 'Đã đọc'}"))
    result = await adapter.generate_step(request())
    assert result.final == Answer(text="Đã đọc")
    assert stub.calls == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body",
    [
        "{text:'ok',extra:true}",
        "{text:'ok',text:'overwritten'}",
        "{text:'ok'",
        "{text:'ok}",
        "{text:'ok', missing:}",
        "{text:'" + "a" * 65_536 + "'}",
    ],
)
async def test_native_json_recovery_rejects_lossy_or_invalid_output(body: str) -> None:
    adapter, _, _ = gateway(AIMessage(content=body))
    with pytest.raises(ModelInvalidOutputError):
        await adapter.generate_step(request())


@pytest.mark.asyncio
async def test_recoverable_final_cannot_be_mixed_with_native_tool_calls() -> None:
    adapter, _, _ = gateway(
        AIMessage(
            content="{text:'ok'}",
            tool_calls=[
                {"name": "automation__preview", "args": {"project_reference": "p1"}, "id": "c1"}
            ],
        )
    )
    with pytest.raises(ModelInvalidOutputError):
        await adapter.generate_step(request())


@pytest.mark.asyncio
async def test_work_set_handle_can_be_null_for_strict_provider() -> None:
    registry = ToolRegistry.from_resources(
        (("work_management_ai.tools.delegation", "delegate.v2.yaml"),)
    )
    (base,) = registry.candidate_schemas(("delegate_agent@2",))
    schema = filtered_delegate_v2_tool_schema(
        base,
        allowed_specialists=((AgentId.WORK_INTELLIGENCE, "Check work."),),
        allow_evidence_sets=True,
    )
    adapter, stub, _ = gateway(final_message())
    await adapter.generate_step(request().model_copy(update={"tools": (schema,)}))
    tools = cast(list[dict[str, object]], stub.binding["tools"])
    function = cast(dict[str, object], tools[0]["function"])
    parameters = cast(dict[str, object], function["parameters"])
    properties = cast(dict[str, dict[str, object]], parameters["properties"])
    assert "evidence_set_ref" in cast(list[str], parameters["required"])
    assert properties["evidence_set_ref"]["anyOf"] == [
        {"type": "string", "format": "uuid"},
        {"type": "null"},
    ]
    assert schema.input_contract is not None
    body = dict(
        agent_id="work_intelligence",
        objective="Check progress",
        expected_result="Report",
        context_ref_ids=[],
        constraints=[],
    )
    assert (
        schema.input_contract.model_validate({**body, "evidence_set_ref": None}).model_dump(
            mode="json"
        )
        == body
    )


@pytest.mark.asyncio
async def test_openrouter_work_risk_schema_tracks_last_successful_group() -> None:
    from evaluations.skills.ablation.work_live import checkout

    loop, reads = checkout(resource="agent.v1_7.yaml")
    tasks = "work__read_project_tasks"
    adapter, stub, _ = gateway(
        AIMessage(
            content="",
            tool_calls=[
                {
                    "name": tasks,
                    "id": "provider-call",
                    "args": {
                        "project_id": str(reads.project_ref.resource_id),
                        "investigation": {
                            "assessment": "START",
                            "source_call_id": None,
                            "unresolved": "Which tasks have scores?",
                            "expected_gain": "Identify tasks",
                        },
                    },
                }
            ],
            response_metadata={"finish_reason": "tool_calls"},
            usage_metadata={"input_tokens": 20, "output_tokens": 5, "total_tokens": 25},
        ),
        provider="openrouter",
    )
    # Inspect the second provider request before returning a final answer.
    original = stub.ainvoke

    async def respond(messages: list[BaseMessage]) -> object:
        if stub.calls:
            stub.outcome = AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "_submit_final",
                        "id": "finish",
                        "args": {
                            "question_kind": "EVIDENCE",
                            "sources": [tasks],
                            "exhaustive": True,
                            "limitations": [],
                            "requested_handoff": None,
                            "clarification_question": None,
                        },
                    }
                ],
                response_metadata={"finish_reason": "tool_calls"},
                usage_metadata={"input_tokens": 30, "output_tokens": 5, "total_tokens": 35},
            )
        return await original(messages)

    from unittest.mock import patch

    with patch.object(stub, "ainvoke", side_effect=respond):
        result = await loop.run(adapter)
    assert result.stop_reason == "WORK_INVESTIGATION_VERIFIED"
    assert stub.calls == 2
    tools = cast(list[dict[str, dict[str, object]]], stub.binding["tools"])
    tool = next(t["function"] for t in tools if t["function"]["name"] == "risk__read")
    assert tool["strict"] is True
    schema = json.dumps(tool["parameters"])
    assert "R1.1" in schema and "ADVANCED" in schema and "NO_GAIN" in schema
    assert "START" not in schema and "provider-call" not in schema


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ('{"decision":{"_answer":"Đã rõ."}}', "answer"),
        ('{"decision":{"automation__preview":{"project_reference":"p1"}}}', "tool"),
        ('{"decision":{"_answer":"a","_answer":"b"}}', "invalid"),
        ('{"decision":{"_answer":"a","automation__preview":{}}}', "invalid"),
        ('{"decision":{"unknown":{}}}', "invalid"),
        ('{"decision":{"automation__preview":{}}}', "invalid"),
    ],
)
async def test_single_decision_repair_validates_the_selected_contract(
    content: str, expected: str
) -> None:
    from work_management_ai.agents.orchestrator.tool_loop_contracts import ModelFinalResponse

    adapter, stub, _ = gateway(
        AIMessage(content=content, response_metadata={"finish_reason": "stop"}),
        provider="openrouter",
        model_name="deepseek/deepseek-v4.1-flash-1214",
    )
    req = ToolModelRequest[ModelFinalResponse](
        invocation_key="turn-1.repair",
        items=request().items,
        tools=request().tools,
        response_schema=ModelFinalResponse,
        text_to_final=ModelFinalResponse.from_markdown,
        single_decision_repair=True,
    )
    if expected == "invalid":
        with pytest.raises(ModelInvalidOutputError):
            await adapter.generate_step(req)
    else:
        result = await adapter.generate_step(req)
        if expected == "tool":
            (call,) = result.tool_calls
            assert call.name == "automation__preview"
            assert call.arguments == {"project_reference": "p1"}
            assert result.final is None
        else:
            assert result.final == ModelFinalResponse.from_markdown("Đã rõ.")
            assert not result.tool_calls
    assert stub.calls == 1 and "response_format" in stub.binding


@pytest.mark.asyncio
@pytest.mark.parametrize("repair", [False, True])
async def test_1214_text_and_schema_envelope(
    monkeypatch: pytest.MonkeyPatch, repair: bool, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    from work_management_ai.agents.orchestrator.tool_loop_contracts import ModelFinalResponse
    from work_management_ai.model_gateway.deepseek_counter import AUTO_1214, DeepSeekCounter

    profile = AUTO_1214
    captured: list[dict[str, object]] = []

    async def send(
        client: httpx.AsyncClient, req: httpx.Request, **kwargs: object
    ) -> httpx.Response:
        captured.append(json.loads(req.content))
        return httpx.Response(
            200,
            request=req,
            json={
                "object": "chat.completion",
                "id": "chatcmpl-demo",
                "created": 0,
                "model": profile.model,
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {
                            "role": "assistant",
                            "content": '{"decision":{"_answer":"OK"}}' if repair else "OK",
                        },
                    }
                ],
                "usage": {"prompt_tokens": 12, "completion_tokens": 2, "total_tokens": 14},
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    req = ToolModelRequest[ModelFinalResponse](
        invocation_key="check",
        items=request().items,
        tools=request().tools,
        response_schema=ModelFinalResponse,
        text_to_final=ModelFinalResponse.from_markdown,
        single_decision_repair=repair,
        model_policy=profile.policy,
        max_output_tokens=None,
    )
    adapter = ChatCompletionsToolGateway(
        model_name=profile.model,
        api_key=SecretStr("offline"),
        provider="openrouter",
        openrouter_reasoning_by_policy={profile.policy: "low"},
        tokenizer_assets=tmp_path,
    )
    with caplog.at_level(logging.INFO):
        assert (
            await adapter.request_budget(
                ModelFinalResponse, model_ref=f"openrouter:{profile.model}", window=profile.window
            )
            is None
        )
    assert "ROUTES_UNVERIFIED" in caplog.text
    await adapter.generate_step(req)
    assert captured == [adapter.openrouter_payload(req)]
    assert ("response_format" in captured[0]) is repair
    assert ("tools" in captured[0]) is not repair
    assert "max_tokens" not in captured[0]
    (tmp_path / "chat_template.jinja").write_text("invalid")
    with pytest.raises(ValueError, match="digest"):
        DeepSeekCounter(tmp_path, profile)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "provider,code,error_type,overflow",
    [
        ("openrouter", 400, "context_length_exceeded", True),
        ("openrouter", 401, "context_length_exceeded", False),
        ("openrouter", 403, "context_length_exceeded", False),
        ("openrouter", 400, "max_tokens_exceeded", False),
        ("openrouter", 400, None, False),
        ("openrouter", 400, "invalid_request", False),
        ("openrouter", "context_length_exceeded", None, False),
        ("openai", "context_length_exceeded", None, True),
        ("openai", "invalid_json_schema", "context_length_exceeded", False),
    ],
)
async def test_only_structured_context_overflow_is_recoverable(
    monkeypatch: pytest.MonkeyPatch,
    provider: Literal["openai", "openrouter"],
    code: str | int,
    error_type: str | None,
    overflow: bool,
) -> None:
    from work_management_ai.model_gateway.errors import (
        ModelContextOverflowError,
        ModelRequestRejectedError,
    )

    attempts = 0

    async def reject(
        client: httpx.AsyncClient, req: httpx.Request, **kwargs: object
    ) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(
            code if isinstance(code, int) else 400,
            request=req,
            json={
                "error": {
                    "code": code,
                    "metadata": {"error_type": error_type},
                    "message": "private context_length_exceeded",
                }
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "send", reject)
    adapter = ChatCompletionsToolGateway(
        model_name="test", api_key=SecretStr("offline"), provider=provider
    )
    with pytest.raises(ModelRequestRejectedError) as caught:
        await adapter.generate_step(request())
    assert isinstance(caught.value, ModelContextOverflowError) is overflow
    assert "private" not in "".join(traceback.format_exception(caught.value))
    assert attempts == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("finish", "tokens", "reason"),
    [("stop", 285, "empty_visible_answer"), ("length", 8192, "output_limit")],
)
async def test_reasoning_only_markdown_is_rejected_with_usage(
    finish: str, tokens: int, reason: str, caplog: pytest.LogCaptureFixture
) -> None:
    from work_management_ai.agents.orchestrator.tool_loop_contracts import ModelFinalResponse

    adapter, stub, _ = gateway(
        AIMessage(
            content="",
            response_metadata={"finish_reason": finish},
            usage_metadata={
                "input_tokens": 10,
                "output_tokens": tokens,
                "output_token_details": {"reasoning": tokens},
                "total_tokens": 10 + tokens,
            },
        ),
        provider="openrouter",
    )
    with pytest.raises(ModelInvalidOutputError) as error:
        await adapter.generate_step(
            ToolModelRequest[ModelFinalResponse](
                invocation_key="answer",
                items=request().items,
                tools=(),
                response_schema=ModelFinalResponse,
                text_to_final=ModelFinalResponse.from_markdown,
            )
        )
    assert error.value.usage == ModelUsage(10, tokens)
    assert f"reason={reason}" in caplog.text
    assert error.value.reason == reason
    assert stub.calls == 1


@pytest.mark.asyncio
async def test_work_request_is_strict_and_scoped_to_eligible_work() -> None:
    registry = ToolRegistry.from_resources(
        (("work_management_ai.tools.delegation", "delegate.v2.yaml"),)
    )
    (base,) = registry.candidate_schemas(("delegate_agent@2",))
    for agent in (AgentId.WORK_INTELLIGENCE, AgentId.RISK):
        schema = filtered_delegate_v2_tool_schema(
            base, allowed_specialists=((agent, "Read evidence."),), allow_work_request=True
        )
        adapter, stub, _ = gateway(final_message())
        await adapter.generate_step(request().model_copy(update={"tools": (schema,)}))
        tools = cast(list[dict[str, Any]], stub.binding["tools"])
        params = tools[0]["function"]["parameters"]
        if agent == AgentId.RISK:
            assert "work_request" not in params["properties"]
            continue
        assert "work_request" in params["required"]
        assert {"type": "null"} in params["properties"]["work_request"]["anyOf"]
        scope = params["$defs"]["WorkAnswerRequest"]
        assert not scope["additionalProperties"]
        assert set(scope["required"]) == set(scope["properties"])
        fields = scope["properties"]
        titles = fields["completion_task_titles"]
        assert {option["type"] for option in titles["anyOf"]} == {"array", "null"}
        title = fields["completion_task_title"]
        assert {option["type"] for option in title["anyOf"]} == {"string", "null"}
        assert all(
            field["type"] == "boolean"
            for name, field in fields.items()
            if name not in ("completion_task_title", "completion_task_titles")
        )


@pytest.mark.asyncio
async def test_empty_visible_final_is_distinct_from_bad_schema(
    caplog: pytest.LogCaptureFixture,
) -> None:
    from work_management_ai.agents.orchestrator.tool_loop_contracts import ModelFinalResponse

    adapter, stub, _ = gateway(
        AIMessage(
            content="  ",
            response_metadata={"finish_reason": "stop"},
            usage_metadata={"input_tokens": 7257, "output_tokens": 460, "total_tokens": 7717},
        ),
        provider="openrouter",
    )
    req = ToolModelRequest[ModelFinalResponse](
        invocation_key="final-only",
        items=request().items,
        tools=(),
        response_schema=ModelFinalResponse,
        text_to_final=ModelFinalResponse.from_markdown,
    )
    with pytest.raises(ModelInvalidOutputError) as rejected:
        await adapter.generate_step(req)
    assert stub.calls == 1
    assert rejected.value.usage and rejected.value.usage.output_tokens == 460
    assert rejected.value.schema_issues == (("text", "empty_visible_answer"),)
    assert "reason=empty_visible_answer" in caplog.text
