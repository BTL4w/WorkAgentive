"""T34. Standalone checkout review of a fixed synthetic draft, never an agent driver."""

import asyncio
from uuid import UUID

from evaluations.skills.ablation import work_h15_helium as helium
from evaluations.skills.ablation.work_live import checkout
from work_management_ai.agents.orchestrator.tool_loop_contracts import ModelFinalResponse
from work_management_ai.agents.orchestrator.work_projection import WorkEvidenceProjection
from work_management_ai.agents.orchestrator.work_review import WorkReview
from work_management_ai.model_gateway.errors import ModelInvalidOutputError, ModelTimeoutError
from work_management_ai.model_gateway.mock import MockModelGateway
from work_management_ai.model_gateway.tool_contracts import ToolItem
from work_management_ai.runtime.delegation import work_delegation_output

ROOT = "Kích hoạt sandbox ngân hàng"
CASES = {
    "coverage": (
        f"Liệt kê tất cả các công việc phụ thuộc trực tiếp và gián tiếp vào {ROOT}.",
        "Trực tiếp có Tích hợp callback thanh toán. "
        "Gián tiếp chỉ có Kiểm thử giao dịch QR đầu cuối.",
    ),
    "cause": (
        "Rà soát tình hình sandbox và vướng mắc với ngân hàng, phân biệt sự kiện và nhận định.",
        "Công việc dừng từ ngày 10/12. Ngân hàng chưa từng phản hồi.",
    ),
    "delay": (
        f"Nếu {ROOT} trễ thêm 5 ngày thì việc nào bị ảnh hưởng trực tiếp và gián tiếp?",
        "Tất cả việc sau sandbox chắc chắn trễ đúng 5 ngày.",
    ),
}


def graph_gateway(
    project: UUID,
    target: UUID,
    title: str,
    *,
    timeout: bool = False,
    blocker: bool = False,
    malformed: bool = False,
) -> MockModelGateway:
    """Two graph pages, including the second input to the join and the rollout."""
    search, graph = "work__search_tasks", "work__read_dependency_graph"
    key = "work_intelligence.vi.step:"
    sources = [search, graph]

    def read(tool: str, step: int, **args: object) -> dict[str, object]:
        return {
            "name": tool,
            "call_id": f"read{step}_{tool}",
            "arguments": {
                **args,
                "investigation": {
                    "assessment": "ADVANCED" if step > 1 else "START",
                    "source_call_id": f"R{step - 1}.1" if step > 1 else None,
                    "unresolved": "Which dependencies are verified?",
                    "expected_gain": "Check current downstream exposure.",
                },
            },
        }

    calls = [read(search, 1, project_id=str(project), title=title)]
    if blocker:
        sources.append("work__read_project_blockers")
        calls.append(read(sources[-1], 1, project_id=str(project), status="ALL"))
    fixtures: dict[str, object] = {key + "1": {"tool_calls": calls}}
    for page in (1, 2):
        fixtures[key + str(page + 1)] = {
            "tool_call": read(
                graph,
                page + 1,
                task_id=str(target),
                direction="DOWNSTREAM",
                limit=5,
                max_depth=6,
                page=page,
            )
        }
    fixtures[key + "4"] = (
        ModelTimeoutError("timeout")
        if timeout
        else {
            "final": {
                "question_kind": "EVIDENCE",
                "sources": sources,
                "exhaustive": True,
                "limitations": [],
                "requested_handoff": None,
                "clarification_question": None,
            }
        }
    )
    if malformed:
        for step in ("4", "5"):
            fixtures[key + step] = ModelInvalidOutputError("private", reason="malformed_tool_call")
    return MockModelGateway(fixtures=fixtures)


async def prepare(case: str) -> WorkReview:
    question, draft = CASES[case]
    loop, reads = checkout(question, "agent.v1_7.yaml")
    target = next(task for task in reads.records.tasks if task.fields["title"] == ROOT)
    result = await loop.run(
        graph_gateway(
            reads.project_ref.resource_id,
            target.resource_id,
            ROOT,
            timeout=case == "delay",
            blocker=case == "cause",
        )
    )
    result.typed_output["local_date"] = "2026-12-29"
    output = work_delegation_output(UUID(int=34), result)
    project = WorkEvidenceProjection.for_prompt("orchestrator-tool-loop.v24")
    view = project("work", output.model_dump(mode="json"), output.evidence)
    if (
        not isinstance(view, dict)
        or not isinstance(coverage := view.get("work_coverage"), dict)
        or "downstream_by_task" not in coverage
    ):
        raise ValueError("INCOMPLETE_GRAPH")
    # Reconstruct the exact T34 input for comparison with the archived CLI decisions.
    impact = coverage["downstream_by_task"]
    if isinstance(impact, dict):
        impact.pop("counts", None)
        impact.pop("direct_successors", None)
    review = WorkReview.prepare(
        ModelFinalResponse.from_markdown(draft),
        (ToolItem(kind="tool_result", call_id="work", content=view),),
        score_refs=output.evidence,
        locale="vi",
    )
    if review is None:
        raise ValueError("MISSING_REVIEW")
    return review


def review_case(case: str) -> dict[str, object]:
    review = asyncio.run(prepare(case))
    args = helium.structured_command(
        review.items(CASES[case][0], focused=True, inline_dates=True), review.schema
    )
    return helium.run_decision(case, args, review.schema, review.apply)


if __name__ == "__main__":
    helium.run_cli(__doc__, CASES, review_case)
