"""Read-only assessment of approved planning outcomes and comparable history."""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import UTC, date, timedelta
from typing import Literal, Protocol
from uuid import UUID

from pydantic import AwareDatetime, Field

from work_management_ai.schemas.adaptive_planning import Requiredness
from work_management_ai.schemas.progressive_planning import StrictPlanningModel
from work_management_ai.workflows.planning.adaptive_materialization import (
    SharedCriterion,
    SharedPlanOutline,
)

type AssessmentStatus = Literal["SATISFIED", "MISSING", "UNKNOWN", "OPTIONAL"]


class AssessedOutlineSource(StrictPlanningModel):
    proposal_id: UUID
    proposal_version: int = Field(ge=1)
    approval_id: UUID


class OutlineRevisionView(Protocol):
    @property
    def proposal_id(self) -> UUID: ...
    @property
    def proposal_version(self) -> int: ...
    @property
    def approval_id(self) -> UUID: ...


class ApprovedOutlineView(OutlineRevisionView, Protocol):
    @property
    def outline(self) -> SharedPlanOutline: ...
    @property
    def remaining_item_ids(self) -> Sequence[UUID]: ...
    @property
    def task_ids_by_plan_item(self) -> Mapping[UUID, UUID]: ...
    @property
    def structural_revision(self) -> OutlineRevisionView | None: ...


class TaskCriterionProgressView(Protocol):
    @property
    def status(self) -> str: ...
    @property
    def completion_check_id(self) -> UUID | None: ...


class TaskProgressView(Protocol):
    @property
    def task_id(self) -> UUID: ...
    @property
    def plan_item_id(self) -> UUID: ...
    @property
    def status(self) -> str: ...
    @property
    def criteria(self) -> Sequence[TaskCriterionProgressView]: ...


class DeliverableProgressView(Protocol):
    @property
    def tasks(self) -> Sequence[TaskProgressView]: ...


class CompletionProgressView(Protocol):
    @property
    def project_id(self) -> UUID: ...
    @property
    def captured_at(self) -> AwareDatetime: ...
    @property
    def deliverables(self) -> Sequence[DeliverableProgressView]: ...


class PlanningEvidenceSource(StrictPlanningModel):
    resource_type: str = Field(min_length=1)
    resource_id: UUID
    resource_version: int = Field(ge=1)
    observed_at: AwareDatetime


class OutcomeEvidence(StrictPlanningModel):
    """An authorized record that verifies an approved outcome at an exact revision."""

    project_id: UUID
    criterion_id: UUID
    outline_source: AssessedOutlineSource
    source: PlanningEvidenceSource


class CriterionAssessment(StrictPlanningModel):
    criterion_id: UUID
    deliverable_id: UUID | None = None
    work_item_id: UUID | None = None
    statement: str
    verification: str | None = None
    status: AssessmentStatus
    reason: Literal["OPTIONAL_SCOPE", "CONDITION_UNRESOLVED", "EVIDENCE_MISSING", "VERIFIED"]
    evidence: tuple[PlanningEvidenceSource, ...] = ()


class DeliverableAssessment(StrictPlanningModel):
    deliverable_id: UUID
    status: AssessmentStatus
    reason: Literal[
        "OPTIONAL_SCOPE",
        "CONDITION_UNRESOLVED",
        "WORK_REMAINS",
        "TASK_PROGRESS_UNAVAILABLE",
        "REQUIRED_CRITERIA_UNDEFINED",
        "CRITERIA_UNVERIFIED",
        "TASK_CRITERIA_UNVERIFIED",
        "VERIFIED",
    ]
    remaining_plan_item_ids: tuple[UUID, ...] = ()
    unfinished_task_ids: tuple[UUID, ...] = ()
    unavailable_task_ids: tuple[UUID, ...] = ()
    unverified_task_ids: tuple[UUID, ...] = ()


class CompletionAssessment(StrictPlanningModel):
    schema_version: Literal["completion-assessment.v1"] = "completion-assessment.v1"
    project_id: UUID
    observed_at: AwareDatetime
    outline_source: AssessedOutlineSource
    status: Literal["READY_FOR_CLOSURE_REVIEW", "INCOMPLETE", "UNKNOWN"]
    criteria: tuple[CriterionAssessment, ...]
    deliverables: tuple[DeliverableAssessment, ...]


def deliverable_branches(outline: SharedPlanOutline) -> dict[UUID, set[UUID]]:
    children: dict[UUID, list[UUID]] = defaultdict(list)
    for item in outline.work_items:
        children[item.parent_id].append(item.id)
    branches: dict[UUID, set[UUID]] = {}
    for deliverable in outline.deliverables:
        branch: set[UUID] = set()
        pending = list(children[deliverable.id])
        while pending:
            item_id = pending.pop()
            if item_id not in branch:
                branch.add(item_id)
                pending.extend(children[item_id])
        branches[deliverable.id] = branch
    return branches


def _applicability(requiredness: Requiredness, condition_met: bool | None) -> AssessmentStatus:
    if requiredness == "OPTIONAL" or (requiredness == "CONDITIONAL" and condition_met is False):
        return "OPTIONAL"
    if requiredness == "CONDITIONAL" and condition_met is None:
        return "UNKNOWN"
    return "SATISFIED"


def _assess_criterion(
    criterion: SharedCriterion,
    evidence: Sequence[PlanningEvidenceSource],
    *,
    deliverable_id: UUID | None = None,
    work_item_id: UUID | None = None,
    parent_applicability: AssessmentStatus = "SATISFIED",
) -> CriterionAssessment:
    applies = _applicability(criterion.requiredness, criterion.condition_met)
    if "OPTIONAL" in (applies, parent_applicability):
        status, reason = "OPTIONAL", "OPTIONAL_SCOPE"
    elif "UNKNOWN" in (applies, parent_applicability):
        status, reason = "UNKNOWN", "CONDITION_UNRESOLVED"
    elif evidence:
        status, reason = "SATISFIED", "VERIFIED"
    else:
        status, reason = "MISSING", "EVIDENCE_MISSING"
    return CriterionAssessment(
        criterion_id=criterion.id,
        deliverable_id=deliverable_id,
        work_item_id=work_item_id,
        statement=criterion.statement,
        verification=criterion.verification,
        status=status,
        reason=reason,
        evidence=tuple(evidence) if status == "SATISFIED" else (),
    )


def _assess_deliverable(
    deliverable_id: UUID,
    applies: AssessmentStatus,
    criteria: Sequence[CriterionAssessment],
    remaining: tuple[UUID, ...],
    unfinished: tuple[UUID, ...],
    unavailable: tuple[UUID, ...],
    unverified: tuple[UUID, ...],
) -> DeliverableAssessment:
    criterion_states = {row.status for row in criteria} - {"OPTIONAL"}
    if applies == "OPTIONAL":
        status, reason = "OPTIONAL", "OPTIONAL_SCOPE"
    elif applies == "UNKNOWN":
        status, reason = "UNKNOWN", "CONDITION_UNRESOLVED"
    elif remaining or unfinished:
        status, reason = "MISSING", "WORK_REMAINS"
    elif "MISSING" in criterion_states:
        status, reason = "MISSING", "CRITERIA_UNVERIFIED"
    elif unverified:
        status, reason = "MISSING", "TASK_CRITERIA_UNVERIFIED"
    elif unavailable:
        status, reason = "UNKNOWN", "TASK_PROGRESS_UNAVAILABLE"
    elif not any(row.work_item_id is None and row.status != "OPTIONAL" for row in criteria):
        status, reason = "UNKNOWN", "REQUIRED_CRITERIA_UNDEFINED"
    elif "UNKNOWN" in criterion_states:
        status, reason = "UNKNOWN", "CONDITION_UNRESOLVED"
    else:
        status, reason = "SATISFIED", "VERIFIED"
    return DeliverableAssessment(
        deliverable_id=deliverable_id,
        status=status,
        reason=reason,
        remaining_plan_item_ids=remaining,
        unfinished_task_ids=unfinished,
        unavailable_task_ids=unavailable,
        unverified_task_ids=unverified,
    )


def assess_completion(
    approved: ApprovedOutlineView,
    progress: CompletionProgressView,
    *,
    evidence: Sequence[OutcomeEvidence] = (),
) -> CompletionAssessment:
    """Assess from one authorized Project read and outcome records bound to its criteria.

    Task attestations describe Task completion. The outcome records here must verify
    Project or deliverable criteria directly.
    """
    revision = approved.structural_revision or approved
    source = AssessedOutlineSource(
        proposal_id=revision.proposal_id,
        proposal_version=revision.proposal_version,
        approval_id=revision.approval_id,
    )
    by_criterion: dict[UUID, list[PlanningEvidenceSource]] = defaultdict(list)
    for row in evidence:
        if (
            row.project_id == progress.project_id
            and row.outline_source == source
            and row.source.observed_at <= progress.captured_at
        ):
            by_criterion[row.criterion_id].append(row.source)

    outline = approved.outline
    criteria = [_assess_criterion(row, by_criterion[row.id]) for row in outline.success_criteria]
    deliverables: list[DeliverableAssessment] = []
    branches = deliverable_branches(outline)
    observed_tasks = {
        (task.plan_item_id, task.task_id): task
        for deliverable in progress.deliverables
        for task in deliverable.tasks
    }
    # A refined package continues to exist in the outline even when its
    # descendants have all been materialized. Its children carry open scope.
    containers = {item.parent_id for item in outline.work_items}
    unmapped_tasks = {
        item.id
        for item in outline.work_items
        if item.kind == "TASK" and item.id not in approved.task_ids_by_plan_item
    }
    remaining_work = (set(approved.remaining_item_ids) - containers) | unmapped_tasks
    work_packages = {item.id: item for item in outline.work_items if item.kind == "WORK_PACKAGE"}
    mapped_ids = approved.task_ids_by_plan_item
    for deliverable in outline.deliverables:
        applies = _applicability(deliverable.requiredness, deliverable.condition_met)
        branch = branches[deliverable.id]
        rows = [
            _assess_criterion(
                row,
                by_criterion[row.id],
                deliverable_id=deliverable.id,
                parent_applicability=applies,
            )
            for row in deliverable.acceptance_criteria
        ]
        for package_id in sorted(branch & work_packages.keys()):
            rows.extend(
                _assess_criterion(
                    row,
                    by_criterion[row.id],
                    deliverable_id=deliverable.id,
                    work_item_id=package_id,
                    parent_applicability=applies,
                )
                for row in work_packages[package_id].acceptance_criteria
            )
        criteria.extend(rows)
        remaining = remaining_work & branch
        unfinished: list[UUID] = []
        unavailable: list[UUID] = []
        unverified: list[UUID] = []
        for plan_id in sorted(branch & mapped_ids.keys()):
            task_id = mapped_ids[plan_id]
            task = observed_tasks.get((plan_id, task_id))
            if task is None:
                unavailable.append(task_id)
            elif task.status != "DONE":
                unfinished.append(task_id)
            elif any(
                row.status != "ATTESTED" or row.completion_check_id is None for row in task.criteria
            ):
                unverified.append(task_id)
        deliverables.append(
            _assess_deliverable(
                deliverable.id,
                applies,
                rows,
                tuple(sorted(remaining)),
                tuple(unfinished),
                tuple(unavailable),
                tuple(unverified),
            )
        )

    states = {row.status for row in (*criteria, *deliverables)} - {"OPTIONAL"}
    if "MISSING" in states:
        status = "INCOMPLETE"
    elif states == {"SATISFIED"}:
        status = "READY_FOR_CLOSURE_REVIEW"
    else:
        status = "UNKNOWN"
    return CompletionAssessment(
        project_id=progress.project_id,
        observed_at=progress.captured_at,
        outline_source=source,
        status=status,
        criteria=tuple(criteria),
        deliverables=tuple(deliverables),
    )


class LivePlanSnapshot(StrictPlanningModel):
    organization_id: UUID
    project_id: UUID
    captured_at: AwareDatetime
    # Set by a trusted reader when the current Project has a reviewed cohort and stage.
    comparison_basis: str | None = Field(default=None, min_length=1)


class ComparableObservation(StrictPlanningModel):
    organization_id: UUID
    project_id: UUID
    comparison_basis: str = Field(min_length=1)
    remaining_days: int = Field(ge=0, strict=True)
    source: PlanningEvidenceSource


class PlanningForecast(StrictPlanningModel):
    schema_version: Literal["planning-forecast.v1"] = "planning-forecast.v1"
    status: Literal["UNKNOWN", "ESTIMATED"]
    observed_at: AwareDatetime
    comparison_basis: str | None
    earliest_date: date | None = None
    latest_date: date | None = None
    source_refs: tuple[PlanningEvidenceSource, ...] = ()
    reason: Literal["COMPARISON_BASIS_UNAVAILABLE", "INSUFFICIENT_COMPARABLE_HISTORY"] | None = None


def forecast_plan(
    snapshot: LivePlanSnapshot, history: tuple[ComparableObservation, ...]
) -> PlanningForecast:
    """Project a historical range from already-authorized, comparable completed Projects."""
    base = snapshot.captured_at.astimezone(UTC).date()
    max_days = (date.max - base).days
    by_project: dict[UUID, ComparableObservation] = {}
    basis = snapshot.comparison_basis
    if basis is not None:
        for row in history:
            if (
                row.organization_id != snapshot.organization_id
                or row.project_id == snapshot.project_id
                or row.comparison_basis != basis
                or row.source.observed_at > snapshot.captured_at
                or row.remaining_days > max_days
            ):
                continue
            current = by_project.get(row.project_id)
            if current is None or row.source.observed_at > current.source.observed_at:
                by_project[row.project_id] = row
    if len(by_project) < 3:
        return PlanningForecast(
            status="UNKNOWN",
            observed_at=snapshot.captured_at,
            comparison_basis=basis,
            reason=(
                "COMPARISON_BASIS_UNAVAILABLE"
                if basis is None
                else "INSUFFICIENT_COMPARABLE_HISTORY"
            ),
        )
    samples = [by_project[key] for key in sorted(by_project)]
    days = [row.remaining_days for row in samples]
    return PlanningForecast(
        status="ESTIMATED",
        observed_at=snapshot.captured_at,
        comparison_basis=basis,
        earliest_date=base + timedelta(days=min(days)),
        latest_date=base + timedelta(days=max(days)),
        source_refs=tuple(row.source for row in samples),
    )
