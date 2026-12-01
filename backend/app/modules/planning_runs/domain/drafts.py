"""Backend-owned operational draft snapshots, separate from business plans."""

from dataclasses import dataclass, field
from datetime import date
from uuid import UUID

from pydantic import Field

from work_management_ai.schemas.adaptive_planning import DraftConstraint
from work_management_ai.schemas.progressive_planning import DraftBinding, StrictPlanningModel
from work_management_ai.workflows.planning.adaptive_materialization import MaterializationScope


@dataclass(frozen=True, slots=True)
class DraftContent:
    content: dict[str, object]
    question: dict[str, object] | None = None
    validation: dict[str, object] = field(default_factory=lambda: dict[str, object]())
    versions: dict[str, str] = field(default_factory=lambda: dict[str, str]())
    change_summary: str | None = None


@dataclass(frozen=True, slots=True)
class PlanningDraftSnapshot:
    draft_id: UUID
    workflow_run_id: UUID
    draft_version: int
    current_version: int
    fingerprint: str
    content: DraftContent
    can_prepare: bool = True
    suggested_anchor_date: date | None = None


class AdaptivePreparation(StrictPlanningModel):
    """Application-bound Prepare input, including any independently confirmed evidence."""

    binding: DraftBinding
    scope: MaterializationScope
    confirmed_constraints: tuple[DraftConstraint[UUID], ...] = ()
    confirmed_conditions: dict[UUID, bool] = Field(default_factory=dict[UUID, bool])


@dataclass(frozen=True, slots=True)
class PreparedPlanningAction:
    workflow_run_id: UUID
    proposal_id: UUID
    proposal_version: int
    approval_id: UUID
    draft_id: UUID
    draft_version: int
    fingerprint: str
    review_fingerprint: str | None = None
