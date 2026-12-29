"""Full worker turns through the OpenRouter adapter with an offline chat transport."""

import json
import os
from typing import Any, cast
from unittest.mock import AsyncMock, Mock

import pytest
from langchain_core.messages import AIMessage
from pydantic import BaseModel, SecretStr

from tests import parallel_t0 as baseline
from tests.parallel_t4 import MODES
from work_management_ai.model_gateway.chat_completions_tools import ChatCompletionsToolGateway
from work_management_ai.model_gateway.deepseek_counter import MODEL_1214
from work_management_ai.model_gateway.tool_contracts import ToolModelRequest, ToolModelResponse

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.skipif(os.getenv("RUN_POSTGRES_INTEGRATION") != "1", reason="PostgreSQL opt-in"),
]


class OfflineScript(baseline.Script):
    async def generate_step[T: BaseModel](
        self, request: ToolModelRequest[T]
    ) -> ToolModelResponse[T]:
        decision = self.decision(request)
        calls = [
            dict(name=call["name"], args=call["arguments"], id=call["call_id"])
            for call in decision.get("tool_calls", ())
        ]
        final = decision.get("final", "")
        if request.single_decision_repair:
            (retry,) = calls
            final = json.dumps({"decision": {retry["name"]: retry["args"]}})
            calls = []
        elif isinstance(final, dict):
            calls.append(dict(name="_submit_final", args=cast(dict[str, Any], final), id="finish"))
            final = ""
        response = AIMessage(
            content=final,
            tool_calls=calls,
            response_metadata={"finish_reason": "tool_calls" if calls else "stop"},
            usage_metadata={"input_tokens": 500, "output_tokens": 80, "total_tokens": 580},
        )
        chat = Mock()
        binding = (
            chat.bind
            if request.single_decision_repair
            or (not request.tools and request.text_to_final is not None)
            else chat.bind_tools
        )
        binding.return_value.ainvoke = AsyncMock(return_value=response)
        gateway = ChatCompletionsToolGateway(
            provider="openrouter",
            model_name=MODEL_1214,
            api_key=SecretStr("offline"),
            chat_model_factory=Mock(return_value=chat),
        )
        result = await gateway.generate_step(request)
        if request.single_decision_repair:
            # The adapter generates a new call ID for the structured retry.
            self.repaired_ids[decision["tool_calls"][0]["call_id"]] = result.tool_calls[0].call_id
        return result


@pytest.mark.parametrize("case", MODES)
@pytest.mark.parametrize("mode", "ABC")
async def test_full_turn(monkeypatch: pytest.MonkeyPatch, case: str, mode: str) -> None:
    monkeypatch.setattr(baseline, "Script", OfflineScript)
    await baseline.main(
        comparison=case,
        parallel="mixed" if mode != "A" else "",
        grouped_sequential=mode == "B",
    )


async def test_disabled_pair_recovers_with_one_decision(monkeypatch: pytest.MonkeyPatch) -> None:
    class PrematurePair(OfflineScript):
        expected_repairs = 1

        def reset(self, case: str) -> None:
            super().reset(case)
            # Propose the final two targets together before the two legal single calls.
            self.steps.insert(-2, ("WB", "R1"))

    monkeypatch.setattr(baseline, "Script", PrematurePair)
    await baseline.main(comparison="work-risk")
