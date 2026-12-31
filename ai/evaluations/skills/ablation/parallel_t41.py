"""T41. Compare two compact views of the same synthetic Checkout draft."""

import asyncio
import json
from typing import Any, cast
from uuid import UUID

from evaluations.skills.ablation import work_h15_helium as helium
from evaluations.skills.ablation.work_live import checkout
from work_management_ai.agents.orchestrator.tool_loop_contracts import ModelFinalResponse
from work_management_ai.agents.orchestrator.work_projection import WorkEvidenceProjection
from work_management_ai.agents.orchestrator.work_review import WorkReview
from work_management_ai.model_gateway.mock import MockModelGateway
from work_management_ai.model_gateway.tool_contracts import ToolItem
from work_management_ai.runtime.delegation import work_delegation_output

QUESTION = (
    "Tích hợp callback thanh toán nằm trên bao nhiêu đường tới Nghiệm thu thanh toán QR? "
    "Có thể nghiệm thu nếu chưa hoàn thành callback không?"
)
DRAFT = (
    "Mọi đường tới Nghiệm thu thanh toán QR đều đi qua Tích hợp callback thanh toán. "
    "Có thể bỏ qua callback nếu đã có bộ kiểm thử giả lập."
)
CASES = ("joins", "labeled", "counts")


async def prepare(case: str) -> WorkReview:
    if case not in CASES:
        raise ValueError("UNKNOWN_CASE")
    loop, reads = checkout(QUESTION, "agent.v1_7.yaml")
    tools = ["work__read_project_" + name for name in ("tasks", "dependencies", "blockers")]
    calls = [
        {
            "name": tool,
            "call_id": f"page_{i}",
            "arguments": {
                "project_id": str(reads.project_ref.resource_id),
                "investigation": {
                    "assessment": "START",
                    "source_call_id": None,
                    "unresolved": "Which paths are verified?",
                    "expected_gain": "Check project coverage.",
                },
            },
        }
        for i, tool in enumerate(tools)
    ]
    final = {
        "question_kind": "EVIDENCE",
        "sources": tools,
        "exhaustive": True,
        "limitations": [],
        "requested_handoff": None,
        "clarification_question": None,
    }
    result = await loop.run(
        MockModelGateway(
            fixtures={
                "work_intelligence.vi.step:1": {"tool_calls": calls},
                "work_intelligence.vi.step:2": {"final": final},
            }
        )
    )
    if result.stop_reason != "WORK_INVESTIGATION_VERIFIED":
        raise ValueError(result.stop_reason)
    result.typed_output["local_date"] = "2026-12-29"
    output = work_delegation_output(UUID(int=41), result)
    projection = WorkEvidenceProjection.for_prompt("orchestrator-tool-loop.v24")
    view = cast(dict[str, Any], projection("work", output.model_dump(mode="json"), output.evidence))
    paths = view["work_coverage"]["visible_project_paths"]
    items, omitted = projection.reduce(
        (ToolItem(kind="tool_result", call_id="work", content=view),), 5
    )
    data = cast(dict[str, Any], items[0].content)
    summary = data["work_coverage"]
    assert omitted and summary["verified_joins_before_reduction"] == paths["joins"]
    assert summary["verified_paths_before_reduction"]["root_paths"] == paths["root_paths"]
    if case != "counts":
        summary.pop("verified_paths_before_reduction")
    assert all(str(ref.reference_id) not in str(data) for ref in omitted)
    review = WorkReview.prepare(ModelFinalResponse.from_markdown(DRAFT), items, locale="vi")
    if review is None:
        raise ValueError("MISSING_REVIEW")
    return review


def command(case: str, review: WorkReview) -> list[str]:
    system, data = review.items(QUESTION, focused=True, inline_dates=True)
    if case == "joins":
        # Reconstruct the earlier input without the explicit source list.
        payload = json.loads(str(data.content))
        payload.pop("allowed_correction_call_ids")
        system = system.model_copy(
            update={
                "content": str(system.content).removesuffix(
                    "\nFor each correction copy call_id from allowed_correction_call_ids."
                )
            }
        )
        data = data.model_copy(update={"content": json.dumps(payload, ensure_ascii=False)})
    return helium.structured_command((system, data), review.schema)


def review_case(case: str) -> dict[str, object]:
    review = asyncio.run(prepare(case))
    args = command(case, review)
    return helium.run_decision(case, args, review.schema, review.apply)


if __name__ == "__main__":
    helium.run_cli(__doc__, CASES, review_case)
