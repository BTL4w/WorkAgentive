"""Deterministic eligibility, shareable outline, and projection for draft v2."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Annotated, Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field

from work_management_ai.schemas.adaptive_planning import (
    DraftDependency,
    DraftWorkItem,
    PlanningDraftV2,
    PlanningMaturity,
    Requiredness,
)
from work_management_ai.schemas.planning import (
    PlanningModelOutput,
    ProposedDependency,
    ProposedGoal,
    ProposedMilestone,
    ProposedProject,
    ProposedProjectWeek,
    ProposedTask,
)
from work_management_ai.schemas.progressive_planning import DraftBinding, StrictPlanningModel
from work_management_ai.workflows.planning.adaptive_validation import (
    PlanningFinding,
    PlanningValidationContext,
    validate_draft_integrity,
)
from work_management_ai.workflows.planning.verifier import (
    PlanningVerificationContext,
    verify_plan,
)

MAX_MATERIALIZATION_HORIZON_DAYS = 3650
_UNVERIFIED_CONTEXT = PlanningValidationContext()


class MaterializationScope(StrictPlanningModel):
    # Same maximum calendar range as the progressive draft schema.
    horizon_days: Annotated[int, Field(strict=True, ge=1, le=MAX_MATERIALIZATION_HORIZON_DAYS)]
    selected_item_ids: tuple[UUID, ...] | None = None
    project_id: UUID | None = None


class ExistingTaskRef(StrictPlanningModel):
    """Authorized existing-task evidence for assessing a live-project scope."""

    plan_item_id: UUID
    task_id: UUID
    project_id: UUID
    finish_date: date | None = None


@dataclass(frozen=True, slots=True)
class ReadinessEvidence:
    can_start: bool | None = None
    prerequisites: Mapping[UUID, bool | None] = field(default_factory=dict[UUID, bool | None])


class ExecutionReadinessResult(StrictPlanningModel):
    item_id: UUID
    status: Literal["READY", "BLOCKED", "UNKNOWN"]
    blocking_predecessors: tuple[UUID, ...] = ()


def derive_execution_readiness(
    item_id: UUID, evidence: ReadinessEvidence
) -> ExecutionReadinessResult:
    blocked = tuple(
        sorted(ref for ref, complete in evidence.prerequisites.items() if complete is False)
    )
    if blocked or evidence.can_start is False:
        return ExecutionReadinessResult(
            item_id=item_id, status="BLOCKED", blocking_predecessors=blocked
        )
    if evidence.can_start is True and all(
        value is True for value in evidence.prerequisites.values()
    ):
        return ExecutionReadinessResult(item_id=item_id, status="READY")
    return ExecutionReadinessResult(item_id=item_id, status="UNKNOWN")


class SharedCriterion(StrictPlanningModel):
    id: UUID
    statement: str
    verification: str | None
    requiredness: Requiredness
    condition: str | None = None
    condition_met: bool | None = None


class SharedDeliverable(StrictPlanningModel):
    id: UUID
    title: str
    expected_outcome: str | int | tuple[str, ...] | None
    requiredness: Requiredness
    condition: str | None
    condition_met: bool | None = None
    acceptance_criteria: tuple[SharedCriterion, ...]


class SharedWorkItem(StrictPlanningModel):
    id: UUID
    parent_id: UUID
    kind: Literal["WORK_PACKAGE", "TASK"]
    title: str
    maturity: PlanningMaturity
    acceptance_criteria: tuple[SharedCriterion, ...]


class SharedMilestone(StrictPlanningModel):
    id: UUID
    title: str
    deliverable_ids: tuple[UUID, ...]


class SharedCheckpoint(StrictPlanningModel):
    trigger: str
    decision: str
    affected_item_ids: tuple[UUID, ...]


class SharedPlanOutline(StrictPlanningModel):
    objective: str
    scope_in: tuple[str, ...]
    scope_out: tuple[str, ...]
    success_criteria: tuple[SharedCriterion, ...]
    deliverables: tuple[SharedDeliverable, ...]
    work_items: tuple[SharedWorkItem, ...]
    milestones: tuple[SharedMilestone, ...]
    dependencies: tuple[DraftDependency[UUID], ...]
    review_checkpoints: tuple[SharedCheckpoint, ...]


class MaterializationEligibility(StrictPlanningModel):
    item_id: UUID
    status: Literal["ELIGIBLE", "INELIGIBLE"]
    reasons: tuple[str, ...] = ()


class ExistingDependency(StrictPlanningModel):
    predecessor_task_id: UUID
    successor_plan_item_id: UUID


class SelectedTaskDates(StrictPlanningModel):
    item_id: UUID
    start_date: date
    due_date: date


class MaterializationResult(StrictPlanningModel):
    eligibility: tuple[MaterializationEligibility, ...]
    findings: tuple[PlanningFinding, ...]
    outline: SharedPlanOutline
    selected_item_ids: tuple[UUID, ...]
    remaining_item_ids: tuple[UUID, ...]
    selected_dates: tuple[SelectedTaskDates, ...] = ()
    existing_dependencies: tuple[ExistingDependency, ...] = ()
    projection: PlanningModelOutput | None = None
    applies_through: date | None = None


class PlanningReviewContent(StrictPlanningModel):
    schema_version: Literal["planning-review.v1"] = "planning-review.v1"
    binding: DraftBinding
    scope: MaterializationScope
    calendar_anchor: date
    timezone: str
    outline: SharedPlanOutline
    eligibility: tuple[MaterializationEligibility, ...]
    selected_item_ids: tuple[UUID, ...]
    remaining_item_ids: tuple[UUID, ...]
    selected_dates: tuple[SelectedTaskDates, ...]
    findings: tuple[PlanningFinding, ...]
    applies_through: date
    confirmed_constraint_ids: tuple[UUID, ...] = ()


class PlanningReviewV1(PlanningReviewContent):
    fingerprint: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


def shareable_plan_outline(
    draft: PlanningDraftV2, conditions: Mapping[UUID, bool]
) -> SharedPlanOutline:
    def text_value(value: str | int | list[str] | None) -> str | int | tuple[str, ...] | None:
        return tuple(value) if isinstance(value, list) else value

    def scope_entries(values: tuple[str | int | list[str] | None, ...]) -> tuple[str, ...]:
        return tuple(
            entry
            for value in values
            if value is not None
            for entry in (value if isinstance(value, list) else [str(value)])
        )

    def criteria(item: DraftWorkItem[UUID]) -> tuple[SharedCriterion, ...]:
        return tuple(
            SharedCriterion(
                id=c.id,
                statement=c.statement,
                verification=c.verification,
                requiredness=c.requiredness,
            )
            for c in item.acceptance_criteria
        )

    return SharedPlanOutline(
        objective=str(draft.objective.value),
        scope_in=scope_entries(tuple(f.value for f in draft.scope_in)),
        scope_out=scope_entries(tuple(f.value for f in draft.scope_out)),
        success_criteria=tuple(
            SharedCriterion(
                id=c.id,
                statement=c.statement,
                verification=c.verification,
                requiredness=c.requiredness,
                condition=c.condition.statement if c.condition else None,
                condition_met=conditions.get(c.id) if c.condition is not None else None,
            )
            for c in draft.success_criteria
        ),
        deliverables=tuple(
            SharedDeliverable(
                id=d.id,
                title=d.title,
                expected_outcome=text_value(d.expected_outcome.value),
                requiredness=d.requiredness,
                condition=d.condition.statement if d.condition else None,
                condition_met=conditions.get(d.id) if d.condition is not None else None,
                acceptance_criteria=tuple(
                    SharedCriterion(
                        id=c.id,
                        statement=c.statement,
                        verification=c.verification,
                        requiredness=c.requiredness,
                    )
                    for c in d.acceptance_criteria
                ),
            )
            for d in draft.deliverables
        ),
        work_items=tuple(
            SharedWorkItem(
                id=item.plan_item_id,
                parent_id=item.parent_id,
                kind=item.kind,
                title=item.title,
                maturity=item.maturity,
                acceptance_criteria=criteria(item),
            )
            for item in draft.work_items
        ),
        milestones=tuple(
            SharedMilestone(id=m.id, title=m.title, deliverable_ids=m.deliverable_ids)
            for m in draft.milestones
        ),
        dependencies=draft.dependencies,
        review_checkpoints=tuple(
            SharedCheckpoint(
                trigger=c.trigger, decision=c.decision, affected_item_ids=c.affected_item_ids
            )
            for c in draft.review_checkpoints
        ),
    )


def _block(code: str, resolution: str, *ids: UUID | str) -> PlanningFinding:
    return PlanningFinding(
        code, "ERROR", ("PREPARE", "APPLY"), tuple(map(str, ids)), (), resolution
    )


def _task_reasons(item: DraftWorkItem[UUID], scope: MaterializationScope) -> tuple[str, ...]:
    reasons: list[str] = []
    if item.kind != "TASK":
        return ("WORK_PACKAGE_OUTLINE",)
    if item.maturity != "DETAILED":
        reasons.append("DETAIL_REQUIRED")
    if item.schedule is None:
        reasons.append("SCHEDULE_REQUIRED")
    elif item.schedule.end_day > scope.horizon_days:
        reasons.append("OUTSIDE_HORIZON")
    if item.estimated_effort_hours is None:
        reasons.append("EFFORT_REQUIRED")
    if not item.acceptance_criteria:
        reasons.append("ACCEPTANCE_CRITERIA_REQUIRED")
    return tuple(reasons)


def has_task_with_preparation_fields(draft: PlanningDraftV2) -> bool:
    """Check the fields needed to offer Prepare before the scope and anchor are chosen."""
    horizon = draft.horizon_days or MAX_MATERIALIZATION_HORIZON_DAYS
    if horizon > MAX_MATERIALIZATION_HORIZON_DAYS:
        return False
    scope = MaterializationScope(horizon_days=horizon)
    return any(not _task_reasons(item, scope) for item in draft.work_items)


def _deliverable_id(
    item: DraftWorkItem[UUID], items: Mapping[UUID, DraftWorkItem[UUID]]
) -> UUID | None:
    path = {item.plan_item_id}
    parent_id = item.parent_id
    while parent_id in items:
        if parent_id in path:
            return None
        path.add(parent_id)
        parent_id = items[parent_id].parent_id
    return parent_id


def _dependency_findings(
    draft: PlanningDraftV2,
    selected: frozenset[UUID],
    tasks: Mapping[UUID, DraftWorkItem[UUID]],
    existing: Mapping[UUID, ExistingTaskRef],
    anchor: date,
) -> tuple[list[PlanningFinding], tuple[ExistingDependency, ...]]:
    findings: list[PlanningFinding] = []
    external: list[ExistingDependency] = []
    for edge in draft.dependencies:
        if edge.successor_id not in selected or edge.predecessor_id in selected:
            continue
        predecessor = existing.get(edge.predecessor_id)
        if predecessor is None:
            findings.append(
                _block(
                    "PREDECESSOR_NOT_SELECTED",
                    "Include or refine the prerequisite before preparing its successor.",
                    edge.predecessor_id,
                    edge.successor_id,
                )
            )
            continue
        successor = tasks[edge.successor_id]
        if predecessor.finish_date is None or successor.schedule is None:
            findings.append(
                _block(
                    "PREDECESSOR_SCHEDULE_UNKNOWN",
                    "Verify the predecessor finish and successor start.",
                    edge.predecessor_id,
                    edge.successor_id,
                )
            )
        elif (predecessor.finish_date - anchor).days >= successor.schedule.start_day:
            findings.append(
                _block(
                    "DEPENDENCY_SCHEDULE_CONFLICT",
                    "Schedule the successor after its existing predecessor ends.",
                    edge.predecessor_id,
                    edge.successor_id,
                )
            )
        external.append(
            ExistingDependency(
                predecessor_task_id=predecessor.task_id, successor_plan_item_id=edge.successor_id
            )
        )
    return findings, tuple(external)


def _project(
    draft: PlanningDraftV2,
    selected: frozenset[UUID],
    scope: MaterializationScope,
    anchor: date,
    context: PlanningValidationContext,
    parents: Mapping[UUID, UUID],
    conditions: Mapping[UUID, bool],
) -> tuple[PlanningModelOutput, date]:
    def day(end: int) -> date:
        return anchor + timedelta(days=end - 1)

    deadline_days = [
        c.limit.value
        for c in context.trusted_constraints
        if c.kind == "DEADLINE"
        and c.hardness == "HARD"
        and not c.affected_item_ids
        and c.unit == "CALENDAR_DAYS"
        and type(c.limit.value) is int
        and c.limit.status in {"USER_STATED", "AUTHORIZED_SOURCE"}
    ]
    deadline = day(min(deadline_days)) if deadline_days else None
    tasks = [item for item in draft.work_items if item.plan_item_id in selected]
    covered = {parents[item.plan_item_id] for item in tasks}
    unfinished = set(parents.values()) - covered
    unfinished |= {parent for ref, parent in parents.items() if ref not in selected}
    milestones = [
        m
        for m in draft.milestones
        if m.target_day is not None
        and 1 <= m.target_day <= scope.horizon_days
        and set(m.deliverable_ids) <= covered
        and not set(m.deliverable_ids) & unfinished
    ]
    last = max(
        *(item.schedule.end_day for item in tasks if item.schedule is not None),
        *(m.target_day for m in milestones if m.target_day is not None),
        1,
    )
    objective = str(draft.objective.value)
    projected_tasks: list[ProposedTask] = []
    for task in tasks:
        assert task.schedule is not None and task.estimated_effort_hours is not None
        matching = [m for m in milestones if parents[task.plan_item_id] in m.deliverable_ids]
        projected_tasks.append(
            ProposedTask(
                ref=str(task.plan_item_id),
                project_week_ref=f"week-{(task.schedule.end_day - 1) // 7 + 1}",
                milestone_ref=str(matching[0].id) if len(matching) == 1 else None,
                title=task.title,
                description=task.description,
                due_date=day(task.schedule.end_day),
                required_skill_labels=[],
                estimated_effort_hours=task.estimated_effort_hours,
                acceptance_criteria=[criterion.statement for criterion in task.acceptance_criteria],
            )
        )

    return PlanningModelOutput(
        project=ProposedProject(
            title=objective, description=None, start_date=anchor, due_date=deadline
        ),
        goal=ProposedGoal(
            title=objective,
            description=None,
            expected_outcomes=[
                c.statement
                for c in draft.success_criteria
                if c.requiredness != "CONDITIONAL" or conditions.get(c.id) is True
            ],
            target_date=deadline,
        ),
        project_weeks=[
            ProposedProjectWeek(
                ref=f"week-{start // 7 + 1}",
                week_number=start // 7 + 1,
                start_date=day(start + 1),
                end_date=day(min(start + 7, last)),
                objective=objective,
            )
            for start in range(0, last, 7)
        ],
        milestones=[
            ProposedMilestone(
                ref=str(m.id), title=m.title, description=None, due_date=day(m.target_day)
            )
            for m in milestones
            if m.target_day is not None
        ],
        tasks=projected_tasks,
        dependencies=[
            ProposedDependency(
                predecessor_ref=str(e.predecessor_id), successor_ref=str(e.successor_id)
            )
            for e in draft.dependencies
            if {e.predecessor_id, e.successor_id} <= selected
        ],
        assumptions=[],
    ), day(last)


def evaluate_materialization(
    draft: PlanningDraftV2,
    scope: MaterializationScope,
    anchor: date,
    timezone: str,
    *,
    existing_tasks: tuple[ExistingTaskRef, ...] = (),
    context: PlanningValidationContext = _UNVERIFIED_CONTEXT,
    confirmed_conditions: Mapping[UUID, bool] | None = None,
) -> MaterializationResult:
    try:
        ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError) as error:
        raise ValueError("invalid planning timezone") from error
    conditions: Mapping[UUID, bool] = (
        confirmed_conditions if confirmed_conditions is not None else {}
    )
    items = {item.plan_item_id: item for item in draft.work_items}
    existing = {
        item.plan_item_id: item for item in existing_tasks if item.project_id == scope.project_id
    }
    reasons = {ref: _task_reasons(item, scope) for ref, item in items.items()}
    parents = {
        ref: parent
        for ref, item in items.items()
        if item.kind == "TASK" and (parent := _deliverable_id(item, items)) is not None
    }
    inapplicable = {
        deliverable.id
        for deliverable in draft.deliverables
        if deliverable.requiredness == "CONDITIONAL" and conditions.get(deliverable.id) is False
    }
    for ref, parent in parents.items():
        if parent in inapplicable:
            reasons[ref] = (*reasons[ref], "CONDITION_NOT_MET")
    default_ids = tuple(
        ref for ref, issues in reasons.items() if not issues and ref not in existing
    )
    requested = scope.selected_item_ids if scope.selected_item_ids is not None else default_ids
    selected = frozenset(ref for ref in requested if ref in items and ref not in existing)
    findings = list(
        validate_draft_integrity(
            draft,
            context,
            commitment_item_ids=selected,
            external_predecessor_ids=frozenset(existing),
        )
    )
    if draft.horizon_days is not None and scope.horizon_days != draft.horizon_days:
        findings.append(_block("HORIZON_MISMATCH", "Use the horizon saved in the draft."))
    if not selected:
        findings.append(
            _block(
                "EMPTY_MATERIALIZATION_SCOPE",
                "Select eligible near-term work or refine the outline.",
            )
        )
    if len(requested) != len(set(requested)):
        findings.append(_block("SELECTION_DUPLICATE", "Select each work item only once."))
    for ref in dict.fromkeys(requested):
        if ref not in selected:
            findings.append(
                _block("ITEM_NOT_AVAILABLE", "Select an available draft work item.", ref)
            )
            continue
        findings.extend(
            _block(code, "Refine the requested work item or select a different scope.", ref)
            for code in reasons[ref]
        )

    deps: tuple[ExistingDependency, ...] = ()
    projection: PlanningModelOutput | None = None
    through: date | None = None
    if not any("SAVE" in f.blocking_gates for f in findings):
        deliverable_ids = {parents[ref] for ref in selected if ref in parents}
        for deliverable in draft.deliverables:
            if deliverable.id not in deliverable_ids:
                continue
            if deliverable.requiredness == "CONDITIONAL" and deliverable.id not in conditions:
                findings.append(
                    _block(
                        "CONDITION_UNCONFIRMED",
                        "Confirm the selected deliverable's condition.",
                        deliverable.id,
                        *(
                            ref
                            for ref in items
                            if ref in selected and parents.get(ref) == deliverable.id
                        ),
                    )
                )
            if (
                deliverable.requiredness == "REQUIRED" or conditions.get(deliverable.id) is True
            ) and not any(c.requiredness == "REQUIRED" for c in deliverable.acceptance_criteria):
                findings.append(
                    _block(
                        "DELIVERABLE_CRITERIA_REQUIRED",
                        "Add a required acceptance criterion to the deliverable.",
                        deliverable.id,
                        *(
                            ref
                            for ref in items
                            if ref in selected and parents.get(ref) == deliverable.id
                        ),
                    )
                )
        for criterion in draft.success_criteria:
            if criterion.requiredness == "CONDITIONAL" and criterion.id not in conditions:
                findings.append(
                    _block(
                        "CONDITION_UNCONFIRMED",
                        "Confirm the project success criterion's condition.",
                        criterion.id,
                    )
                )
        dependency_findings, deps = _dependency_findings(draft, selected, items, existing, anchor)
        findings.extend(dependency_findings)

        if not any("PREPARE" in f.blocking_gates for f in findings):
            try:
                projection, through = _project(
                    draft, selected, scope, anchor, context, parents, conditions
                )
            except OverflowError:
                findings.append(
                    _block("CALENDAR_OUT_OF_RANGE", "Choose dates within the supported calendar.")
                )
            else:
                validation = verify_plan(projection, PlanningVerificationContext())
                findings.extend(
                    _block(item.code, "Correct the proposed business projection.", item.path)
                    for item in validation.errors
                )
                findings.extend(
                    PlanningFinding(
                        item.code,
                        "WARNING",
                        (),
                        (item.path,),
                        (),
                        "Review the proposed business projection.",
                    )
                    for item in validation.warnings
                )
                if not validation.can_approve:
                    projection, through = None, None

    for ref in selected:
        additional = tuple(
            f.code
            for f in findings
            if "PREPARE" in f.blocking_gates and str(ref) in f.affected_entities
        )
        reasons[ref] = tuple(dict.fromkeys((*reasons[ref], *additional)))

    dates: list[SelectedTaskDates] = []
    if projection is not None:
        for task in projection.tasks:
            item = items[UUID(task.ref)]
            assert item.schedule is not None and task.due_date is not None
            dates.append(
                SelectedTaskDates(
                    item_id=item.plan_item_id,
                    start_date=anchor + timedelta(days=item.schedule.start_day),
                    due_date=task.due_date,
                )
            )
    return MaterializationResult(
        eligibility=tuple(
            MaterializationEligibility(
                item_id=ref,
                status="INELIGIBLE" if issues else "ELIGIBLE",
                reasons=issues,
            )
            for ref, issues in reasons.items()
        ),
        findings=tuple(findings),
        outline=shareable_plan_outline(draft, conditions),
        selected_item_ids=tuple(ref for ref in items if ref in selected),
        remaining_item_ids=tuple(
            ref for ref in items if ref not in selected and ref not in existing
        ),
        selected_dates=tuple(dates),
        existing_dependencies=deps,
        projection=projection,
        applies_through=through,
    )
