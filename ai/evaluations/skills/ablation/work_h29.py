"""H29. Compare one and multiple named tasks on the same synthetic inventory."""

import asyncio
from uuid import UUID

from evaluations.skills.ablation import work_h15_helium as helium
from evaluations.skills.ablation import work_h26 as h26
from evaluations.skills.ablation import work_h27 as h27
from evaluations.skills.ablation import work_h28 as h28
from work_management_ai.agents.orchestrator.tool_loop_contracts import ModelFinalResponse
from work_management_ai.agents.orchestrator.work_review import WorkReview
from work_management_ai.model_gateway.mock import MockModelGateway
from work_management_ai.runtime.delegation import work_delegation_output
from work_management_ai.tools.delegation.contracts import DelegateAgentOutputV2

TITLES = ("Dựng màn hình quét mã QR", h28.TITLE)
QUESTION = (
    f"Sao Mai Checkout có bao nhiêu việc đã hoàn thành? {TITLES[0]} và {TITLES[1]} đã xong chưa?"
)
REQUEST = h26.REQUEST.model_copy(update={"completion_task_titles": TITLES})
CONTROL = h26.REQUEST.model_copy(update={"completion_task_title": h28.TITLE})


async def handoff(case: str) -> DelegateAgentOutputV2:
    work, reads = h28.prepare(case, focus=case == "control")
    if case != "control":
        work.handoff = work.handoff.model_copy(update={"completion_task_titles": TITLES})
    result = await work.run(MockModelGateway(fixtures={}))
    if not reads.scope_ok or len(result.evidence) != 24 or result.model_attempts_used:
        raise ValueError("H29_INCOMPLETE_HANDOFF")
    result.typed_output["local_date"] = "2026-12-29"
    return work_delegation_output(UUID(int=29), result)


def review_case(case: str) -> dict[str, object]:
    if case == "scope":
        return h26.scope_case(case, QUESTION)
    output = asyncio.run(handoff(case))
    request = CONTROL if case == "control" else REQUEST
    draft = f"Có 20/24 việc đã hoàn thành. {TITLES[0]} đang làm. {TITLES[1]} đang làm."
    review = WorkReview.prepare(
        ModelFinalResponse.from_markdown(draft),
        h27.reduced(output, request=request),
        score_refs=output.evidence,
        locale="vi",
    )
    if not review or review.request != request:
        raise ValueError("H29_MISSING_REVIEW")
    args = helium.structured_command(
        review.items(QUESTION, focused=True, inline_dates=True), review.schema
    )
    return helium.run_decision(case, args, review.schema, review.apply)


if __name__ == "__main__":
    helium.run_cli(__doc__, ("scope", "control", "last", "duplicate", "missing"), review_case)
