"""Immutable review of scoped structural changes to an approved Project outline."""

from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints

from app.modules.planning_runs.domain.live_plan_change import (
    LIVE_SCHEDULE_REPAIR,
    Contract,
    ScheduleDeliverableImpact,
    ScheduleWeekRead,
)
from app.modules.planning_runs.domain.models import ProposalValidationError
from work_management_ai.workflows.planning.adaptive_materialization import (
    ExecutionReadinessResult,
    ExistingTaskRef,
    MaterializationScope,
    SharedWorkItem,
)

LIVE_STRUCTURAL_REPAIR = "live-structural-repair.v1"
LIVE_STRUCTURAL_CONTENT_KEY = "live_structural_repair"
LIVE_REPAIR_WORKFLOW_VERSIONS = frozenset({LIVE_SCHEDULE_REPAIR, LIVE_STRUCTURAL_REPAIR})

OutlineTitle = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
]
CriterionText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)
]


class StructuralRepairValidationError(ProposalValidationError):
    def __init__(self, reason_code: str) -> None:
        super().__init__(reason_code)
        self.reason_code = reason_code


class StructuralRepairScope(Contract):
    outline_item_ids: tuple[UUID, ...] = Field(default=(), max_length=100)
    task_ids: tuple[UUID, ...] = Field(default=(), max_length=100)
    week_ids: tuple[UUID, ...] = Field(default=(), max_length=20)


class RefineOutline(Contract):
    kind: Literal["refine_outline"]
    parent_id: UUID
    item_id: UUID
    item_kind: Literal["WORK_PACKAGE", "TASK"]
    title: OutlineTitle
    acceptance_criterion_id: UUID | None = None
    acceptance_criterion: CriterionText | None = None


class DeferOutline(Contract):
    kind: Literal["defer_outline"]
    item_id: UUID


class CreateUnassignedTask(Contract):
    kind: Literal["create_unassigned_task"]
    item_id: UUID
    project_week_id: UUID
    due_date: date | None = None
    estimated_effort_hours: int = Field(strict=True, ge=1, le=10_000)


class StructuralEndpoint(Contract):
    kind: Literal["task", "plan_item"]
    id: UUID


class AddDependency(Contract):
    kind: Literal["add_dependency"]
    predecessor: StructuralEndpoint
    successor: StructuralEndpoint


class RemoveDependency(Contract):
    kind: Literal["remove_dependency"]
    predecessor: StructuralEndpoint
    successor: StructuralEndpoint


StructuralChange = Annotated[
    RefineOutline | DeferOutline | CreateUnassignedTask | AddDependency | RemoveDependency,
    Field(discriminator="kind"),
]


class StructuralRepairPrepareRequest(Contract):
    scope: StructuralRepairScope
    patch: tuple[StructuralChange, ...] = Field(min_length=1, max_length=50)


class StructuralOutlineSource(Contract):
    proposal_id: UUID
    proposal_version: int
    approval_id: UUID
    digest: str


class StructuralTaskRead(Contract):
    task_id: UUID
    title: str
    status: str
    project_week_id: UUID | None
    due_date: date | None = None


class StructuralDependency(Contract):
    predecessor: StructuralEndpoint
    successor: StructuralEndpoint


class ExistingStructuralDependency(StructuralDependency):
    dependency_id: UUID
    expected_version: int


class StructuralMilestoneRead(Contract):
    milestone_id: UUID
    name: str
    target_date: date | None


class StructuralReadSet(Contract):
    outline_source: StructuralOutlineSource
    tasks: tuple[StructuralTaskRead, ...]
    weeks: tuple[ScheduleWeekRead, ...]
    incident_dependencies: tuple[ExistingStructuralDependency, ...]
    milestones: tuple[StructuralMilestoneRead, ...] = ()
    approved_deadline: date | None = None


class StructuralNewTask(Contract):
    item: SharedWorkItem
    project_week_id: UUID
    due_date: date | None
    estimated_effort_hours: int
    milestone_id: UUID | None = None


class StructuralWriteSet(Contract):
    new_items: tuple[SharedWorkItem, ...]
    deferred_items: tuple[SharedWorkItem, ...]
    new_tasks: tuple[StructuralNewTask, ...]
    added_dependencies: tuple[StructuralDependency, ...]
    removed_dependencies: tuple[ExistingStructuralDependency, ...]
    baseline_week_ids: tuple[UUID, ...] = ()


class StructuralFinding(Contract):
    code: Literal[
        "STRUCTURAL_DEPENDENCY_TIMING_UNVERIFIED", "STRUCTURAL_CAPACITY_EVIDENCE_UNAVAILABLE"
    ]
    status: Literal["INCONCLUSIVE"] = "INCONCLUSIVE"
    affected: tuple[StructuralEndpoint, ...]


class StructuralRepairPreview(Contract):
    schema_version: Literal["live-structural-repair.v1"] = LIVE_STRUCTURAL_REPAIR
    project_id: UUID
    scope: StructuralRepairScope
    patch: tuple[StructuralChange, ...]
    materialization_scope: MaterializationScope | None
    existing_tasks: tuple[ExistingTaskRef, ...]
    read_set: StructuralReadSet
    write_set: StructuralWriteSet
    affected_deliverables: tuple[ScheduleDeliverableImpact, ...]
    affected_task_ids: tuple[UUID, ...] = ()
    readiness: tuple[ExecutionReadinessResult, ...]
    findings: tuple[StructuralFinding, ...] = ()


class StructuralRepairPrepared(Contract):
    review: StructuralRepairPreview
    proposal_id: UUID
    proposal_version: int
    approval_id: UUID
