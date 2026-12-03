"""Versioned review for a bounded schedule change on an existing Project."""

from datetime import date, datetime
from typing import Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from work_management_ai.workflows.planning.planning_assessment import (
    CompletionAssessment,
    PlanningForecast,
)

LIVE_SCHEDULE_REPAIR = "live-schedule-repair.v1"
LIVE_SCHEDULE_CONTENT_KEY = "live_schedule_repair"


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ScheduleRepairScope(Contract):
    task_ids: tuple[UUID, ...] = Field(min_length=1)
    week_ids: tuple[UUID, ...] = Field(min_length=1, max_length=2)


class ScheduleTaskChange(Contract):
    task_id: UUID
    project_week_id: UUID | None = None
    due_date: date | None = None
    estimated_effort_hours: int | None = Field(default=None, strict=True, ge=1, le=10_000)

    @model_validator(mode="after")
    def require_change(self) -> Self:
        fields = self.model_fields_set
        if fields == {"task_id"}:
            raise ValueError("a schedule change needs at least one field")
        if ("project_week_id" in fields and self.project_week_id is None) or (
            "estimated_effort_hours" in fields and self.estimated_effort_hours is None
        ):
            raise ValueError("week and effort cannot be cleared")
        return self


class ScheduleValues(Contract):
    project_week_id: UUID | None
    due_date: date | None
    estimated_effort_hours: int | None


class ScheduleTaskVersion(Contract):
    task_id: UUID
    title: str
    expected_version: int = Field(ge=1)
    before: ScheduleValues
    after: ScheduleValues


class LivePlanWriteSet(Contract):
    tasks: tuple[ScheduleTaskVersion, ...] = Field(min_length=1)


class ScheduleTaskRead(Contract):
    task_id: UUID
    project_week_id: UUID | None
    due_date: date | None
    status: str
    milestone_id: UUID | None


class ScheduleWeekRead(Contract):
    week_id: UUID
    start_date: date
    end_date: date
    status: str


class ScheduleMilestoneRead(Contract):
    milestone_id: UUID
    target_date: date | None


class ScheduleDependencyRead(Contract):
    predecessor_id: UUID
    successor_id: UUID


class LivePlanReadSet(Contract):
    incident_task_ids: tuple[UUID, ...]
    tasks: tuple[ScheduleTaskRead, ...]
    weeks: tuple[ScheduleWeekRead, ...]
    milestones: tuple[ScheduleMilestoneRead, ...]
    incident_dependencies: tuple[ScheduleDependencyRead, ...]
    approved_deadline: date | None
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")


class ScheduleRepairFinding(Contract):
    code: str
    status: Literal["BLOCKED", "INCONCLUSIVE"]
    task_ids: tuple[UUID, ...] = ()


class ScheduleDependencyImpact(Contract):
    predecessor_id: UUID
    successor_id: UUID
    due_date_gap_days: int | None
    predecessor_status: str


class ScheduleDeliverableImpact(Contract):
    deliverable_id: UUID
    title: str


class ScheduleRepairPreview(Contract):
    schema_version: Literal["live-schedule-repair.v1"] = "live-schedule-repair.v1"
    project_id: UUID
    scope: ScheduleRepairScope
    read_set: LivePlanReadSet
    write_set: LivePlanWriteSet
    affected_task_ids: tuple[UUID, ...]
    dependency_impact: tuple[ScheduleDependencyImpact, ...]
    affected_deliverables: tuple[ScheduleDeliverableImpact, ...]
    findings: tuple[ScheduleRepairFinding, ...]

    @property
    def can_approve(self) -> bool:
        return all(finding.status != "BLOCKED" for finding in self.findings)


class ScheduleRepairPrepared(Contract):
    review: ScheduleRepairPreview
    proposal_id: UUID | None = None
    proposal_version: int | None = None
    approval_id: UUID | None = None


class ApprovedRepairReceipt(Contract):
    project_id: UUID
    updated_task_ids: tuple[UUID, ...]


class LiveCriterionProgress(Contract):
    criterion_id: UUID
    statement: str
    status: Literal["ATTESTED", "MISSING_EVIDENCE"]
    completion_check_id: UUID | None = None
    requiredness: Literal["REQUIRED", "OPTIONAL", "CONDITIONAL"] | None = None


class LiveTaskProgress(Contract):
    task_id: UUID
    plan_item_id: UUID
    title: str
    status: str
    project_week_id: UUID | None
    due_date: date | None
    estimated_effort_hours: int | None
    criteria: tuple[LiveCriterionProgress, ...]
    open_blocker_ids: tuple[UUID, ...] = ()
    blocking_predecessor_ids: tuple[UUID, ...] = ()


class LiveDeliverableProgress(Contract):
    deliverable_id: UUID
    title: str
    requiredness: Literal["REQUIRED", "OPTIONAL", "CONDITIONAL"]
    condition_met: bool | None
    remaining_plan_item_ids: tuple[UUID, ...]
    criteria: tuple[LiveCriterionProgress, ...]
    tasks: tuple[LiveTaskProgress, ...]


class DeliverableProgress(Contract):
    project_id: UUID
    captured_at: datetime
    outline_available: bool
    deliverables: tuple[LiveDeliverableProgress, ...] = ()
    success_criteria: tuple[LiveCriterionProgress, ...] = ()
    completion_assessment: CompletionAssessment | None = None
    forecast: PlanningForecast | None = None
