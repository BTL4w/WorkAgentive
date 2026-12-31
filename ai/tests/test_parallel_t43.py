"""Check T43 receipts and the development-only proxy probe without network access."""

import json
from decimal import Decimal
from itertools import product
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr

from evaluations.skills.ablation import parallel_t43 as t43
from work_management_ai.model_gateway.errors import (
    ModelRateLimitError,
    ModelUnavailableError,
)

DATA = Path(__file__).parents[1] / "evaluations/skills"


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["ok", "redirect", "limited", "timeout"])
async def test_local_preview(monkeypatch: pytest.MonkeyPatch, outcome: str) -> None:
    model = t43.MODELS[0]
    monkeypatch.setenv("OPENAI_API_BASE", "https://unused.invalid/v1")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://unused.invalid/v1")
    seen: list[str] = []

    async def send(transport: httpx.AsyncHTTPTransport, request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        assert request.headers["authorization"] == "Bearer test-only"
        data = json.loads(request.content)
        assert data["stream"] and data["model"] == model and not data["store"]
        assert data["response_format"]["json_schema"]["strict"]
        if outcome == "timeout":
            raise httpx.ReadTimeout("test", request=request)
        if outcome != "ok":
            return httpx.Response(
                302 if outcome == "redirect" else 429,
                request=request,
                headers={"location": "https://unused.invalid"},
            )
        chunks = (
            '{"outcome":"ANSWER","summary":"OK","blocks":[{"kind":"text","text":"75',
            '%"}],"artifact_state":"NONE","stop_reason":"DONE"}',
        )
        lines: list[str] = []
        for i, content in enumerate(chunks):
            choice = {
                "index": 0,
                "delta": {"role": "assistant", "content": content},
                "finish_reason": "stop" if i else None,
            }
            lines.append(
                "data: "
                + json.dumps(
                    {
                        "object": "chat.completion.chunk",
                        "id": "test",
                        "created": 1,
                        "model": model,
                        "choices": [choice],
                        "usage": {"prompt_tokens": 30, "completion_tokens": 9, "total_tokens": 39}
                        if i
                        else None,
                    }
                )
            )
        lines.append("data: [DONE]")
        return httpx.Response(
            200,
            request=request,
            headers={"content-type": "text/event-stream"},
            text="\n\n".join(lines) + "\n\n",
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    key = SecretStr("test-only")
    if outcome == "ok":
        result = await t43.probe(model, 49101, key)
        assert result["parts"] == 2
        assert (result["input"], result["output"]) == (30, 9)
    else:
        error = {
            "redirect": ModelUnavailableError,
            "limited": ModelRateLimitError,
            "timeout": ModelUnavailableError,
        }
        with pytest.raises(error[outcome]):
            await t43.probe(model, 49101, key)
    assert seen == ["http://127.0.0.1:49101/v1/chat/completions"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("model", "port", "key"),
    [("unknown", 8080, "test"), (t43.MODELS[1], 0, "test"), (t43.MODELS[0], 8080, " ")],
)
async def test_invalid_proxy_settings(model: str, port: int, key: str) -> None:
    with pytest.raises(ValueError, match="Invalid T43"):
        await t43.probe(model, port, SecretStr(key))


def test_context_probes() -> None:
    rows = [
        json.loads(line)
        for line in (DATA / "parallel-agent-t43-context.jsonl").read_text().splitlines()
    ]
    sizes = {10000: 2, 30000: 3, 60000: 4, 100000: 4}
    keys = {(r["model"], r["target"], r["ordered"]) for r in rows}
    assert len(rows) == len(keys) == 16
    assert keys == set(product(t43.MODELS, sizes, [True, False]))
    for r in rows:
        assert abs(r["input"][0] - r["target"]) < 250
        assert r["parallel"] and r["correct"] and r["tools"] == sizes[r["target"]]
        assert r["done"] and r["chunks"] > 1 and r["format"] == "json_schema"
        assert r["valid"] == r["ordered"]


def test_application_receipts() -> None:
    rows = [
        json.loads(line) for line in (DATA / "parallel-agent-t43.jsonl").read_text().splitlines()
    ]
    keys = {(r["mode"], r["case"]): r for r in rows}
    assert len(rows) == len(keys) == len({r["run"] for r in rows}) == 15
    assert len({r["conversation"] for r in rows}) == 12
    models = {"A": "deepseek/deepseek-v4.1-flash-1214", "B": t43.MODELS[0], "C": t43.MODELS[1]}
    for mode, model in models.items():
        assert keys[mode, 3]["conversation"] == keys[mode, 4]["conversation"]
        for case in range(1, 6):
            r = keys[mode, case]
            assert r["model"] == model and r["prompt"] == "orchestrator-tool-loop.v24"
            assert r["open_reservations"] == 0 and r["job"] == "COMPLETED"
            assert r["grade"] in ("pass", "partial", "clarification", "fail")
            assert (r["grade"] != "fail") == (r["stop"] == "ANSWERED") == bool(r["published"])
            assert r["http"] == {"200": r["total_model_requests"]}
            for k in ("input", "output"):
                assert r["http_" + k] == r[k + "_tokens"]
            if mode == "A":
                assert r["cost_receipts"] == r["total_model_requests"] and Decimal(r["usd"]) > 0
            else:
                assert r["cost_receipts"] == 0 and r["usd"] is None
    assert sum(Decimal(r["usd"]) for r in rows if r["mode"] == "A") == Decimal("0.04236824")
    assert [sum(keys[m, c]["grade"] == "pass" for c in range(1, 6)) for m in "ABC"] == [2, 4, 5]
    for mode in "ABC":
        first = keys[mode, 1]
        assert bool(first["overlap_s"]) == first["pair"] == (mode in "AB")
        if mode != "A":
            assert {"work.read_project_dependencies", "work.read_dependency_graph"}.intersection(
                keys[mode, 4]["child_tools"]
            )
