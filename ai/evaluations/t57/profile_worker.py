"""Run the local T57 worker with aggregate request counts. Never log payloads."""

import json
import runpy
import time
from collections import Counter

import httpx
import tiktoken

from work_management_ai.model_gateway import codex_proxy

encoding = tiktoken.get_encoding("o200k_base")
proxy_client = codex_proxy.proxy_client


def estimate(value: object) -> int:
    serialized = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return len(encoding.encode_ordinary(serialized))


async def measured(request: httpx.Request) -> None:
    body = json.loads(request.content)
    counts: Counter[str] = Counter()
    for item in body.get("messages", []):
        counts[item["role"]] += estimate(item)
    for key in ("tools", "response_format"):
        if key in body:
            counts[key] = estimate(body[key])
    print(json.dumps({"started": time.time(), "estimated_tokens": counts}), flush=True)


def profiled_client(url: str) -> httpx.AsyncClient:
    client = proxy_client(url)
    client.event_hooks["request"].append(measured)
    return client


if __name__ == "__main__":
    codex_proxy.proxy_client = profiled_client
    runpy.run_module("app.worker", run_name="__main__")
