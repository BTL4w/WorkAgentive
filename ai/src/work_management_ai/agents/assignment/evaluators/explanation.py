"""Build and verify explanations from the application's typed assignment facts."""

from typing import Literal

from work_management_ai.agents.assignment.contracts import (
    AssignmentExplanation,
    GroundedAlternative,
    MemberReason,
    MemberWorkloadReason,
    ProjectWorkloadSnapshot,
    TeamRecommendationSnapshot,
    WorkloadExplanation,
)


class AssignmentExplanationError(ValueError):
    pass


def render_assignment_explanation(
    snapshot: TeamRecommendationSnapshot, locale: Literal["vi", "en"]
) -> AssignmentExplanation:
    return AssignmentExplanation(
        recommendation_id=snapshot.recommendation_id,
        version=snapshot.version,
        member_reasons=tuple(
            MemberReason(
                membership_id=member.membership_id,
                display_name=member.display_name,
                requirement_ids=member.requirement_ids,
                total_points=member.scores.total_points,
                workload_ratio=member.workload_ratio,
                evidence_ids=tuple(item.evidence_id for item in member.evidence),
                text=(
                    f"Điểm xếp hạng cho yêu cầu đã chọn là {member.scores.total_points:f}."
                    if locale == "vi"
                    else f"Verified ranking score: {member.scores.total_points:f}."
                ),
            )
            for member in snapshot.selected_members
        ),
        alternatives=tuple(
            GroundedAlternative(
                membership_id=member.membership_id,
                display_name=member.display_name,
                requirement_id=member.requirement_id,
                total_points=member.scores.total_points,
                evidence_ids=tuple(item.evidence_id for item in member.evidence),
                text=(
                    f"Điểm xếp hạng của phương án thay thế là {member.scores.total_points:f}."
                    if locale == "vi"
                    else f"Eligible alternative score: {member.scores.total_points:f}."
                ),
            )
            for member in snapshot.alternatives
            if member.eligible
        ),
        uncovered_requirement_ids=snapshot.uncovered_requirement_ids,
        risks=(),
    )


def render_workload_explanation(
    snapshot: ProjectWorkloadSnapshot, locale: Literal["vi", "en"]
) -> WorkloadExplanation:
    return WorkloadExplanation(
        project_id=snapshot.project_id,
        member_reasons=tuple(
            MemberWorkloadReason(
                membership_id=row.membership_id,
                project_week_id=row.project_week_id,
                workload_ratio=row.workload_ratio,
                text=(
                    f"Đã phân bổ {row.allocated_effort_hours} giờ trên "
                    f"năng lực {row.effective_capacity_hours} giờ."
                    if locale == "vi"
                    else f"{row.allocated_effort_hours} hours allocated out of "
                    f"{row.effective_capacity_hours} hours of capacity."
                ),
            )
            for row in snapshot.workloads
        ),
    )


def verify_assignment_explanation(
    snapshot: TeamRecommendationSnapshot, explanation: AssignmentExplanation
) -> None:
    if (
        explanation.recommendation_id != snapshot.recommendation_id
        or explanation.version != snapshot.version
    ):
        raise AssignmentExplanationError("RECOMMENDATION_REFERENCE_UNSUPPORTED")
    selected = {item.membership_id: item for item in snapshot.selected_members}
    alternatives = {
        (item.membership_id, item.requirement_id): item
        for item in snapshot.alternatives
        if item.eligible
    }
    all_evidence = {
        evidence.evidence_id
        for item in (*snapshot.selected_members, *snapshot.alternatives)
        for evidence in item.evidence
    }
    reason_ids = tuple(item.membership_id for item in explanation.member_reasons)
    if len(reason_ids) != len(set(reason_ids)) or set(reason_ids) != set(selected):
        raise AssignmentExplanationError("SELECTED_MEMBER_COVERAGE")
    for reason in explanation.member_reasons:
        source = selected.get(reason.membership_id)
        if source is None:
            raise AssignmentExplanationError("MEMBER_UNSUPPORTED")
        if (
            reason.display_name != source.display_name
            or reason.requirement_ids != source.requirement_ids
            or reason.total_points != source.scores.total_points
            or reason.workload_ratio != source.workload_ratio
        ):
            raise AssignmentExplanationError("MEMBER_FACT_UNSUPPORTED")
        permitted = {item.evidence_id for item in source.evidence}
        if not set(reason.evidence_ids).issubset(permitted):
            raise AssignmentExplanationError("EVIDENCE_UNSUPPORTED")
    for alternative in explanation.alternatives:
        source = alternatives.get((alternative.membership_id, alternative.requirement_id))
        if source is None:
            raise AssignmentExplanationError("ALTERNATIVE_UNSUPPORTED")
        if (
            alternative.display_name != source.display_name
            or alternative.total_points != source.scores.total_points
        ):
            raise AssignmentExplanationError("ALTERNATIVE_FACT_UNSUPPORTED")
        permitted = {item.evidence_id for item in source.evidence}
        if not set(alternative.evidence_ids).issubset(permitted):
            raise AssignmentExplanationError("EVIDENCE_UNSUPPORTED")
    for risk in explanation.risks:
        if not set(risk.evidence_ids).issubset(all_evidence):
            raise AssignmentExplanationError("EVIDENCE_UNSUPPORTED")
    if set(explanation.uncovered_requirement_ids) != set(snapshot.uncovered_requirement_ids):
        raise AssignmentExplanationError("UNCOVERED_REQUIREMENT_UNSUPPORTED")


def verify_workload_explanation(
    snapshot: ProjectWorkloadSnapshot, explanation: WorkloadExplanation
) -> None:
    if explanation.project_id != snapshot.project_id:
        raise AssignmentExplanationError("PROJECT_REFERENCE_UNSUPPORTED")
    workloads = {(item.membership_id, item.project_week_id): item for item in snapshot.workloads}
    reason_keys = tuple(
        (item.membership_id, item.project_week_id) for item in explanation.member_reasons
    )
    if len(reason_keys) != len(set(reason_keys)) or set(reason_keys) != set(workloads):
        raise AssignmentExplanationError("WORKLOAD_COVERAGE")
    for reason in explanation.member_reasons:
        source = workloads.get((reason.membership_id, reason.project_week_id))
        if source is None or reason.workload_ratio != source.workload_ratio:
            raise AssignmentExplanationError("WORKLOAD_FACT_UNSUPPORTED")
