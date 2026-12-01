"""Versioned adaptive planning content with separate candidate and stored IDs."""

from collections.abc import Mapping
from typing import Annotated, Literal, Self, cast
from uuid import UUID

from pydantic import Field, StringConstraints, model_validator

from work_management_ai.schemas.progressive_planning import PlanningField, StrictPlanningModel

NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
TemporaryRef = Annotated[
    str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$", max_length=128)
]
PositiveInt = Annotated[int, Field(strict=True, gt=0)]
DayOffset = Annotated[int, Field(strict=True, ge=0)]

type Requiredness = Literal["REQUIRED", "OPTIONAL", "CONDITIONAL"]
type PlanningMaturity = Literal["CONCEPT", "OUTLINED", "DETAILED"]


class DraftCondition(StrictPlanningModel):
    statement: NonBlank
    source_refs: tuple[str, ...] = ()
    # Describes who can confirm the condition. The backend derives authority.
    confirmation_required_from: NonBlank | None = None

    @model_validator(mode="after")
    def require_confirmation_basis(self) -> Self:
        if not self.source_refs and self.confirmation_required_from is None:
            raise ValueError("a condition requires a source or reviewer")
        return self


class _ConditionalRequiredness(StrictPlanningModel):
    requiredness: Requiredness
    requiredness_basis: PlanningField = Field(default_factory=PlanningField)
    condition: DraftCondition | None = None

    @model_validator(mode="after")
    def require_matching_condition(self) -> Self:
        if self.requiredness == "CONDITIONAL" and self.condition is None:
            raise ValueError("conditional requiredness requires a condition")
        if self.requiredness != "CONDITIONAL" and self.condition is not None:
            raise ValueError("only conditional requiredness can have a condition")
        return self


class DraftSuccessCriterion[RefT: (str, UUID)](_ConditionalRequiredness):
    id: RefT
    statement: NonBlank
    verification: NonBlank | None = None
    source_refs: tuple[str, ...] = ()


class DraftAcceptanceCriterion[RefT: (str, UUID)](StrictPlanningModel):
    id: RefT
    statement: NonBlank
    verification: NonBlank | None = None
    requiredness: Literal["REQUIRED", "OPTIONAL"]
    source_refs: tuple[str, ...] = ()


class DraftDeliverable[RefT: (str, UUID)](_ConditionalRequiredness):
    id: RefT
    title: NonBlank
    # The containing draft's objective is the goal this deliverable supports.
    expected_outcome: PlanningField = Field(default_factory=PlanningField)
    acceptance_criteria: tuple[DraftAcceptanceCriterion[RefT], ...] = ()


class DraftSchedule(StrictPlanningModel):
    """Relative calendar days with a zero-based start and an exclusive end."""

    start_day: DayOffset
    end_day: DayOffset
    source_refs: tuple[str, ...] = ()

    @model_validator(mode="after")
    def check_interval(self) -> Self:
        if self.end_day <= self.start_day:
            raise ValueError("end_day must be after start_day")
        return self


class DraftWorkItem[RefT: (str, UUID)](StrictPlanningModel):
    plan_item_id: RefT
    parent_id: RefT
    kind: Literal["WORK_PACKAGE", "TASK"]
    title: NonBlank
    description: NonBlank | None = None
    expected_outcome: PlanningField = Field(default_factory=PlanningField)
    acceptance_criteria: tuple[DraftAcceptanceCriterion[RefT], ...] = ()
    maturity: PlanningMaturity
    priority: Literal["LOW", "MEDIUM", "HIGH"] | None = None
    schedule: DraftSchedule | None = None
    duration_days: PositiveInt | None = None
    estimated_effort_hours: PositiveInt | None = None
    estimate_source_refs: tuple[str, ...] = ()


class DraftDependency[RefT: (str, UUID)](StrictPlanningModel):
    predecessor_id: RefT
    successor_id: RefT
    kind: Literal["FINISH_TO_START"] = "FINISH_TO_START"


class DraftConstraint[RefT: (str, UUID)](StrictPlanningModel):
    id: RefT
    kind: Literal["CAPACITY", "DEADLINE", "BUDGET", "OTHER"]
    hardness: Literal["HARD", "SOFT"]
    description: NonBlank
    limit: PlanningField
    unit: NonBlank
    affected_item_ids: tuple[RefT, ...] = ()

    @model_validator(mode="before")
    @classmethod
    def check_numeric_limit(cls, data: object) -> object:
        # Inspect raw input before the shared v1 PlanningField can coerce it.
        if not isinstance(data, Mapping):
            return data
        fields = cast(Mapping[str, object], data)
        unit = fields.get("unit")
        if not isinstance(unit, str) or (fields.get("kind"), unit.strip()) not in (
            ("CAPACITY", "HOURS"),
            ("DEADLINE", "CALENDAR_DAYS"),
        ):
            return fields
        limit = fields.get("limit")
        if isinstance(limit, PlanningField):
            value = limit.value
        elif isinstance(limit, Mapping):
            value = cast(Mapping[str, object], limit).get("value")
        else:
            return fields
        if value is not None and (type(value) is not int or value < 0):
            raise ValueError("an hour or relative day limit must be a nonnegative integer")
        return fields


class DraftAssumption[RefT: (str, UUID)](StrictPlanningModel):
    id: RefT
    statement: NonBlank
    reason: NonBlank
    verification: NonBlank
    affected_item_ids: tuple[RefT, ...] = ()
    source_refs: tuple[str, ...] = ()


class DraftMilestone[RefT: (str, UUID)](StrictPlanningModel):
    id: RefT
    title: NonBlank
    deliverable_ids: Annotated[tuple[RefT, ...], Field(min_length=1)]
    target_day: DayOffset | None = None
    source_refs: tuple[str, ...] = ()


class DraftReviewCheckpoint[RefT: (str, UUID)](StrictPlanningModel):
    id: RefT
    trigger: NonBlank
    decision: NonBlank
    affected_item_ids: tuple[RefT, ...] = ()
    source_refs: tuple[str, ...] = ()


class _DraftContent[RefT: (str, UUID)](StrictPlanningModel):
    objective: PlanningField
    horizon_days: PositiveInt | None = None
    scope_in: tuple[PlanningField, ...] = ()
    scope_out: tuple[PlanningField, ...] = ()
    success_criteria: tuple[DraftSuccessCriterion[RefT], ...] = ()
    deliverables: tuple[DraftDeliverable[RefT], ...] = ()
    work_items: tuple[DraftWorkItem[RefT], ...] = ()
    dependencies: tuple[DraftDependency[RefT], ...] = ()
    milestones: tuple[DraftMilestone[RefT], ...] = ()
    constraints: tuple[DraftConstraint[RefT], ...] = ()
    assumptions: tuple[DraftAssumption[RefT], ...] = ()
    review_checkpoints: tuple[DraftReviewCheckpoint[RefT], ...] = ()


class PlanningDraftV2(_DraftContent[UUID]):
    """Snapshot with stable IDs assigned by the application when saving."""

    schema_version: Literal["planning-draft.v2"]


class PlanningDraftCandidate(_DraftContent[TemporaryRef]):
    """Model proposal. Refs are local to this candidate and confer no authority."""

    schema_version: Literal["planning-draft-candidate.v1"]
