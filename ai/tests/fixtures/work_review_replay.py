"""Paired, offline Orchestrator replay. Scripted corrections cannot measure model quality."""

import argparse
import asyncio
import csv
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal, cast

from fixtures.checkout_history import narrative
from fixtures.checkout_t9 import run_checkout
from pydantic import SecretStr

from work_management_ai.agents.orchestrator.prompts.conversation_v1 import (
    CONCISE_PROMPT_VERSION,
    REVIEW_PROMPT_VERSION,
)
from work_management_ai.agents.orchestrator.work_review import WorkAnswerReview
from work_management_ai.model_gateway import deepseek_counter
from work_management_ai.model_gateway.chat_completions_tools import ChatCompletionsToolGateway
from work_management_ai.runtime.contracts import TextResponseBlock
from work_management_ai.schemas.chat_limits import MAX_ASSISTANT_TEXT

# Each entry is a deliberately wrong claim paired with the scripted replacement.
CLAIMS = {
    5: [("COVERAGE", "Chỉ có 3 việc có điểm.", "Đã thấy 3 điểm, còn 7 việc chưa kiểm tra.")],
    7: [
        (
            "PATH",
            "Mọi đường đều đi qua sandbox.",
            "Sandbox bắt buộc và nằm trên 2/3 đường tới nghiệm thu.",
        )
    ],
    8: [
        ("STATUS", "Tất cả đều đang chờ.", "Sandbox và callback đang được thực hiện."),
        (
            "CAUSE",
            "Ngân hàng khiến cả dự án dừng.",
            "Blocker của sandbox có thể ảnh hưởng các việc phía sau.",
        ),
    ],
}
type Scenario = Literal["keep", "edit", "limit"]


@dataclass(frozen=True)
class Measurement:
    case: int
    scenario: Scenario
    draft_chars: int
    v18_stop: str
    v19_stop: str
    v18_requests: int
    v19_requests: int
    tool_calls_each: int
    v18_input_estimate: int | None
    review_input_estimate: int | None
    review_prompt_bytes: int | None
    corrections: int


async def compare(
    case: int, scenario: Scenario, counter: deepseek_counter.DeepSeekCounter | None = None
) -> Measurement:
    """Run two independent stores and require identical pre-review provider inputs."""
    profile = deepseek_counter.AUTO_1214
    wire = ChatCompletionsToolGateway(
        model_name=profile.model,
        api_key=SecretStr("offline"),
        provider="openrouter",
        openrouter_reasoning_by_policy={profile.policy: "low"},
    )
    full_scores = case == 5 and scenario == "keep"
    claims = CLAIMS[case]
    expected = " ".join(fixed for _, _, fixed in claims)
    if full_scores:
        expected = "Đã kiểm tra được điểm của cả 10 việc."
    draft = expected
    edits: list[dict[str, str]] = []
    if scenario == "edit":
        draft = " ".join(quote for _, quote, _ in claims)
        edits = [
            dict(issue=issue, quote=quote, replacement=fixed, call_id="work".ljust(48, "0"))
            for issue, quote, fixed in claims
        ]
    # Match the two v18 report lengths without reusing private prose. Also probe
    # the public character ceiling independently of the normal-length scenarios.
    length = MAX_ASSISTANT_TEXT if scenario == "limit" else len(draft)
    if case == 8 and scenario != "limit":
        length = 5002 if scenario == "keep" else 6240
    padding = ("\n\n" + narrative(length * 2))[: length - len(draft)]
    draft += padding
    expected += padding
    finals = ({"final": draft},)
    extra = () if scenario == "limit" else ({"final": {"corrections": edits}},)
    _, base, _, first, usage = await run_checkout(
        case, CONCISE_PROMPT_VERSION, all_ready=full_scores, finals=finals
    )
    _, trial, _, second, checked = await run_checkout(
        case, REVIEW_PROMPT_VERSION, all_ready=full_scores, finals=(*finals, *extra)
    )
    before = [wire.input_payload(req) for req in base.step_requests]
    after = [wire.input_payload(req) for req in trial.step_requests]
    assert before == after[: len(before)]
    assert usage.total_tool_calls == checked.total_tool_calls
    assert usage.root_model_requests == len(before)
    assert checked.root_model_requests == len(after) == len(before) + len(extra)
    assert first.output.blocks == (TextResponseBlock(text=draft),)
    review_bytes = review_tokens = None
    if scenario == "limit":
        assert second.output.stop_reason == "HISTORY_LIMIT"
        assert second.output.blocks[0].kind == "safe_error"
    else:
        assert second.output.blocks == (TextResponseBlock(text=expected),)
        req = trial.step_requests[-1]
        assert req.response_schema is WorkAnswerReview and not req.tools
        assert isinstance(req.items[-1].content, str)
        review = json.loads(req.items[-1].content)
        assert review["draft"] == draft
        observations = {
            item.call_id: item.content
            for item in base.step_requests[-1].items
            if item.kind == "tool_result"
            and isinstance(item.content, dict)
            and item.content.get("agent_id") in ("work_intelligence", "risk")
        }
        assert review["observations"] == observations
        coverage = next(
            cast(dict[str, Any], data["work_coverage"])
            for data in observations.values()
            if "work_coverage" in data
        )
        assert coverage["returned_by_type"]["TASK"] == 10
        if case == 5:
            assert coverage["visible_task_risk"]["unchecked"] == (0 if full_scores else 7)
        else:
            assert coverage["returned_by_type"]["DEPENDENCY"] == 11
            assert coverage["blocker_exposure"]["completion_rule"] == "ALL_PREDECESSORS_REQUIRED"
        review_bytes = wire.prompt_bytes(req)
        if counter:
            review_tokens = counter.count(after[-1])
    return Measurement(
        case,
        scenario,
        len(draft),
        first.output.stop_reason,
        second.output.stop_reason,
        len(before),
        len(after),
        usage.total_tool_calls,
        sum(counter.count(payload) for payload in before) if counter else None,
        review_tokens,
        review_bytes,
        len(edits),
    )


async def main(assets: Path) -> None:
    counter = deepseek_counter.DeepSeekCounter(assets, deepseek_counter.AUTO_1214)
    rows = [
        asdict(await compare(case, scenario, counter))
        for case in CLAIMS
        for scenario in ("keep", "edit", "limit")
    ]
    writer = csv.DictWriter(sys.stdout, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("assets", type=Path)
    asyncio.run(main(parser.parse_args().assets))
