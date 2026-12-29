"""H25. Replay H24 task pages, then run a standalone review of a synthetic draft."""

import asyncio
import json
from pathlib import Path
from uuid import UUID

from evaluations.skills.ablation import work_h15_helium as helium
from evaluations.skills.ablation import work_h24 as h24
from evaluations.skills.ablation.orchid import OrchidReads
from work_management_ai.agents.orchestrator.prompts.conversation_v1 import SCORE_PROMPT_VERSION
from work_management_ai.agents.orchestrator.tool_loop_contracts import ModelFinalResponse
from work_management_ai.agents.orchestrator.work_projection import WorkEvidenceProjection
from work_management_ai.agents.orchestrator.work_review import WorkReview
from work_management_ai.agents.work_intelligence.tool_loop import WorkInvestigation
from work_management_ai.model_gateway.contracts import ModelUsage
from work_management_ai.model_gateway.mock import MockModelGateway
from work_management_ai.model_gateway.tool_contracts import ToolCall, ToolItem
from work_management_ai.runtime.delegation import work_delegation_output
from work_management_ai.runtime.tool_pipeline import tool_output_limit, tool_output_size_bytes
from work_management_ai.tools.delegation.contracts import DelegateAgentOutputV2

TRACES = Path(__file__).resolve().parents[1] / "work-h24-flow.jsonl"
DRAFTS = {
    "complete": "Đã kiểm tra đủ 10 việc trong phạm vi dự án hiển thị. Cả 10 đã giao, 0 chưa giao.",
    "last": "Đã kiểm tra đủ 24 việc trong phạm vi dự án hiển thị. "
    "23 đã giao, 1 chưa giao là “Kiểm tra quầy 24”.",
    "large": "Đã kiểm tra đủ 60 việc trong phạm vi dự án hiển thị. "
    "59 đã giao, 1 chưa giao là “Dựng màn hình quét mã QR”.",
    "wrong": "Cả 60 công việc trong dự án đều đã được giao, không còn việc chưa giao.",
    "date": "Có 3/10 việc đã xong. Chốt quy tắc ghi nhận giao dịch đã xong. "
    "08/12/2026 là hạn chót. Tôi chưa kiểm tra được ngày hoàn tất thực tế.",
}


DRAFTS["reduced"] = DRAFTS["large"]
DRAFTS["reduced-wrong"] = DRAFTS["wrong"]


def source_case(case: str) -> str:
    return case if case in h24.CASES else "large"


async def handoff(key: str) -> tuple[DelegateAgentOutputV2, ToolCall]:
    # The only date control that reached the Reviewer in H24 was trial 8.
    trace = next(
        row
        for row in map(json.loads, TRACES.read_text().splitlines())
        if row["case"] == key and row["trial"] == (8 if key == "date" else 1)
    )
    fixtures: dict[str, object] = {}
    usage: dict[str, ModelUsage] = {}
    for i, step in enumerate(trace["steps"][2:], 1):
        if step["stage"] == "ModelFinalResponse":
            break
        invocation = f"work_intelligence.vi.step:{i}"
        fixtures[invocation] = {k: v for k, v in step.items() if k in ("tool_calls", "final")}
        usage[invocation] = ModelUsage(**step["usage"])
    gateway = MockModelGateway(fixtures=fixtures, usage_fixtures=usage)
    turn = h24.Turn(key, gateway)
    base = turn.base
    reads = OrchidReads(base.handoff.actor, turn.records)
    call = ToolCall.model_validate(trace["steps"][1]["tool_calls"][0])
    request = call.arguments["work_request"]
    assert isinstance(request, dict)
    goal = base.handoff.model_copy(update={"prefer_task_assignments": request["assignment_status"]})
    work = WorkInvestigation(goal, base.manifest, reads, base.actor_resolver, reads)
    result = await work.run(gateway)
    if (
        not reads.scope_ok
        or sum(r.resource_type == "TASK" for r in result.evidence) != turn.case_data.size
    ):
        raise ValueError("H25_INCOMPLETE_HANDOFF")
    # Freeze the two runtime values that would otherwise vary across CLI replays.
    result.typed_output["local_date"] = "2026-12-29"
    output = work_delegation_output(UUID(int=25), result)
    if tool_output_size_bytes(output) > tool_output_limit(output):
        raise ValueError("H25_OVERSIZED_HANDOFF")
    return output, call


def prepare(case: str) -> WorkReview:
    key = source_case(case)
    output, call = asyncio.run(handoff(key))
    projection = WorkEvidenceProjection.for_prompt(SCORE_PROMPT_VERSION)
    content = projection(call.call_id, output.model_dump(mode="json"), output.evidence)
    items = (
        ToolItem(kind="tool_call", call=call),
        ToolItem(kind="tool_result", call_id=call.call_id, content=content),
    )
    if case in ("reduced", "reduced-wrong"):
        items, dropped = projection.reduce(items, 12)
        if len(dropped) != 48:
            raise ValueError("H25_UNEXPECTED_REDUCTION")
    review = WorkReview.prepare(
        ModelFinalResponse.from_markdown(DRAFTS[case]),
        items,
        score_refs=output.evidence,
        locale="vi",
    )
    if not review or not review.request:
        raise ValueError("H25_MISSING_REVIEW")
    return review


def review_case(case: str) -> dict[str, object]:
    review = prepare(case)
    question = h24.CASES[source_case(case)].question
    items = review.items(question, focused=True, inline_dates=True)
    args = helium.structured_command(items, review.schema)
    return helium.run_decision(case, args, review.schema, review.apply)


if __name__ == "__main__":
    helium.run_cli(__doc__, DRAFTS, review_case)
