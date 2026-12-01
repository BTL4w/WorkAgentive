"""The prepare gate preserves the outline and projects only eligible work."""

from dataclasses import replace
from datetime import date
from uuid import UUID

from work_management_ai.schemas.adaptive_planning import PlanningDraftV2
from work_management_ai.workflows.planning.adaptive_materialization import (
    ExistingTaskRef,
    MaterializationScope,
    ReadinessEvidence,
    derive_execution_readiness,
    evaluate_materialization,
)
from work_management_ai.workflows.planning.adaptive_validation import PlanningValidationContext

D = UUID(int=1)
A = UUID(int=2)
B = UUID(int=3)
PROJECT = UUID(int=4)
ANCHOR = date(2027, 1, 4)
CONTEXT = PlanningValidationContext(permitted_source_refs=frozenset({"brief", "private:123"}))


def draft(*, effort: int | None = 4, dependency: bool = False) -> PlanningDraftV2:
    return PlanningDraftV2.model_validate(
        {
            "schema_version": "planning-draft.v2",
            "objective": {
                "value": "Publish the course",
                "source_refs": ["brief"],
                "status": "USER_STATED",
            },
            "deliverables": [
                {
                    "id": D,
                    "title": "Course",
                    "requiredness": "REQUIRED",
                    "acceptance_criteria": [
                        {
                            "id": UUID(int=8),
                            "statement": "Course published",
                            "requiredness": "REQUIRED",
                        }
                    ],
                },
                {"id": UUID(int=9), "title": "Optional handout", "requiredness": "OPTIONAL"},
                {
                    "id": UUID(int=10),
                    "title": "Translation",
                    "requiredness": "CONDITIONAL",
                    "condition": {
                        "statement": "New audience confirmed",
                        "source_refs": ["private:123"],
                    },
                },
            ],
            "work_items": [
                {
                    "plan_item_id": A,
                    "parent_id": D,
                    "kind": "TASK",
                    "title": "Publish",
                    "maturity": "DETAILED",
                    "schedule": {"start_day": 1, "end_day": 3},
                    "estimated_effort_hours": effort,
                    "acceptance_criteria": [
                        {
                            "id": UUID(int=11),
                            "statement": "Live URL verified",
                            "requiredness": "REQUIRED",
                        }
                    ],
                },
                {
                    "plan_item_id": B,
                    "parent_id": D,
                    "kind": "TASK",
                    "title": "Refine onboarding",
                    "maturity": "OUTLINED",
                },
            ],
            "dependencies": [{"predecessor_id": B, "successor_id": A}] if dependency else [],
            "assumptions": [
                {
                    "id": UUID(int=12),
                    "statement": "private note",
                    "reason": "private reason",
                    "verification": "check",
                }
            ],
        }
    )


def test_materialization_preserves_outline_and_unconfirmed_project_due_date() -> None:
    result = evaluate_materialization(
        draft(),
        MaterializationScope(horizon_days=7),
        ANCHOR,
        "UTC",
        context=CONTEXT,
    )
    assert result.projection is not None
    assert result.projection.project.due_date is None
    assert result.projection.project_weeks[0].end_date == date(2027, 1, 6)
    assert [task.ref for task in result.projection.tasks] == [str(A)]
    assert result.remaining_item_ids == (B,)
    assert [entry.start_date for entry in result.selected_dates] == [date(2027, 1, 5)]
    assert [entry.due_date for entry in result.selected_dates] == [date(2027, 1, 6)]
    assert [d.requiredness for d in result.outline.deliverables] == [
        "REQUIRED",
        "OPTIONAL",
        "CONDITIONAL",
    ]
    public = result.outline.model_dump_json()
    assert "private:123" not in public and "private note" not in public


def test_missing_effort_in_explicit_commit_scope_blocks_prepare() -> None:
    result = evaluate_materialization(
        draft(effort=None),
        MaterializationScope(horizon_days=7, selected_item_ids=(A,)),
        ANCHOR,
        "UTC",
        context=CONTEXT,
    )
    assert result.projection is None
    assert result.eligibility[0].status == "INELIGIBLE"
    assert "EFFORT_REQUIRED" in {f.code for f in result.findings}


def test_existing_predecessor_can_block_execution_without_blocking_eligibility() -> None:
    scope = MaterializationScope(horizon_days=7, selected_item_ids=(A,), project_id=PROJECT)
    result = evaluate_materialization(draft(dependency=True), scope, ANCHOR, "UTC", context=CONTEXT)
    assert result.projection is None
    assert "PREDECESSOR_NOT_SELECTED" in {f.code for f in result.findings}
    existing = ExistingTaskRef(
        plan_item_id=B, task_id=UUID(int=5), project_id=PROJECT, finish_date=ANCHOR
    )
    prepared = evaluate_materialization(
        draft(dependency=True),
        scope,
        ANCHOR,
        "UTC",
        existing_tasks=(existing,),
        context=CONTEXT,
    )
    assert prepared.projection is not None
    assert len(prepared.existing_dependencies) == 1
    assert (
        derive_execution_readiness(A, ReadinessEvidence(prerequisites={B: False})).status
        == "BLOCKED"
    )
    assert (
        derive_execution_readiness(
            A, ReadinessEvidence(can_start=True, prerequisites={B: True})
        ).status
        == "READY"
    )
    assert (
        derive_execution_readiness(A, ReadinessEvidence(prerequisites={B: True})).status
        == "UNKNOWN"
    )


def test_prepare_rechecks_selected_capacity_without_counting_outline_effort() -> None:
    raw = draft().model_dump(mode="json")
    raw["constraints"] = [
        {
            "id": str(UUID(int=15)),
            "kind": "CAPACITY",
            "hardness": "HARD",
            "description": "Confirmed capacity",
            "unit": "HOURS",
            "limit": {"value": 3, "status": "USER_STATED", "source_refs": ["brief"]},
        }
    ]
    constrained = PlanningDraftV2.model_validate(raw)
    scope = MaterializationScope(horizon_days=7)
    unknown = evaluate_materialization(constrained, scope, ANCHOR, "UTC", context=CONTEXT)
    assert (
        "CAPACITY_INCONCLUSIVE" in {f.code for f in unknown.findings} and unknown.projection is None
    )
    known = evaluate_materialization(
        constrained,
        scope,
        ANCHOR,
        "UTC",
        context=replace(CONTEXT, trusted_constraints=constrained.constraints),
    )
    assert "CAPACITY_EXCEEDED" in {f.code for f in known.findings} and known.projection is None


def test_bad_dependency_ref_and_cycle_block_prepare() -> None:
    for edges, code in (
        ([(UUID(int=88), A)], "DEPENDENCY_REF_UNKNOWN"),
        ([(A, B), (B, A)], "DEPENDENCY_CYCLE"),
    ):
        raw = draft().model_dump(mode="json")
        raw["dependencies"] = [{"predecessor_id": str(p), "successor_id": str(s)} for p, s in edges]
        result = evaluate_materialization(
            PlanningDraftV2.model_validate(raw),
            MaterializationScope(horizon_days=7),
            ANCHOR,
            "UTC",
            context=CONTEXT,
        )
        assert result.projection is None
        assert code in {f.code for f in result.findings}


def test_false_conditions_keep_inapplicable_work_and_outcomes_out_of_the_projection() -> None:
    raw = draft().model_dump(mode="json")
    criterion_id = UUID(int=20)
    conditional = UUID(int=21)
    raw["success_criteria"] = [
        {
            "id": criterion_id,
            "statement": "Translate course",
            "requiredness": "CONDITIONAL",
            "condition": {"statement": "Translation required", "source_refs": ["brief"]},
        }
    ]
    raw["deliverables"] = [
        {
            "id": D,
            "title": "Course",
            "requiredness": "CONDITIONAL",
            "condition": {"statement": "Course approved", "source_refs": ["brief"]},
        },
        {"id": conditional, "title": "Handout", "requiredness": "OPTIONAL"},
    ]
    raw_items = draft().work_items
    raw["work_items"] = [
        raw_items[0].model_dump(),
        {
            **raw_items[0].model_dump(),
            "plan_item_id": B,
            "parent_id": conditional,
            "acceptance_criteria": [
                {"id": UUID(int=22), "statement": "Handout printed", "requiredness": "REQUIRED"}
            ],
        },
    ]
    candidate = PlanningDraftV2.model_validate(raw)
    conditions = {criterion_id: False, D: False}
    automatic = evaluate_materialization(
        candidate,
        MaterializationScope(horizon_days=7),
        ANCHOR,
        "UTC",
        context=CONTEXT,
        confirmed_conditions=conditions,
    )
    assert automatic.projection is not None
    assert automatic.selected_item_ids == (B,)
    assert automatic.projection.goal.expected_outcomes == []
    assert automatic.outline.success_criteria[0].condition_met is False

    requested = evaluate_materialization(
        candidate,
        MaterializationScope(horizon_days=7, selected_item_ids=(A,)),
        ANCHOR,
        "UTC",
        context=CONTEXT,
        confirmed_conditions=conditions,
    )
    assert requested.projection is None
    assert "CONDITION_NOT_MET" in {f.code for f in requested.findings}


def test_shareable_outline_preserves_list_valued_scope() -> None:
    raw = draft().model_dump(mode="json")
    raw["scope_out"] = [
        {
            "value": ["Translate", "Publish in print"],
            "status": "USER_STATED",
            "source_refs": ["brief"],
        }
    ]
    result = evaluate_materialization(
        PlanningDraftV2.model_validate(raw),
        MaterializationScope(horizon_days=7),
        ANCHOR,
        "UTC",
        context=CONTEXT,
    )
    assert result.outline.scope_out == ("Translate", "Publish in print")
