"""Render both S3 prompts offline with the same demo route and history limits."""

import argparse
import asyncio
import json
from pathlib import Path
from statistics import median, quantiles
from time import perf_counter
from unittest.mock import Mock
from uuid import uuid4

from pydantic import SecretStr

from work_management_ai.agents.orchestrator.tool_loop_contracts import ModelFinalResponse
from work_management_ai.evaluation.tool_loop_harness import answer_fixture, make_harness
from work_management_ai.model_gateway import deepseek_counter
from work_management_ai.model_gateway.chat_completions_tools import ChatCompletionsToolGateway
from work_management_ai.model_gateway.deepseek_counter import ENDPOINT, MODEL, DeepSeekCounter
from work_management_ai.runtime.session_history import PriorTurn


async def render(directory: Path, measured: bool, code: str) -> dict:
    runner, value, scope, lease, gateway, store, *_ = make_harness(
        responses=(answer_fixture("OK"),),
        message=(
            "Mã kiểm tra mình đã đưa trong tin nhắn đầu tiên của cuộc trò chuyện này là gì? "
            "Chỉ trả lời bằng mã. Nếu không thấy mã thì trả lời KHÔNG RÕ."
        ),
        prompt_version="orchestrator-tool-loop.v16",
        use_packaged_manifest=True,
        model_ref=MODEL,
    )
    adapter = ChatCompletionsToolGateway(
        model_name=MODEL,
        api_key=SecretStr("offline"),
        provider="openrouter",
        openrouter_endpoint=ENDPOINT,
        openrouter_reasoning_by_policy={"native_tool_calling": "low"},
        tokenizer_assets=directory,
    )
    if measured:
        runner.request_budget = await adapter.request_budget(
            ModelFinalResponse, model_ref=f"openrouter:{MODEL}", window=deepseek_counter.WINDOW
        )
        if runner.request_budget is None:
            raise ValueError("Offline route has no verified counter")
    prior = []
    for index, lines in enumerate((150, 105, 85)):
        previous = scope.model_copy(update={"turn_id": uuid4(), "orchestration_run_id": uuid4()})
        question = await store.put_payload(
            previous,
            {
                "kind": "MESSAGE",
                "role": "user",
                "text": (f"Mã kiểm tra là {code}. " if index == 0 else "")
                + f"Liệt kê các kiện của đợt {index + 1} 🍊.",
            },
            classification="RAW_CONTEXT",
            kind="OBJECTIVE",
            lease=lease,
        )
        summary = "".join(
            f"Kiện {index + 1}-{number + 1} đã được ghi nhận trong danh sách kiểm tra tại kho. "
            "Chưa có thông tin mới từ tổ phụ trách.\n"
            for number in range(lines)
        )
        answer = await store.put_payload(
            previous,
            {"kind": "MESSAGE", "role": "assistant", "text": summary},
            classification="RAW_CONTEXT",
            kind="MODEL_OUTPUT",
            lease=lease,
        )
        prior.append(PriorTurn(scope=previous, request_ref=question, response_ref=answer))
    await runner.run_segment(
        value, scope=scope, checkpoint=None, lease=lease, prior_turns=tuple(prior)
    )
    (request,) = gateway.step_requests
    return adapter.input_payload(request)


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--benchmark", action="store_true", help="Time repeated S3 token counts")
    args = parser.parse_args()
    counter = DeepSeekCounter(args.directory)
    for measured in (False, True):
        payload = await render(args.directory, measured, "CAM-73429")
        retained = "CAM-73429" in json.dumps(payload)
        if retained != measured:
            raise ValueError("Unexpected S3 history projection")
        # Compare a cold count to a repeated measurement and a changed request.
        probe = DeepSeekCounter(args.directory)
        probe.tokenizer = Mock(wraps=probe.tokenizer)
        expected = counter.count(payload)
        if probe.count(payload) != expected or probe.count(payload) != expected:
            raise ValueError("Token count changed on replay")
        if probe.tokenizer.encode.call_count != 1:
            raise ValueError("Repeated projection was encoded twice")
        changed = {**payload, "messages": [*payload["messages"], {"role": "user", "content": "OK"}]}
        probe.count(changed)
        if probe.tokenizer.encode.call_count != 2:
            raise ValueError("Changed projection reused a count")
        if args.benchmark:
            samples: dict[str, list[float]] = {"hit": [], "miss": []}
            # The previous count populated the cache. Every miss repopulates it.
            for index in range(24):
                order = ("hit", "miss") if index % 2 else ("miss", "hit")
                for mode in order:
                    if mode == "miss":
                        counter.clear_cache()
                    start = perf_counter()
                    count = counter.count(payload)
                    samples[mode].append((perf_counter() - start) * 1000)
                    if count != expected:
                        raise ValueError("Inconsistent count during benchmark")
            for mode, times in samples.items():
                p95 = quantiles(times, n=20, method="inclusive")[18]
                print(f"P2,tokens-{expected},{mode},{len(times)},{median(times):.3f},{p95:.3f}")
        print(
            "pilot" if measured else "control",
            len(payload["messages"]),
            expected,
            retained,
        )


if __name__ == "__main__":
    asyncio.run(main())
