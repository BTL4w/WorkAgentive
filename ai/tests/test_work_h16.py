"""Offline replay of the quoted-title review through the installed OpenRouter client."""

import csv
import json
from collections import Counter
from hashlib import sha256
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr

from evaluations.skills.ablation.work_h12 import LineReview, apply_lines
from evaluations.skills.ablation.work_h13 import Arm, request_for
from evaluations.skills.ablation.work_h13_cases import H15_CASES, prepare
from work_management_ai.model_gateway.answer_text import unique_fields
from work_management_ai.model_gateway.chat_completions_tools import ChatCompletionsToolGateway
from work_management_ai.model_gateway.errors import ModelInvalidOutputError

ROOT = Path(__file__).resolve().parents[1] / "evaluations" / "skills"
CASE = next(case for case in H15_CASES if case.key == "quoted")
MODEL = "deepseek/deepseek-v4.1-flash-1214"


ROUTES = {
    "primalabs/mxfp4": ("PrimaLabs", "mxfp4"),
    "wafer/us": ("Wafer", "mxfp4"),
    "ornn/fp8": ("Ornn", "fp8"),
    "morph/fp8": ("Morph", "fp8"),
}


async def _decode(
    monkeypatch: pytest.MonkeyPatch,
    arm: Arm,
    arguments: str,
    *,
    endpoint: str = "primalabs/mxfp4",
    request_hash: str | None = None,
    control_hash: str | None = None,
) -> LineReview:
    # Inject only the HTTP envelope. The SDK, LangChain and Work gateway decode as usual.
    async def send(
        client: httpx.AsyncClient, req: httpx.Request, **kwargs: object
    ) -> httpx.Response:
        assert req.url == httpx.URL("https://openrouter.ai/api/v1/chat/completions")
        if request_hash is not None:
            # Recreate the experiment's transport envelope before returning the fixture.
            payload = json.loads(req.content)
            route = payload["provider"]
            assert route["only"] == [endpoint]
            route["allow_fallbacks"] = False
            payload["max_tokens"] = 8192
            if control_hash is not None:
                route["max_price"] = {"prompt": 0.05, "completion": 0.38, "request": 0}
                assert (
                    sha256(json.dumps(payload, ensure_ascii=False).encode()).hexdigest()
                    == request_hash
                )
                # Normalizing only the endpoint and price ceiling must recover H15 C.
                route["only"] = ["primalabs/mxfp4"]
            route["max_price"] = {"prompt": 0.022, "completion": 0.11, "request": 0}
            digest = sha256(json.dumps(payload, ensure_ascii=False).encode()).hexdigest()
            assert digest == (control_hash or request_hash)
        call = {
            "id": "call-fixture",
            "type": "function",
            "function": {"name": "_submit_final", "arguments": arguments},
        }
        return httpx.Response(
            200,
            request=req,
            json={
                "id": "chatcmpl-fixture",
                "object": "chat.completion",
                "created": 0,
                "model": MODEL,
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "tool_calls",
                        "message": {"role": "assistant", "content": None, "tool_calls": [call]},
                    }
                ],
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    gateway = ChatCompletionsToolGateway(
        model_name=MODEL,
        provider="openrouter",
        openrouter_endpoint=endpoint,
        api_key=SecretStr("offline"),
    )
    result = await gateway.generate_step(request_for(prepare(CASE), CASE.question, arm))
    assert not result.tool_calls and isinstance(result.final, LineReview)
    return result.final


@pytest.mark.asyncio
@pytest.mark.parametrize("filename", ["work-h16-quoted.jsonl", "work-h16-1-providers.jsonl"])
async def test_h16_observed_arguments_survive_the_client_unchanged(
    monkeypatch: pytest.MonkeyPatch,
    filename: str,
) -> None:
    with (ROOT / "work-h15-grid.csv").open(encoding="utf-8", newline="") as source:
        hashes = {
            r["arm"]: r["request_sha256"] for r in csv.DictReader(source) if r["case"] == CASE.key
        }
    comparison = filename == "work-h16-1-providers.jsonl"
    records = (ROOT / filename).read_text(encoding="utf-8").splitlines()
    assert len(records) == (40 if comparison else 8)
    counts: Counter[str] = Counter()
    for line in records:
        row = json.loads(line)
        assert row["case"] == CASE.key and row["model"] == MODEL
        endpoint = row["endpoint"] if comparison else "primalabs/mxfp4"
        counts[endpoint] += 1
        assert row["trial"] == counts[endpoint]
        if comparison:
            assert (row["provider"], row["quantization"]) == ROUTES[endpoint]
            assert row["arm"] == "H15C" and row["h15c_sha256"] == hashes["H15C"]
        else:
            assert row["request_sha256"] == hashes[row["arm"]]
        assert row["status"] == 200 and row["finish_reason"] == "tool_calls"
        args = row["http_arguments"]
        wire = json.loads(args, object_pairs_hook=unique_fields)
        assert row["langchain_invalid"] == 0 and row["langchain_calls"] == [wire]
        decision = await _decode(
            monkeypatch,
            row["arm"],
            args,
            endpoint=endpoint,
            request_hash=row["request_sha256"],
            control_hash=row.get("h15c_sha256"),
        )
        assert decision.model_dump(mode="json") == row["decision"] == wire
        if "rejected" in row:
            with pytest.raises(ValueError) as caught:
                apply_lines(prepare(CASE), decision)
            assert str(caught.value) == row["rejected"]
            assert row["rejected"] in {"WORK_REVIEW_OVERLAPPING_EDITS", "WORK_REVIEW_UNBOUND_EDIT"}
        else:
            assert apply_lines(prepare(CASE), decision).blocks[0].text == row["answer"]
    if comparison:
        assert counts == dict.fromkeys(ROUTES, 10)


@pytest.mark.asyncio
@pytest.mark.parametrize("quote", [r"\"", r"\u0022", '"'], ids=["escaped", "unicode", "invalid"])
async def test_h16_quote_encoding_controls(monkeypatch: pytest.MonkeyPatch, quote: str) -> None:
    line = (ROOT / "work-h16-quoted.jsonl").read_text(encoding="utf-8").splitlines()[0]
    row = json.loads(line)
    args = json.loads(row["http_arguments"])
    replacement = 'Việc In tem "Kệ A" đang thực hiện.'
    args["corrections"][0]["replacement"] = replacement
    encoded = json.dumps(args, ensure_ascii=False).replace(r"\"", quote)
    if quote == '"':
        with pytest.raises(ModelInvalidOutputError):
            await _decode(monkeypatch, row["arm"], encoded)
    else:
        decision = await _decode(monkeypatch, row["arm"], encoded)
        assert apply_lines(prepare(CASE), decision).blocks[0].text == replacement
