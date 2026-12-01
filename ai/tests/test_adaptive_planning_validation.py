"""Cổng Save từ chối graph hỏng và giữ được draft có xung đột feasibility."""

from uuid import UUID

import pytest

from work_management_ai.schemas.adaptive_planning import DraftConstraint, PlanningDraftV2
from work_management_ai.workflows.planning.adaptive_validation import (
    PlanningValidationContext,
    validate_draft_integrity,
)


def _draft_data() -> dict[str, object]:
    return {
        "schema_version": "planning-draft.v2",
        "objective": {
            "value": "Release the website",
            "status": "USER_STATED",
            "source_refs": ["msg"],
        },
        "deliverables": [{"id": UUID(int=1), "title": "Site", "requiredness": "REQUIRED"}],
        "work_items": [_item(2, 1), _item(3, 1)],
    }


def _item(number: int, parent: int, *, kind: str = "TASK") -> dict[str, object]:
    return {
        "plan_item_id": UUID(int=number),
        "parent_id": UUID(int=parent),
        "kind": kind,
        "title": f"Item {number}",
        "maturity": "OUTLINED",
    }


def _edge(predecessor: int, successor: int) -> dict[str, UUID]:
    return {"predecessor_id": UUID(int=predecessor), "successor_id": UUID(int=successor)}


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        (
            {"work_items": [_item(2, 3, kind="WORK_PACKAGE"), _item(3, 2, kind="WORK_PACKAGE")]},
            "PARENT_CYCLE",
        ),
        ({"work_items": [_item(2, 3), _item(3, 1)]}, "PARENT_TYPE_INVALID"),
        ({"work_items": [_item(2, 99)]}, "PARENT_REF_UNKNOWN"),
        ({"dependencies": [_edge(1, 3)]}, "DEPENDENCY_TYPE_INVALID"),
        ({"dependencies": [_edge(99, 3)]}, "DEPENDENCY_REF_UNKNOWN"),
        ({"dependencies": [_edge(2, 2)]}, "DEPENDENCY_SELF_EDGE"),
        ({"dependencies": [_edge(2, 3), _edge(2, 3)]}, "DEPENDENCY_DUPLICATE"),
        ({"dependencies": [_edge(2, 3), _edge(3, 2)]}, "DEPENDENCY_CYCLE"),
        ({"work_items": [_item(2, 1), _item(2, 1)]}, "ID_DUPLICATE"),
        (
            {
                "success_criteria": [
                    {"id": UUID(int=1), "statement": "Deploy site", "requiredness": "REQUIRED"}
                ]
            },
            "ID_DUPLICATE",
        ),
    ],
)
def test_draft_gate_blocks_invalid_graph_but_keeps_capacity_conflict(
    changes: dict[str, object], code: str
) -> None:
    draft = PlanningDraftV2.model_validate({**_draft_data(), **changes})
    findings = validate_draft_integrity(
        draft, PlanningValidationContext(permitted_source_refs=frozenset({"msg"}))
    )
    assert next(f for f in findings if f.code == code).blocking_gates == (
        "SAVE",
        "PREPARE",
        "APPLY",
    )


def test_draft_gate_checks_nested_evidence_without_echoing_denied_refs() -> None:
    data = _draft_data()
    data["deliverables"] = [
        {
            "id": UUID(int=1),
            "title": "Site",
            "requiredness": "CONDITIONAL",
            "condition": {"statement": "Add map if public", "source_refs": ["msg", "denied"]},
        }
    ]
    findings = validate_draft_integrity(
        PlanningDraftV2.model_validate(data),
        PlanningValidationContext(permitted_source_refs=frozenset({"msg"})),
    )
    (finding,) = findings
    assert finding.code == "SOURCE_NOT_PERMITTED" and "SAVE" in finding.blocking_gates
    assert finding.evidence_refs == ("msg",)
    assert "denied" not in str(finding)


@pytest.mark.parametrize("hours", [12, None])
def test_hard_capacity_has_prepare_apply_gate_without_blocking_save(hours: int | None) -> None:
    data = _draft_data()
    data["work_items"] = [
        {**_item(2, 1), "estimated_effort_hours": 12},
        {**_item(3, 1), "estimated_effort_hours": hours},
    ]
    data["constraints"] = [
        {
            "id": UUID(int=4),
            "kind": "CAPACITY",
            "hardness": "HARD",
            "description": "Available in the first delivery window",
            "unit": "HOURS",
            "limit": {"value": 20, "status": "AUTHORIZED_SOURCE", "source_refs": ["availability"]},
            "affected_item_ids": [UUID(int=2), UUID(int=3)],
        }
    ]
    draft = PlanningDraftV2.model_validate(data)
    (finding,) = validate_draft_integrity(
        draft,
        PlanningValidationContext(
            permitted_source_refs=frozenset({"msg", "availability"}),
            trusted_constraints=draft.constraints,
        ),
    )
    assert finding.code == ("CAPACITY_EXCEEDED" if hours else "CAPACITY_INCONCLUSIVE")
    assert finding.blocking_gates == ("PREPARE", "APPLY")


def test_protected_constraint_cannot_be_removed_from_draft() -> None:
    trusted = DraftConstraint[UUID].model_validate(
        {
            "id": UUID(int=4),
            "kind": "DEADLINE",
            "hardness": "HARD",
            "description": "Deliver before the review",
            "unit": "CALENDAR_DAYS",
            "limit": {"value": 2, "status": "USER_STATED", "source_refs": ["msg"]},
        }
    )
    findings = validate_draft_integrity(
        PlanningDraftV2.model_validate(_draft_data()),
        PlanningValidationContext(
            permitted_source_refs=frozenset({"msg"}),
            trusted_constraints=(trusted,),
        ),
    )
    (finding,) = findings
    assert finding.code == "TRUSTED_CONSTRAINT_CHANGED"
    assert "SAVE" in finding.blocking_gates


def test_valid_parent_chain_is_saveable_even_if_draft_dates_conflict() -> None:
    data = _draft_data()
    data["work_items"] = [
        _item(4, 1, kind="WORK_PACKAGE"),
        {**_item(2, 4), "schedule": {"start_day": 0, "end_day": 2}},
        {**_item(3, 4), "schedule": {"start_day": 1, "end_day": 3}},
    ]
    data["dependencies"] = [_edge(2, 3)]
    (finding,) = validate_draft_integrity(
        PlanningDraftV2.model_validate(data),
        PlanningValidationContext(permitted_source_refs=frozenset({"msg"})),
    )
    assert finding.code == "DEPENDENCY_SCHEDULE_CONFLICT"
    assert finding.blocking_gates == ("PREPARE", "APPLY")


def test_relative_hard_deadline_conflict_keeps_draft_saveable() -> None:
    data = _draft_data()
    data["work_items"] = [
        {**_item(2, 1), "schedule": {"start_day": 0, "end_day": 2}},
        {**_item(3, 1), "schedule": {"start_day": 0, "end_day": 3}},
    ]
    data["constraints"] = [
        {
            "id": UUID(int=4),
            "kind": "DEADLINE",
            "hardness": "HARD",
            "description": "Deliver by the end of the second day",
            "unit": "CALENDAR_DAYS",
            "limit": {"value": 2, "status": "USER_STATED", "source_refs": ["msg"]},
        }
    ]
    draft = PlanningDraftV2.model_validate(data)
    (finding,) = validate_draft_integrity(
        draft,
        PlanningValidationContext(
            permitted_source_refs=frozenset({"msg"}), trusted_constraints=draft.constraints
        ),
    )
    assert finding.code == "DEADLINE_SCHEDULE_CONFLICT"
    assert finding.affected_entities == (str(UUID(int=4)), str(UUID(int=3)))
    assert finding.blocking_gates == ("PREPARE", "APPLY")


def test_duration_beyond_scheduled_window_does_not_block_save() -> None:
    data = _draft_data()
    data["work_items"] = [
        {**_item(2, 1), "duration_days": 3, "schedule": {"start_day": 0, "end_day": 2}},
        {**_item(3, 1), "duration_days": 1, "schedule": {"start_day": 0, "end_day": 2}},
    ]
    (finding,) = validate_draft_integrity(
        PlanningDraftV2.model_validate(data),
        PlanningValidationContext(permitted_source_refs=frozenset({"msg"})),
    )
    assert finding.code == "DURATION_EXCEEDS_SCHEDULE"
    assert finding.affected_entities == (str(UUID(int=2)),)
    assert finding.blocking_gates == ("PREPARE", "APPLY")


@pytest.mark.parametrize(
    ("kind", "unit", "limit", "code"),
    [
        ("DEADLINE", "CALENDAR_DAYS", 2, "DEADLINE_SCHEDULE_CONFLICT"),
        ("CAPACITY", "HOURS", 20, "CAPACITY_EXCEEDED"),
        ("DEADLINE", "WORKING_DAYS", 2, "DEADLINE_INCONCLUSIVE"),
    ],
)
def test_hard_constraints_include_work_package_descendants(
    kind: str, unit: str, limit: int, code: str
) -> None:
    data = _draft_data()
    data["work_items"] = [
        _item(4, 1, kind="WORK_PACKAGE"),
        _item(5, 4, kind="WORK_PACKAGE"),
        {**_item(2, 5), "estimated_effort_hours": 25, "schedule": {"start_day": 0, "end_day": 3}},
        {**_item(3, 1), "estimated_effort_hours": 200, "schedule": {"start_day": 0, "end_day": 20}},
    ]
    data["constraints"] = [
        {
            "id": UUID(int=6),
            "kind": kind,
            "hardness": "HARD",
            "description": "First milestone limit",
            "unit": unit,
            "limit": {"value": limit, "status": "USER_STATED", "source_refs": ["msg"]},
            "affected_item_ids": [UUID(int=4)],
        }
    ]
    draft = PlanningDraftV2.model_validate(data)
    (finding,) = validate_draft_integrity(
        draft,
        PlanningValidationContext(
            permitted_source_refs=frozenset({"msg"}), trusted_constraints=draft.constraints
        ),
    )
    assert finding.code == code and finding.blocking_gates == ("PREPARE", "APPLY")
    assert str(UUID(int=2)) in finding.affected_entities
    assert str(UUID(int=3)) not in finding.affected_entities
    if code == "CAPACITY_EXCEEDED":
        assert "25 hours" in finding.resolution
