"""Small 1214 calibration probe. Offline by default. Never execute model output."""

import argparse
import json
import math
import os
from collections.abc import Iterator
from itertools import pairwise
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
from pydantic import BaseModel, SecretStr

from work_management_ai.model_gateway.chat_completions_tools import ChatCompletionsToolGateway
from work_management_ai.model_gateway.deepseek_counter import AUTO_1214, DeepSeekCounter
from work_management_ai.model_gateway.tool_contracts import (
    ToolCall,
    ToolItem,
    ToolModelRequest,
    ToolSchema,
)


class Demo(BaseModel):
    text: str


def cases(holdout: bool) -> Iterator[tuple[str, ToolModelRequest[Demo]]]:
    label = "release" if holdout else "review"
    uid = str(UUID(int=98276 if holdout else 58329))
    tools = tuple(
        ToolSchema(
            reference=f"read_{label}_{i}@1",
            description=f"Read sample {i} for {label}.",
            parameters=Demo.model_json_schema(),
            input_contract=Demo,
        )
        for i in range(12)
    )
    for name, text in (
        ("vi", "Lịch triển khai có thay đổi." if holdout else "Kiểm tra tiến độ công việc."),
        ("en", "Inspect the next milestone." if holdout else "Check the previous review."),
        ("json", json.dumps([{label: i, "active": True} for i in range(48)])),
        ("uuid", uid),
        ("long", ("Mô tả công việc " + label + " kiểm tra trước khi bàn giao. ") * 160),
        ("tools", label),
    ):
        items = [
            ToolItem(kind="message", role="system", content="Reply OK. Do not call tools."),
            ToolItem(kind="message", role="user", content=text),
        ]
        if name == "tools":
            call = ToolCall(
                name=tools[0].wire_name, call_id="demo-" + label, arguments={"text": uid}
            )
            items.extend(
                (
                    ToolItem(kind="tool_call", call=call),
                    ToolItem(kind="tool_result", call_id=call.call_id, content={"text": label}),
                )
            )
        yield (
            name,
            ToolModelRequest[Demo](
                invocation_key=label + name,
                items=tuple(items),
                tools=tools if name == "tools" else (),
                response_schema=Demo,
                text_to_final=lambda s: Demo(text=s),
                model_policy="native_tool_calling",
                max_output_tokens=32,
            ),
        )


def metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    errors: list[int] = [
        row["actual"] - row["estimate"] for row in rows if row["actual"] is not None
    ]
    absolute = sorted(map(abs, errors))
    endpoints = [row["provider"] for row in rows if row["provider"]]
    return dict(
        errors=errors,
        missing=len(rows) - len(errors),
        samples=len(rows),
        max_under=max(0, max(errors)) if errors else None,
        p95_absolute=absolute[math.ceil(0.95 * len(errors)) - 1] if errors else None,
        provider_changes=sum(a != b for a, b in pairwise(endpoints)),
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("assets", type=Path)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    counter = DeepSeekCounter(args.assets, AUTO_1214)
    gateway = ChatCompletionsToolGateway(
        model_name=AUTO_1214.model,
        api_key=SecretStr("offline"),
        provider="openrouter",
        openrouter_reasoning_by_policy={"native_tool_calling": "low"},
    )
    for split in ("calibration", "holdout"):
        rows: list[dict[str, Any]] = []
        for name, request in cases(split == "holdout"):
            estimate = counter.count(gateway.input_payload(request))
            row: dict[str, Any] = dict(
                split=split, case=name, estimate=estimate, actual=None, provider=None
            )
            if args.live:
                body: dict[str, Any] = gateway.openrouter_payload(request)
                body["provider"]["max_price"] = {"prompt": 0.1, "completion": 1, "request": 0}
                if len(json.dumps(body).encode()) > 24000:
                    raise ValueError("Demo request too large")
                response = httpx.post(
                    "https://openrouter.ai/api/v1/chat/completions",
                    headers={"Authorization": "Bearer " + os.environ["OPEN_ROUTER_API"]},
                    json=body,
                    timeout=30,
                )
                response.raise_for_status()
                data = response.json()
                usage: dict[str, Any] = data.get("usage") or {}
                row.update(
                    provider=data.get("provider"),
                    cost=usage.get("cost"),
                    model_match=data.get("model") == AUTO_1214.model,
                )
                if row["model_match"]:
                    row["actual"] = usage.get("prompt_tokens")
            rows.append(row)
            print(json.dumps(row), flush=True)
        print(json.dumps(metrics(rows)), flush=True)


if __name__ == "__main__":
    main()
