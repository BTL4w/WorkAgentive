"""H27. Review a named completed task after handoff and history reduction."""

import asyncio
from dataclasses import replace
from datetime import timedelta
from uuid import UUID

from evaluations.skills.ablation import work_h15_helium as helium
from evaluations.skills.ablation import work_h24 as h24
from evaluations.skills.ablation import work_h26 as h26
from evaluations.skills.ablation.orchid import OrchidReads
from work_management_ai.agents.orchestrator.prompts.conversation_v1 import SCORE_PROMPT_VERSION
from work_management_ai.agents.orchestrator.tool_loop_contracts import ModelFinalResponse
from work_management_ai.agents.orchestrator.work_projection import WorkEvidenceProjection
from work_management_ai.agents.orchestrator.work_review import WorkReview
from work_management_ai.agents.work_intelligence.tool_loop import WorkInvestigation
from work_management_ai.model_gateway.mock import MockModelGateway
from work_management_ai.model_gateway.tool_contracts import ToolCall, ToolItem
from work_management_ai.runtime.delegation import work_delegation_output
from work_management_ai.runtime.tool_pipeline import tool_output_limit, tool_output_size_bytes
from work_management_ai.tools.delegation.contracts import DelegateAgentOutputV2, WorkAnswerRequest

SIZES = {"last": 24, "large": 60}
DRAFTS = {
    "verified": "Có 3/{total} việc đã hoàn thành. Chốt quy tắc ghi nhận giao dịch đã xong. "
    "Tôi chưa kiểm tra được ngày hoàn tất thực tế.",
    "status": "Có 3/{total} việc đã hoàn thành. Chốt quy tắc ghi nhận giao dịch vẫn đang làm.",
    "deadline": "Có 3/{total} việc đã hoàn thành. "
    "Chốt quy tắc ghi nhận giao dịch hoàn tất ngày 08/12/2026.",
}
CASES = {f"{key}-{draft}": (key, draft) for key in SIZES for draft in DRAFTS}


def prepare(key: str) -> tuple[WorkInvestigation, OrchidReads]:
    turn = h24.Turn(key, MockModelGateway(fixtures={}))
    # Put all completed tasks on the last page. Model backend timestamps and
    # field fingerprints. Long descriptions force the 60-task handoff to shrink.
    tasks = sorted(turn.records.tasks, key=lambda row: row.fields["status"] == "DONE")
    records = replace(
        turn.records,
        tasks=tuple(
            task.model_copy(
                update={
                    "observed_at": task.observed_at + timedelta(microseconds=i + 1),
                    "fields": {**task.fields, "description": "Đ" * 300 if key == "large" else None},
                }
            )
            for i, task in enumerate(tasks)
        ),
    )
    base = turn.base
    reads = OrchidReads(base.handoff.actor, records, task_fingerprints=True)
    goal = base.handoff.model_copy(
        update={
            "project_completion_only": True,
            "brief": base.handoff.brief.model_copy(update={"objective": h26.QUESTION}),
        }
    )
    return WorkInvestigation(goal, base.manifest, reads, base.actor_resolver, reads), reads


async def handoff(key: str) -> DelegateAgentOutputV2:
    work, reads = prepare(key)
    result = await work.run(MockModelGateway(fixtures={}))
    if not reads.scope_ok or len(result.evidence) != SIZES[key] or result.model_attempts_used:
        raise ValueError("H27_INCOMPLETE_HANDOFF")
    result.typed_output["local_date"] = "2026-12-29"
    output = work_delegation_output(UUID(int=27), result)
    if tool_output_size_bytes(output) > tool_output_limit(output):
        raise ValueError("H27_OVERSIZED_HANDOFF")
    return output


def reduced(
    output: DelegateAgentOutputV2,
    *,
    limit: int = 12,
    request: WorkAnswerRequest = h26.REQUEST,
    pinned: tuple[str, ...] = (),
) -> tuple[ToolItem, ...]:
    call = ToolCall(
        name="delegate_agent",
        call_id="work",
        arguments={
            "agent_id": "work_intelligence",
            "work_request": request.model_dump(mode="json"),
            "context_ref_ids": list(pinned),
        },
    )
    projection = WorkEvidenceProjection.for_prompt(SCORE_PROMPT_VERSION)
    view = projection(call.call_id, output.model_dump(mode="json"), output.evidence)
    items = (
        ToolItem(kind="tool_call", call=call),
        ToolItem(kind="tool_result", call_id=call.call_id, content=view),
    )
    visible, dropped = projection.reduce(items, limit)
    if len(dropped) != len(output.evidence) - limit:
        raise ValueError("H27_UNEXPECTED_REDUCTION")
    return visible


def review_case(case: str) -> dict[str, object]:
    key, draft = CASES[case]
    output = asyncio.run(handoff(key))
    review = WorkReview.prepare(
        ModelFinalResponse.from_markdown(DRAFTS[draft].format(total=SIZES[key])),
        reduced(output),
        score_refs=output.evidence,
        locale="vi",
    )
    if not review or review.request != h26.REQUEST:
        raise ValueError("H27_MISSING_REVIEW")
    args = helium.structured_command(
        review.items(h26.QUESTION, focused=True, inline_dates=True), review.schema
    )
    return helium.run_decision(case, args, review.schema, review.apply)


if __name__ == "__main__":
    helium.run_cli(__doc__, CASES, review_case)
