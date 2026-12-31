"""Exercise both real SDK paths against a deterministic local proxy transport."""

import json
import logging

import httpx
import pytest
from pydantic import BaseModel, SecretStr

from work_management_ai.model_gateway.chat_completions_tools import ChatCompletionsToolGateway
from work_management_ai.model_gateway.codex_proxy import TERRA
from work_management_ai.model_gateway.contracts import (
    ModelMessage,
    ModelUsage,
    StructuredModelRequest,
)
from work_management_ai.model_gateway.errors import ModelInvalidOutputError
from work_management_ai.model_gateway.structured_output import StructuredOutputGateway
from work_management_ai.model_gateway.tool_contracts import ToolItem, ToolModelRequest, ToolSchema


class Answer(BaseModel):
    count: int


@pytest.mark.asyncio
@pytest.mark.parametrize("native", [False, True])
@pytest.mark.parametrize("scenario", ["ok", "over_limit", "missing_usage", "wrong_model"])
async def test_proxy_decision(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, native: bool, scenario: str
) -> None:
    caplog.set_level(logging.INFO, logger="work_management_ai.model_gateway.codex_proxy")
    seen: list[str] = []

    async def respond(
        transport: httpx.AsyncHTTPTransport, request: httpx.Request
    ) -> httpx.Response:
        seen.append(str(request.url))
        assert request.headers["authorization"] == "Bearer proxy-only"
        data = json.loads(request.content)
        assert data["model"] == TERRA and data["reasoning_effort"] == "low"
        assert data["max_completion_tokens"] == 12
        assert not data["store"] and "provider" not in data
        assert data["response_format"]["type"] == "json_schema"
        if native:
            assert data["parallel_tool_calls"]
            message = {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": f"call_{i}",
                        "type": "function",
                        "function": {"name": "lookup", "arguments": json.dumps({"count": i})},
                    }
                    for i in (1, 2)
                ],
            }
        else:
            message = {"role": "assistant", "content": '{"count":2}'}
        output = 13 if scenario == "over_limit" else 12
        return httpx.Response(
            200,
            json={
                "id": "test",
                "object": "chat.completion",
                "created": 1,
                "model": "unexpected" if scenario == "wrong_model" else TERRA,
                "choices": [
                    {
                        "message": message,
                        "index": 0,
                        "finish_reason": "tool_calls" if native else "stop",
                    }
                ],
                "usage": None
                if scenario == "missing_usage"
                else {
                    "prompt_tokens": 100,
                    "completion_tokens": output,
                    "total_tokens": 100 + output,
                },
            },
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
    monkeypatch.setenv("OPENAI_API_BASE", "https://unused.invalid/v1")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://unused.invalid/v1")
    key = SecretStr("proxy-only")
    url = "http://127.0.0.1:43210/v1"

    async def execute() -> None:
        if native:
            gateway = ChatCompletionsToolGateway(
                model_name=TERRA, provider="codex_proxy", api_key=key, codex_proxy_url=url
            )
            step = await gateway.generate_step(
                ToolModelRequest[Answer](
                    invocation_key="native",
                    items=(ToolItem(kind="message", role="user", content="private-input"),),
                    tools=(
                        ToolSchema(reference="lookup@1", description="Read", input_contract=Answer),
                    ),
                    parallel_tool_calls=True,
                    max_output_tokens=12,
                    response_schema=Answer,
                )
            )
            assert [c.call_id for c in step.tool_calls] == ["call_1", "call_2"]
            assert step.model_ref == f"codex_proxy:{TERRA}"
            assert step.usage == ModelUsage(100, 12)
        else:
            structured = StructuredOutputGateway(
                model_name=TERRA, provider="codex_proxy", api_key=key, codex_proxy_url=url
            )
            result = await structured.generate_structured(
                StructuredModelRequest(
                    "structured",
                    (ModelMessage("user", "private-input"),),
                    Answer,
                    10,
                    max_output_tokens=12,
                )
            )
            assert result.parsed == Answer(count=2)
            assert result.model_ref == f"codex_proxy:{TERRA}"
            assert result.usage == ModelUsage(100, 12)

    if scenario == "ok":
        await execute()
        assert "estimated_credits=0.0040000" in caplog.text and "latency_ms=" in caplog.text
    else:
        with pytest.raises(ModelInvalidOutputError) as exc:
            await execute()
        if scenario == "over_limit":
            assert exc.value.reason == "output_limit" and exc.value.usage == ModelUsage(100, 13)
    assert seen == [url + "/chat/completions"]
    assert "private-input" not in caplog.text and "proxy-only" not in caplog.text
