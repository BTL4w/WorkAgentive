from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from work_management_ai.schemas.adaptive_planning import Requiredness
from work_management_ai.workflows.planning.adaptive_materialization import (
    SharedCriterion,
    SharedDeliverable,
    SharedPlanOutline,
    SharedWorkItem,
)

OBSERVED = datetime(2026, 12, 3, tzinfo=UTC)


@dataclass(frozen=True)
class Outline:
    outline: SharedPlanOutline
    remaining_item_ids: tuple[UUID, ...]
    task_ids_by_plan_item: dict[UUID, UUID]
    proposal_id: UUID
    proposal_version: int
    approval_id: UUID
    structural_revision: None = None


@dataclass(frozen=True)
class TaskCriterionProgress:
    status: str
    completion_check_id: UUID | None = None


@dataclass(frozen=True)
class TaskProgress:
    task_id: UUID
    plan_item_id: UUID
    status: str = "DONE"
    due_date: date = date(2026, 12, 4)
    actual_hours: int = 3
    criteria: tuple[TaskCriterionProgress, ...] = ()


@dataclass(frozen=True)
class Deliverable:
    tasks: tuple[TaskProgress, ...]


@dataclass(frozen=True)
class Progress:
    project_id: UUID
    captured_at: datetime
    deliverables: tuple[Deliverable, ...]


def plan(
    requiredness: Requiredness = "REQUIRED",
    condition_met: bool | None = None,
) -> tuple[Outline, Progress]:
    deliverable = SharedDeliverable(
        id=uuid4(),
        title="Publish the service",
        expected_outcome="Customers can access the service",
        requiredness=requiredness,
        condition="The customer opts in" if requiredness == "CONDITIONAL" else None,
        condition_met=condition_met,
        acceptance_criteria=(
            SharedCriterion(
                id=uuid4(),
                statement="The service is reachable",
                verification=None,
                requiredness="REQUIRED",
            ),
        ),
    )
    task = SharedWorkItem(
        id=uuid4(),
        parent_id=deliverable.id,
        title="Deploy",
        kind="TASK",
        maturity="OUTLINED",
        acceptance_criteria=(),
    )
    project_criterion = SharedCriterion(
        id=uuid4(),
        statement="Customers can complete checkout",
        verification="A checkout receipt from the release verification run",
        requiredness="REQUIRED",
    )
    task_id = uuid4()
    return (
        Outline(
            SharedPlanOutline(
                objective="Launch",
                scope_in=(),
                scope_out=(),
                work_items=(task,),
                success_criteria=(project_criterion,),
                deliverables=(deliverable,),
                milestones=(),
                dependencies=(),
                review_checkpoints=(),
            ),
            (),
            {task.id: task_id},
            uuid4(),
            1,
            uuid4(),
        ),
        Progress(uuid4(), OBSERVED, (Deliverable((TaskProgress(task_id, task.id),)),)),
    )


def outcome_evidence(approved: Outline, progress: Progress):
    from work_management_ai.workflows.planning.planning_assessment import (
        AssessedOutlineSource,
        OutcomeEvidence,
        PlanningEvidenceSource,
    )

    return tuple(
        OutcomeEvidence(
            project_id=progress.project_id,
            criterion_id=criterion.id,
            outline_source=AssessedOutlineSource(
                proposal_id=approved.proposal_id,
                proposal_version=approved.proposal_version,
                approval_id=approved.approval_id,
            ),
            source=PlanningEvidenceSource(
                resource_type="ACCEPTANCE_RECORD",
                resource_id=uuid4(),
                resource_version=1,
                observed_at=OBSERVED,
            ),
        )
        for criterion in (
            *approved.outline.success_criteria,
            *approved.outline.deliverables[0].acceptance_criteria,
        )
    )


def test_all_materialized_tasks_done_is_insufficient_for_unfulfilled_required_outline() -> None:
    from work_management_ai.workflows.planning.planning_assessment import assess_completion

    approved, progress = plan()
    later = approved.outline.work_items[0].model_copy(update={"id": uuid4(), "title": "Monitor"})
    approved = replace(
        approved,
        outline=approved.outline.model_copy(
            update={"work_items": (*approved.outline.work_items, later)}
        ),
        remaining_item_ids=(later.id,),
    )
    result = assess_completion(approved, progress, evidence=outcome_evidence(approved, progress))
    assert result.status == "INCOMPLETE"
    assert result.deliverables[0].remaining_plan_item_ids == (later.id,)
    assert result.criteria[0].status == "SATISFIED"
    assert progress.deliverables[0].tasks[0].status == "DONE"
    assert progress.deliverables[0].tasks[0].due_date == date(2026, 12, 4)
    assert progress.deliverables[0].tasks[0].actual_hours == 3


@pytest.mark.parametrize(
    ("requiredness", "condition_met"), [("OPTIONAL", None), ("CONDITIONAL", False)]
)
def test_optional_item_does_not_prevent_completion_recommendation(
    requiredness: Requiredness, condition_met: bool | None
) -> None:
    from work_management_ai.workflows.planning.planning_assessment import assess_completion

    approved, progress = plan(requiredness, condition_met)
    approved = replace(
        approved,
        remaining_item_ids=(approved.outline.work_items[0].id,),
        task_ids_by_plan_item={},
    )
    progress = replace(progress, deliverables=())
    project_evidence, _ = outcome_evidence(approved, progress)

    result = assess_completion(approved, progress, evidence=(project_evidence,))

    assert result.status == "READY_FOR_CLOSURE_REVIEW"
    assert result.deliverables[0].status == "OPTIONAL"
    assert result.criteria[0].evidence == (project_evidence.source,)
    assert result.criteria[1].status == "OPTIONAL"


def test_unresolved_conditional_prevents_definitive_completion_where_material() -> None:
    from work_management_ai.workflows.planning.planning_assessment import assess_completion

    approved, progress = plan("CONDITIONAL")
    result = assess_completion(approved, progress, evidence=outcome_evidence(approved, progress))
    assert result.status == "UNKNOWN"
    assert result.deliverables[0].status == "UNKNOWN"
    assert result.criteria[1].reason == "CONDITION_UNRESOLVED"


def test_grouping_packages_do_not_block_completed_descendants() -> None:
    from work_management_ai.workflows.planning.planning_assessment import assess_completion

    approved, progress = plan()
    task = approved.outline.work_items[0]
    package = task.model_copy(update={"id": uuid4(), "kind": "WORK_PACKAGE"})
    nested = package.model_copy(update={"id": uuid4(), "parent_id": package.id})
    grouped_task = task.model_copy(update={"parent_id": nested.id})
    grouped = replace(
        approved,
        outline=approved.outline.model_copy(update={"work_items": (package, nested, grouped_task)}),
        remaining_item_ids=(package.id, nested.id),
    )
    evidence = outcome_evidence(grouped, progress)
    assert (
        assess_completion(grouped, progress, evidence=evidence).status == "READY_FOR_CLOSURE_REVIEW"
    )

    leaf = nested.model_copy(update={"id": uuid4(), "title": "Validate the next horizon"})
    with_leaf = replace(
        grouped,
        outline=grouped.outline.model_copy(
            update={"work_items": (*grouped.outline.work_items, leaf)}
        ),
        remaining_item_ids=(*grouped.remaining_item_ids, leaf.id),
    )
    result = assess_completion(with_leaf, progress, evidence=evidence)
    assert result.status == "INCOMPLETE"
    assert result.deliverables[0].remaining_plan_item_ids == (leaf.id,)

    package_criterion = grouped.outline.success_criteria[0].model_copy(update={"id": uuid4()})
    with_own_criterion = replace(
        grouped,
        outline=grouped.outline.model_copy(
            update={
                "work_items": (
                    package.model_copy(update={"acceptance_criteria": (package_criterion,)}),
                    nested,
                    grouped_task,
                )
            }
        ),
    )
    unmet = assess_completion(with_own_criterion, progress, evidence=evidence)
    assert unmet.status == "INCOMPLETE"
    assert unmet.criteria[-1].criterion_id == package_criterion.id
    assert unmet.criteria[-1].work_item_id == package.id
    assert unmet.criteria[-1].status == "MISSING"


def test_done_task_with_stale_completion_evidence_still_needs_verification() -> None:
    from work_management_ai.workflows.planning.planning_assessment import assess_completion

    approved, progress = plan()
    task = replace(
        progress.deliverables[0].tasks[0],
        criteria=(TaskCriterionProgress("MISSING_EVIDENCE"),),
    )
    progress = replace(progress, deliverables=(Deliverable((task,)),))
    result = assess_completion(approved, progress, evidence=outcome_evidence(approved, progress))
    assert result.status == "INCOMPLETE"
    assert result.deliverables[0].unverified_task_ids == (task.task_id,)


def test_partial_apply_repair_and_task_completion_still_require_verified_outcome() -> None:
    from work_management_ai.workflows.planning.planning_assessment import assess_completion

    approved, progress = plan()
    full_tasks = progress.deliverables
    task = full_tasks[0].tasks[0]
    partial = replace(approved, remaining_item_ids=(task.plan_item_id,), task_ids_by_plan_item={})
    assert assess_completion(partial, replace(progress, deliverables=())).status == "INCOMPLETE"
    repaired = replace(task, status="IN_PROGRESS", due_date=date(2026, 12, 10))
    assert (
        assess_completion(
            approved, replace(progress, deliverables=(Deliverable((repaired,)),))
        ).status
        == "INCOMPLETE"
    )
    after = assess_completion(approved, progress)
    assert all(row.status == "MISSING" for row in after.criteria)
    assert after.criteria[0].verification == approved.outline.success_criteria[0].verification
    assert after.status == "INCOMPLETE"

    evidence = outcome_evidence(approved, progress)
    assert (
        assess_completion(approved, progress, evidence=evidence).status
        == "READY_FOR_CLOSURE_REVIEW"
    )
    assert (
        assess_completion(replace(approved, proposal_version=2), progress, evidence=evidence).status
        == "INCOMPLETE"
    )
    assert (
        assess_completion(approved, replace(progress, project_id=uuid4()), evidence=evidence).status
        == "INCOMPLETE"
    )
    assert (
        assess_completion(approved, replace(progress, deliverables=()), evidence=evidence).status
        == "UNKNOWN"
    )


def test_forecast_with_no_comparable_evidence_is_unknown() -> None:
    from work_management_ai.workflows.planning.planning_assessment import (
        ComparableObservation,
        LivePlanSnapshot,
        PlanningEvidenceSource,
        forecast_plan,
    )

    snapshot = LivePlanSnapshot(
        organization_id=uuid4(),
        project_id=uuid4(),
        captured_at=OBSERVED,
        comparison_basis="pilot:checkout:ready-for-release",
    )
    sample = ComparableObservation(
        organization_id=snapshot.organization_id,
        project_id=uuid4(),
        comparison_basis="pilot:checkout:ready-for-release",
        remaining_days=7,
        source=PlanningEvidenceSource(
            resource_type="PROJECT_COMPLETION",
            resource_id=uuid4(),
            resource_version=1,
            observed_at=OBSERVED - timedelta(days=1),
        ),
    )
    excluded = (
        sample,
        sample.model_copy(update={"organization_id": uuid4(), "project_id": uuid4()}),
        sample.model_copy(update={"comparison_basis": "other", "project_id": uuid4()}),
        sample.model_copy(update={"project_id": snapshot.project_id}),
        sample.model_copy(
            update={
                "project_id": uuid4(),
                "source": sample.source.model_copy(
                    update={"observed_at": OBSERVED + timedelta(days=1)}
                ),
            }
        ),
    )
    result = forecast_plan(snapshot, excluded)
    assert result.status == "UNKNOWN"
    assert result.source_refs == ()
    assert result.earliest_date is None and result.latest_date is None
    assert snapshot.captured_at == OBSERVED

    more = tuple(
        sample.model_copy(
            update={
                "project_id": uuid4(),
                "remaining_days": days,
                "source": sample.source.model_copy(update={"resource_id": uuid4()}),
            }
        )
        for days in (4, 11)
    )
    measured = forecast_plan(snapshot, (*excluded, *more))
    assert measured.status == "ESTIMATED"
    assert (measured.earliest_date, measured.latest_date) == (date(2026, 12, 7), date(2026, 12, 14))
    assert {row.resource_id: row for row in measured.source_refs} == {
        row.source.resource_id: row.source for row in (sample, *more)
    }
    assert measured.observed_at == OBSERVED
    assert measured.comparison_basis == snapshot.comparison_basis
    assert (
        forecast_plan(snapshot.model_copy(update={"comparison_basis": None}), more).status
        == "UNKNOWN"
    )
