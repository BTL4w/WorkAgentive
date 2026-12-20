"""Synthetic investigation with the complete ten-task checkout graph."""

from dataclasses import replace
from uuid import uuid4, uuid5

from work_management_ai.agents.work_intelligence.contracts import EvidenceItem
from work_management_ai.agents.work_intelligence.tests.test_skill_access import Actors
from work_management_ai.agents.work_intelligence.tool_loop import (
    LIVE_WORK_MANIFEST,
    WorkInvestigation,
)
from work_management_ai.runtime.contracts import (
    AgentBudget,
    AgentHandoffV2,
    DelegationBrief,
    JsonValue,
)
from work_management_ai.runtime.manifests import GoalDirectedAgentManifest, load_yaml_resource

from .orchid import OrchidReads
from .p4_cases import Assignment, make_case

QUESTION = (
    "Hãy điều tra toàn bộ dự án Sao Mai Checkout, phân tích tiến độ, các task, "
    "quan hệ phụ thuộc, blocker và những yếu tố có nguy cơ ảnh hưởng đến thời hạn dự án."
)


def checkout(
    question: str = QUESTION, resource: str = LIVE_WORK_MANIFEST
) -> tuple[WorkInvestigation, OrchidReads]:
    job = Assignment("checkout", "C", 3, "A")
    case = make_case(job)
    # The evaluation fixture contains the affected branches. Include the other
    # project edges to exercise all three pages of a connected-component read.
    project = case.records.project

    def row(kind: str, name: str, **fields: JsonValue) -> EvidenceItem:
        uid = uuid5(project.resource_id, name)
        return EvidenceItem.model_validate(
            dict(
                resource_type=kind,
                resource_id=uid,
                evidence_id=f"{kind}:{uid}:1",
                fields=fields,
                resource_version=1,
                observed_at=project.observed_at,
            )
        )

    rules, mock = (
        row("TASK", title, title=title, status="DONE", project_id=str(project.resource_id))
        for title in ("Chốt quy tắc ghi nhận giao dịch", "Viết bộ kiểm thử với máy chủ giả lập")
    )
    tasks = (*case.records.tasks, rules, mock)
    due_days = {
        "Chốt quy tắc ghi nhận giao dịch": 8,
        "Dựng màn hình quét mã QR": 9,
        "Kích hoạt sandbox ngân hàng": 10,
        "Tích hợp callback thanh toán": 11,
        "Viết bộ kiểm thử với máy chủ giả lập": 12,
        "Kiểm thử giao dịch QR đầu cuối": 15,
        "Xuất bảng đối soát theo ngày": 16,
        "Hiển thị lịch sử thanh toán cho thu ngân": 17,
        "Nghiệm thu thanh toán QR": 18,
        "Triển khai thử tại 5 cửa hàng": 22,
    }
    tasks = tuple(
        task.model_copy(
            update={
                "fields": {
                    **task.fields,
                    "due_date": f"2026-12-{due_days[str(task.fields['title'])]:02}",
                    "status": "IN_PROGRESS"
                    if task.fields["title"] == "Tích hợp callback thanh toán"
                    else task.fields["status"],
                }
            }
        )
        for task in tasks
    )
    ids = {str(task.fields["title"]): str(task.resource_id) for task in tasks}
    links = (
        (str(rules.resource_id), ids["Dựng màn hình quét mã QR"]),
        (str(rules.resource_id), str(case.root.resource_id)),
        (str(rules.resource_id), str(mock.resource_id)),
        (str(mock.resource_id), ids["Kiểm thử giao dịch QR đầu cuối"]),
    )
    edges = (
        *case.records.edges,
        *(row("DEPENDENCY", a + b, predecessor_task_id=a, successor_task_id=b) for a, b in links),
    )
    assert len(tasks) == 10 and len(edges) == 11
    reads = OrchidReads(job.actor(), replace(case.records, tasks=tasks, edges=edges))
    manifest = load_yaml_resource(
        "work_management_ai.agents.work_intelligence",
        resource,
        GoalDirectedAgentManifest,
    )
    limits = manifest.runtime
    goal = AgentHandoffV2(
        actor=reads.actor,
        target_agent_id=manifest.agent.id,
        target_agent_version=manifest.agent.version,
        locale="vi",
        timezone="Asia/Ho_Chi_Minh",
        context_references=(reads.project_ref,),
        source_turn_ref=uuid4(),
        parent_agent_run_id=uuid4(),
        orchestration_run_id=uuid4(),
        step_id="investigate",
        idempotency_key=str(uuid4()),
        brief=DelegationBrief(objective=question, expected_result="Phân tích có bằng chứng"),
        budget=AgentBudget(
            max_model_attempts=limits.max_model_attempts,
            max_iterations=limits.max_iterations,
            max_input_tokens=limits.max_input_tokens,
            max_output_tokens=limits.max_output_tokens,
            max_total_tokens=limits.max_total_tokens,
            max_tool_calls=limits.max_tool_calls,
            timeout_seconds=limits.timeout_seconds,
        ),
    )
    return WorkInvestigation(goal, manifest, reads, Actors(99), reads), reads
