"""H28. One named task among more completed tasks than fit in history."""

import asyncio
from uuid import UUID

from evaluations.skills.ablation import work_h15_helium as helium
from evaluations.skills.ablation import work_h26 as h26
from evaluations.skills.ablation import work_h27 as h27
from evaluations.skills.ablation.orchid import OrchidReads
from work_management_ai.agents.orchestrator.tool_loop_contracts import ModelFinalResponse
from work_management_ai.agents.orchestrator.work_review import WorkReview
from work_management_ai.agents.work_intelligence.tool_loop import WorkInvestigation
from work_management_ai.model_gateway.mock import MockModelGateway
from work_management_ai.runtime.delegation import work_delegation_output
from work_management_ai.runtime.tool_pipeline import tool_output_limit, tool_output_size_bytes
from work_management_ai.tools.delegation.contracts import DelegateAgentOutputV2

TITLE = "Chốt quy tắc ghi nhận giao dịch"
QUESTION = f"Dự án Sao Mai Checkout có bao nhiêu việc đã hoàn thành? {TITLE} đã xong chưa?"
CASES = ("last", "large", "duplicate", "missing")


SCOPES = {
    "scope-status": QUESTION,
    "scope-date": h26.QUESTION,
    "scope-count": h26.QUESTIONS["count"],
    "scope-mixed": h26.QUESTIONS["mixed"],
}


def scope_case(case: str) -> dict[str, object]:
    return h26.scope_case(case, SCOPES[case])


def prepare(case: str, *, focus: bool) -> tuple[WorkInvestigation, OrchidReads]:
    work, reads = h27.prepare("large" if case == "large" else "last")
    tasks = reads.records.tasks
    for task in tasks[4:]:
        task.fields["status"] = "DONE"
    if case == "large":
        tasks[-2].fields["status"] = "IN_PROGRESS"
    elif case == "duplicate":
        tasks[0].fields["title"] = TITLE
    elif case == "missing":
        tasks[-2].fields["title"] = "Đối chiếu giao dịch"
    work.handoff = work.handoff.model_copy(
        update={
            "brief": work.handoff.brief.model_copy(update={"objective": QUESTION}),
            **({"completion_task_title": TITLE} if focus else {}),
        }
    )
    return work, reads


async def handoff(case: str, *, focus: bool) -> DelegateAgentOutputV2:
    work, reads = prepare(case, focus=focus)
    result = await work.run(MockModelGateway(fixtures={}))
    if (
        not reads.scope_ok
        or len(result.evidence) != len(reads.records.tasks)
        or result.model_attempts_used
    ):
        raise ValueError("H28_INCOMPLETE_HANDOFF")
    result.typed_output["local_date"] = "2026-12-29"
    output = work_delegation_output(UUID(int=28), result)
    if tool_output_size_bytes(output) > tool_output_limit(output):
        raise ValueError("H28_OVERSIZED_HANDOFF")
    return output


def review_case(case: str, *, focus: bool = True) -> dict[str, object]:
    if case in SCOPES:
        return scope_case(case)
    output = asyncio.run(handoff(case, focus=focus))
    request = (
        h26.REQUEST.model_copy(update={"completion_task_title": TITLE}) if focus else h26.REQUEST
    )
    draft = (
        f"Có 55/60 việc đã hoàn thành. {TITLE} đã xong."
        if case == "large"
        else f"Có 20/24 việc đã hoàn thành. {TITLE} vẫn đang làm."
    )
    review = WorkReview.prepare(
        ModelFinalResponse.from_markdown(draft),
        h27.reduced(output, request=request),
        score_refs=output.evidence,
        locale="vi",
    )
    if not review or review.request != request:
        raise ValueError("H28_MISSING_REVIEW")
    args = helium.structured_command(
        review.items(QUESTION, focused=True, inline_dates=True), review.schema
    )
    return helium.run_decision(case, args, review.schema, review.apply)


if __name__ == "__main__":
    helium.run_cli(__doc__, (*CASES, *SCOPES), review_case)
