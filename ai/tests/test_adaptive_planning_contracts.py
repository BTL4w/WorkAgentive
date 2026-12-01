"""Wire contracts for persisted plans and model candidates."""

import hashlib
from pathlib import Path
from uuid import UUID

import pytest
from pydantic import ValidationError

from work_management_ai.schemas.adaptive_planning import (
    DraftConstraint,
    DraftSchedule,
    PlanningDraftCandidate,
    PlanningDraftV2,
)
from work_management_ai.schemas.progressive_planning import PlanningDraft


def test_v2_detailed_task_allows_unknown_schedule_and_effort() -> None:
    draft = PlanningDraftV2.model_validate(
        {
            "schema_version": "planning-draft.v2",
            "objective": {"value": "Ship catalog", "status": "USER_STATED", "source_refs": ["msg"]},
            "deliverables": [
                {"id": str(UUID(int=1)), "title": "Catalog", "requiredness": "REQUIRED"}
            ],
            "work_items": [
                {
                    "plan_item_id": str(UUID(int=2)),
                    "parent_id": str(UUID(int=1)),
                    "kind": "TASK",
                    "title": "Build catalog page",
                    "maturity": "DETAILED",
                    "expected_outcome": {
                        "value": "Catalog can be browsed",
                        "status": "USER_STATED",
                        "source_refs": ["msg"],
                    },
                    "acceptance_criteria": [
                        {
                            "id": str(UUID(int=3)),
                            "statement": "List five products",
                            "requiredness": "REQUIRED",
                        }
                    ],
                }
            ],
        }
    )
    (task,) = draft.work_items
    assert task.plan_item_id == UUID(int=2)
    assert task.maturity == "DETAILED"
    assert task.schedule is None and task.estimated_effort_hours is None
    assert task.duration_days is None
    assert PlanningDraftV2.model_validate_json(draft.model_dump_json()) == draft


def test_v2_requiredness_requires_condition_and_traceable_deliverable() -> None:
    def data(deliverable: dict[str, object]) -> dict[str, object]:
        return {
            "schema_version": "planning-draft-candidate.v1",
            "objective": {"value": "Launch site", "status": "USER_STATED", "source_refs": ["msg"]},
            "deliverables": [{"id": "tmp-site", "title": "Site", **deliverable}],
            "work_items": [
                {
                    "plan_item_id": "tmp-task",
                    "parent_id": "tmp-site",
                    "kind": "TASK",
                    "title": "Add map",
                    "maturity": "OUTLINED",
                    "priority": "HIGH",
                }
            ],
        }

    with pytest.raises(ValidationError, match="requires a condition"):
        PlanningDraftCandidate.model_validate(data({"requiredness": "CONDITIONAL"}))
    with pytest.raises(ValidationError, match="source or reviewer"):
        PlanningDraftCandidate.model_validate(
            data(
                {"requiredness": "CONDITIONAL", "condition": {"statement": "If the site is public"}}
            )
        )

    conditional = PlanningDraftCandidate.model_validate(
        data(
            {
                "requiredness": "CONDITIONAL",
                "condition": {
                    "statement": "If the site is public",
                    "confirmation_required_from": "Project manager",
                },
            }
        )
    )
    assert conditional.deliverables[0].condition is not None
    optional = PlanningDraftCandidate.model_validate(data({"requiredness": "OPTIONAL"}))
    assert optional.deliverables[0].requiredness == "OPTIONAL"
    assert optional.work_items[0].priority == "HIGH"
    assert optional.work_items[0].parent_id == optional.deliverables[0].id
    with pytest.raises(ValidationError):
        PlanningDraftV2.model_validate(optional.model_dump())


@pytest.mark.parametrize("end_day", [0, 2])
def test_relative_schedule_rejects_nonpositive_interval(end_day: int) -> None:
    with pytest.raises(ValidationError, match="end_day must be after start_day"):
        DraftSchedule(start_day=2, end_day=end_day)
    assert DraftSchedule(start_day=0, end_day=1).end_day == 1


def test_v1_snapshot_serialization_keeps_existing_fingerprint() -> None:
    fixture = Path(__file__).parent / "fixtures/progressive_planning/en.json"
    snapshot = PlanningDraft.model_validate_json(fixture.read_bytes())
    fingerprint = hashlib.sha256(snapshot.model_dump_json().encode()).hexdigest()
    assert snapshot.schema_version == "planning-draft.v1"
    assert fingerprint == "865bb580b51984bf5e3390335b0ecd447c9b1e4bdbfb728bdfc6058c4de3f7b7"


@pytest.mark.parametrize("amount", [True, 20.0, "20", -1])
def test_capacity_hours_require_a_nonnegative_integer(amount: object) -> None:
    with pytest.raises(ValidationError, match="nonnegative integer"):
        DraftConstraint[UUID].model_validate(
            {
                "id": UUID(int=4),
                "kind": "CAPACITY",
                "hardness": "HARD",
                "description": "Hours available for the selected tasks",
                "unit": "HOURS",
                "limit": {"value": amount, "status": "AUTHORIZED_SOURCE", "source_refs": ["msg"]},
            }
        )
