"""Opt-in T43 development probe through the native gateway and a loopback proxy."""

import argparse
import asyncio
import json
import os
from time import monotonic

from pydantic import SecretStr

from work_management_ai.agents.orchestrator.tool_loop_contracts import ModelFinalResponse
from work_management_ai.model_gateway.answer_preview import answer_preview_scope
from work_management_ai.model_gateway.chat_completions_tools import ChatCompletionsToolGateway
from work_management_ai.model_gateway.codex_proxy import LUNA, TERRA
from work_management_ai.model_gateway.tool_contracts import ToolItem, ToolModelRequest

MODELS = (LUNA, TERRA)


class Preview:
    def __init__(self) -> None:
        self.parts: list[str] = []
        self.aborted = False

    async def append(self, block_index: int, text: str) -> None:
        self.parts.append(text)

    async def flush(self) -> None:
        pass

    async def abort(self) -> None:
        self.aborted = True

    async def keep_text(self) -> str | None:
        return None


async def probe(model: str, port: int, key: SecretStr) -> dict[str, object]:
    if model not in MODELS or not 1 <= port <= 65535 or not key.get_secret_value().strip():
        raise ValueError("Invalid T43 proxy configuration")
    preview = Preview()
    request = ToolModelRequest[ModelFinalResponse](
        invocation_key="t43.preview",
        items=(
            ToolItem(kind="message", role="user", content="Dự án có 8 việc, 6 đã xong."),
            ToolItem(kind="message", role="assistant", content="Đã ghi nhận số liệu."),
            ToolItem(
                kind="message",
                role="user",
                content=(
                    "Tính tỷ lệ hoàn thành. Trả lời bằng một khối text chỉ chứa tỷ lệ "
                    "phần trăm, không có khoảng trắng. Không có thay đổi dữ liệu."
                ),
            ),
        ),
        tools=(),
        response_schema=ModelFinalResponse,
        timeout_seconds=30,
        max_output_tokens=512,
    )
    gateway = ChatCompletionsToolGateway(
        model_name=model,
        api_key=key,
        provider="codex_proxy",
        codex_proxy_url=f"http://127.0.0.1:{port}/v1",
    )
    start = monotonic()
    with answer_preview_scope(preview, ModelFinalResponse):
        result = await gateway.generate_step(request)
    final = result.final
    if (
        result.model_changed
        or not final
        or final.outcome != "ANSWER"
        or final.artifact_state != "NONE"
        or len(final.blocks) != 1
        or final.blocks[0].kind != "text"
        or final.blocks[0].text != "75%"
        or preview.aborted
        or "".join(preview.parts) != final.blocks[0].text
    ):
        raise ValueError("T43 preview or final answer mismatch")
    return {
        "model": model,
        "seconds": round(monotonic() - start, 3),
        "parts": len(preview.parts),
        "input": result.usage.input_tokens if result.usage else None,
        "output": result.usage.output_tokens if result.usage else None,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", required=True, choices=MODELS)
    parser.add_argument("--port", required=True, type=int)
    args = parser.parse_args()
    print(
        json.dumps(asyncio.run(probe(args.live, args.port, SecretStr(os.environ["T43_PROXY_KEY"]))))
    )
