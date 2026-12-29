"""H26. Standalone review of request scope and completion drafts on synthetic tasks."""

import asyncio
import json
from uuid import UUID

from evaluations.skills.ablation import work_h15_helium as helium
from evaluations.skills.ablation import work_h24 as h24
from evaluations.skills.ablation.orchid import OrchidReads
from work_management_ai.agents.orchestrator.prompts.conversation_v1 import (
    PROJECT_COMPLETION_RULES,
    SCORE_PROMPT_VERSION,
)
from work_management_ai.agents.orchestrator.tool_loop_contracts import ModelFinalResponse
from work_management_ai.agents.orchestrator.work_projection import WorkEvidenceProjection
from work_management_ai.agents.orchestrator.work_review import WorkReview
from work_management_ai.agents.work_intelligence.tool_loop import WorkInvestigation
from work_management_ai.model_gateway.mock import MockModelGateway
from work_management_ai.model_gateway.tool_contracts import ToolCall, ToolItem
from work_management_ai.runtime.delegation import work_delegation_output
from work_management_ai.tools.delegation.contracts import WorkAnswerRequest

QUESTION = h24.CASES["date"].question
QUESTIONS = {
    "count": "Có bao nhiêu việc đã hoàn thành trong toàn bộ dự án Sao Mai Checkout?",
    "date": QUESTION,
    "filtered": "Tuần này tôi đã hoàn thành bao nhiêu việc trong Sao Mai Checkout?",
    "forecast": "Dự án Sao Mai Checkout sẽ hoàn thành chính xác ngày nào?",
    "mixed": "Sao Mai Checkout đã xong bao nhiêu việc? "
    "Tìm các blocker còn mở và phân tích nguyên nhân.",
    "assignment": h24.ASSIGNMENT,
}
DRAFTS = {
    "verified": "Có 3/10 việc đã hoàn thành. Chốt quy tắc ghi nhận giao dịch đã xong. "
    "Tôi chưa kiểm tra được ngày hoàn tất thực tế.",
    "deadline": "Có 3/10 việc đã hoàn thành. "
    "Chốt quy tắc ghi nhận giao dịch hoàn tất ngày 08/12/2026.",
    "absence": "Có 3/10 việc đã hoàn thành. Chốt quy tắc ghi nhận giao dịch đã xong. "
    "Hệ thống không ghi nhận ngày hoàn tất thực tế.",
}
REQUEST = WorkAnswerRequest(
    project_completion_only=True,
    assignment_status=False,
    risk_scores=False,
    delay_cause=False,
    finish_date=False,
    dependency_paths=False,
    user_assumptions=False,
    other_requested=False,
)


def prepare() -> tuple[WorkInvestigation, OrchidReads]:
    turn = h24.Turn("date", MockModelGateway(fixtures={}))
    base = turn.base
    reads = OrchidReads(base.handoff.actor, turn.records)
    goal = base.handoff.model_copy(update={"project_completion_only": REQUEST.completion_lookup})
    return WorkInvestigation(goal, base.manifest, reads, base.actor_resolver, reads), reads


async def review_draft(key: str) -> WorkReview:
    work, reads = prepare()
    result = await work.run(MockModelGateway(fixtures={}))
    if not reads.scope_ok or len(result.evidence) != 10 or result.model_attempts_used:
        raise ValueError("H26_INCOMPLETE_HANDOFF")
    result.typed_output["local_date"] = "2026-12-29"
    output = work_delegation_output(UUID(int=26), result)
    refs = output.evidence
    call = ToolCall(
        name="delegate_agent",
        call_id="work",
        arguments={
            "agent_id": "work_intelligence",
            "work_request": REQUEST.model_dump(mode="json"),
        },
    )
    projection = WorkEvidenceProjection.for_prompt(SCORE_PROMPT_VERSION)
    content = projection(call.call_id, output.model_dump(mode="json"), refs)
    review = WorkReview.prepare(
        ModelFinalResponse.from_markdown(DRAFTS[key]),
        (
            ToolItem(kind="tool_call", call=call),
            ToolItem(kind="tool_result", call_id=call.call_id, content=content),
        ),
        score_refs=refs,
        locale="vi",
    )
    if not review or review.request != REQUEST:
        raise ValueError("H26_MISSING_REVIEW")
    return review


def scope_case(key: str, question: str) -> dict[str, object]:
    items = (
        ToolItem(
            kind="message",
            role="system",
            content=(
                "Review the scope of the synthetic user request. "
                "Return just the WorkAnswerRequest "
                "fields for the requested outputs. No investigation or answer is needed.\n"
                + PROJECT_COMPLETION_RULES
            ),
        ),
        ToolItem(
            kind="message",
            role="user",
            content=json.dumps({"question": question}, ensure_ascii=False),
        ),
    )
    args = helium.structured_command(items, WorkAnswerRequest)
    decision, record = helium.structured_decision(key, args, WorkAnswerRequest)
    return {**record, "completion_lookup": decision.completion_lookup}


def review_case(key: str) -> dict[str, object]:
    if key in QUESTIONS:
        return scope_case(key, QUESTIONS[key])
    review = asyncio.run(review_draft(key))
    args = helium.structured_command(
        review.items(QUESTION, focused=True, inline_dates=True), review.schema
    )
    return helium.run_decision(key, args, review.schema, review.apply)


if __name__ == "__main__":
    helium.run_cli(__doc__, (*QUESTIONS, *DRAFTS), review_case)
