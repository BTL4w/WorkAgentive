"""Synthetic Work observations sized at the serialized delegation boundary."""

from uuid import UUID

from work_management_ai.agents.work_intelligence.contracts import (
    EvidenceItem,
    WorkIntelligenceOutput,
    WorkQuestionKind,
)
from work_management_ai.evaluation.tool_loop_harness import FIXTURE_TIME
from work_management_ai.runtime.contracts import (
    AgentId,
    AgentRunStatus,
    ContextReference,
    JsonValue,
)
from work_management_ai.runtime.tool_loop_contracts import RunScope
from work_management_ai.tools.delegation.contracts import DelegateAgentOutputV2


def work_observation(scope: RunScope, size: int) -> DelegateAgentOutputV2:
    details: dict[int, dict[str, JsonValue]] = {
        1: {"predecessor_id": str(UUID(int=4)), "successor_id": str(UUID(int=5))},
        2: {"status": "OPEN", "text": "Chưa cấp mã thử nghiệm"},
        3: {"status": "RESOLVED", "text": "Đã nhận mẫu"},
    }
    items = tuple(
        EvidenceItem(
            evidence_id=f"source-{i}",
            resource_id=UUID(int=i),
            resource_type="DEPENDENCY" if i == 1 else "RISK_CONTEXT" if i <= 3 else "TASK",
            resource_version=1,
            fields=details.get(i, {"title": f"Công việc {i}", "description": ""}),
            observed_at=FIXTURE_TIME,
        )
        for i in range(1, 14)
    )
    refs = tuple(
        ContextReference(
            reference_id=UUID(int=100 + i),
            organization_id=scope.organization_id,
            resource_id=item.resource_id,
            resource_type=item.resource_type,
            version=1,
            observed_at=item.observed_at,
        )
        for i, item in enumerate(items)
    )
    work = WorkIntelligenceOutput(
        question_kind=WorkQuestionKind.RISK,
        claims=(),
        evidence=items,
        needs_clarification=False,
        limitations=("Chỉ xác minh các bản ghi đã đọc.",),
    )
    output = DelegateAgentOutputV2(
        agent_id=AgentId.WORK_INTELLIGENCE,
        agent_version="1.2.0",
        child_agent_run_id=UUID(int=200),
        status=AgentRunStatus.COMPLETED,
        resolved_action="work.answer_question",
        stop_reason="WORK_VERIFIED_EVIDENCE_ONLY",
        summary="WORK_VERIFIED_EVIDENCE_ONLY",
        evidence=refs,
        artifact_refs=refs,
        typed_output=work.model_dump(mode="json"),
        usage={"model_attempts_used": 0, "iterations_used": 0, "tool_calls_used": 0},
    )
    padding = size - len(output.model_dump_json().encode())
    assert padding >= 0
    items[-1].fields["description"] = "x" * padding
    output = output.model_copy(update={"typed_output": work.model_dump(mode="json")})
    assert len(output.model_dump_json().encode()) == size
    return output


def verified_work_observation(
    scope: RunScope, *, multi_task: bool = False
) -> DelegateAgentOutputV2:
    """A partial Work 1.7 result with real reference bindings and stale Risk."""
    from work_management_ai.agents.work_intelligence.contracts import WorkReadCoverage
    from work_management_ai.agents.work_intelligence.evidence import context_reference
    from work_management_ai.runtime.contracts import ActorReference

    actor = ActorReference(organization_id=scope.organization_id, membership_id=scope.membership_id)
    task = UUID(int=35)
    rows: tuple[EvidenceItem, ...] = (
        EvidenceItem(
            evidence_id=f"TASK:{task}:2",
            resource_id=task,
            resource_type="TASK",
            resource_version=2,
            observed_at=FIXTURE_TIME,
            fields={"title": "demo", "is_assigned": True},
        ),
        EvidenceItem(
            evidence_id=f"RISK_CONTEXT:{task}:abc",
            resource_id=task,
            resource_type="RISK_CONTEXT",
            resource_version=2,
            observed_at=FIXTURE_TIME,
            fields={"score": None, "state": "STALE", "limitations": ["CONTEXT_CHANGED"]},
        ),
    )
    if multi_task:
        other = UUID(int=36)
        rows += (
            EvidenceItem(
                evidence_id=f"TASK:{other}:1",
                resource_id=other,
                resource_type="TASK",
                resource_version=1,
                observed_at=FIXTURE_TIME,
                fields={"title": "second", "is_assigned": True},
            ),
        )
    work = WorkIntelligenceOutput(
        question_kind=WorkQuestionKind.EVIDENCE,
        claims=(),
        evidence=rows,
        needs_clarification=False,
        limitations=("One task omitted",),
        read_coverage=(
            WorkReadCoverage(
                tool="work.read_project_tasks",
                filters={"project_id": str(UUID(int=7)), "page": 1},
                read=len(rows),
                shown=len(rows) - 1,
                omitted=1,
                resolution="UNIQUE",
                next_page=2,
            ),
        ),
    )
    return DelegateAgentOutputV2(
        agent_id=AgentId.WORK_INTELLIGENCE,
        agent_version="1.7.0",
        child_agent_run_id=UUID(int=200),
        status=AgentRunStatus.COMPLETED,
        resolved_action="work.answer_question",
        stop_reason="WORK_VERIFIED_EVIDENCE_ONLY",
        evidence=(
            context_reference(rows[0], actor),
            context_reference(rows[1], actor, fingerprint="abc"),
            *(context_reference(row, actor) for row in rows[2:]),
        ),
        typed_output=work.model_dump(mode="json"),
    )
