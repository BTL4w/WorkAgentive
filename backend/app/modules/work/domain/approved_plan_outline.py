"""The approved shareable direction and its original business record mapping."""

from typing import Literal
from uuid import UUID

from pydantic import JsonValue

from work_management_ai.schemas.progressive_planning import DraftBinding, StrictPlanningModel
from work_management_ai.workflows.planning.adaptive_materialization import SharedPlanOutline


class ApprovedOutlineRevision(StrictPlanningModel):
    proposal_id: UUID
    proposal_version: int
    approval_id: UUID


class ApprovedPlanOutlineV1(StrictPlanningModel):
    schema_version: Literal["approved-plan-outline.v1"] = "approved-plan-outline.v1"
    proposal_id: UUID
    proposal_version: int
    approval_id: UUID
    draft_binding: DraftBinding
    review_fingerprint: str
    outline: SharedPlanOutline
    remaining_item_ids: tuple[UUID, ...]
    task_ids_by_plan_item: dict[UUID, UUID]
    milestone_ids_by_plan_item: dict[UUID, UUID]

    deferred_item_ids: tuple[UUID, ...] = ()
    structural_revision: ApprovedOutlineRevision | None = None

    def completion_context(self) -> dict[str, JsonValue]:
        """Report approved scope and open work without inferring acceptance from task status."""

        remaining = frozenset(self.remaining_item_ids)
        return {
            "objective": self.outline.objective,
            "scope_in": list(self.outline.scope_in),
            "scope_out": list(self.outline.scope_out),
            "deliverables": [
                {
                    "title": item.title,
                    "requiredness": item.requiredness,
                    "condition": item.condition,
                    "condition_met": item.condition_met,
                    "acceptance_criteria": [
                        {"statement": criterion.statement, "requiredness": criterion.requiredness}
                        for criterion in item.acceptance_criteria
                    ],
                }
                for item in self.outline.deliverables
            ],
            "success_criteria": [
                {
                    "statement": item.statement,
                    "requiredness": item.requiredness,
                    "condition": item.condition,
                    "condition_met": item.condition_met,
                }
                for item in self.outline.success_criteria
            ],
            "remaining_item_count": len(remaining),
            "remaining_items": [
                item.title for item in self.outline.work_items if item.id in remaining
            ],
            "completion_assessment": "UNVERIFIED",
        }
