"""Draft mutations preserve IDs and enforce the verified scope."""

from dataclasses import replace
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from work_management_ai.schemas.adaptive_planning import (
    DraftDependency,
    PlanningDraftCandidate,
    PlanningDraftV2,
)
from work_management_ai.schemas.progressive_planning import DraftBinding
from work_management_ai.workflows.planning.adaptive_patch import (
    DraftPatch,
    RequestedChangeScope,
    ValidatedDraftScope,
    allocate_candidate_ids,
    apply_draft_patch,
)


def setup() -> tuple[PlanningDraftV2, dict[str, UUID], ValidatedDraftScope]:
    draft, ids = allocate_candidate_ids(
        PlanningDraftCandidate.model_validate(
            {
                "schema_version": "planning-draft-candidate.v1",
                "objective": {
                    "value": "Launch course",
                    "status": "USER_STATED",
                    "source_refs": ["brief"],
                },
                "deliverables": [
                    {
                        "id": name,
                        "title": name,
                        "requiredness": "REQUIRED",
                        "acceptance_criteria": [
                            {
                                "id": name + "-criterion",
                                "statement": "Done",
                                "requiredness": "REQUIRED",
                            }
                        ],
                    }
                    for name in ("A", "B")
                ],
                "work_items": [
                    {
                        "plan_item_id": name,
                        "parent_id": parent,
                        "title": name,
                        "kind": "TASK",
                        "maturity": "DETAILED",
                    }
                    for name, parent in (("T1", "A"), ("T2", "B"))
                ],
            }
        )
    )
    binding = DraftBinding(draft_id=uuid4(), draft_version=1, fingerprint="0" * 64)
    scope = ValidatedDraftScope(
        binding=binding,
        target_ids=frozenset((ids["A"], ids["A-criterion"], ids["T1"])),
        operations=frozenset(
            ("update_acceptance", "update_item", "add_child", "add_dependency", "remove_item")
        ),
        source_refs=frozenset(("brief",)),
        field_masks={ids["A-criterion"]: frozenset({"statement"}), ids["T1"]: frozenset({"title"})},
        node_grants={
            "add_child": frozenset({str(ids["A"])}),
            "remove_item": frozenset({str(ids["T1"])}),
        },
        edge_grants={"add_dependency": frozenset({(str(ids["T1"]), "new")})},
    )
    return draft, ids, scope


def patch_for(scope: ValidatedDraftScope, operations: list[dict[str, object]]) -> DraftPatch:
    return DraftPatch.model_validate({"binding": scope.binding, "operations": operations})


def test_local_patch_preserves_stable_ids_and_unaffected_items() -> None:
    draft, ids, scope = setup()
    patch = patch_for(
        scope,
        [
            {
                "op": "update_acceptance",
                "target_id": ids["A"],
                "criterion_id": ids["A-criterion"],
                "statement": "Course published",
            }
        ],
    )
    result = apply_draft_patch(draft, patch, scope)
    assert result.candidate.deliverables[0].id == ids["A"]
    assert result.candidate.deliverables[0].acceptance_criteria[0].id == ids["A-criterion"]
    assert result.candidate.deliverables[0].acceptance_criteria[0].statement == "Course published"
    assert (
        result.candidate.deliverables[1].model_dump_json()
        == draft.deliverables[1].model_dump_json()
    )
    assert [change.target_ids for change in result.diff] == [(ids["A"],)]


def test_patch_scope_cannot_expand_beyond_verified_target() -> None:
    draft, ids, scope = setup()
    request = RequestedChangeScope(
        target_ids=(ids["T1"], ids["T2"]), operations=("add_dependency",), evidence_refs=("brief",)
    )
    with pytest.raises(ValueError, match="verified"):
        scope.restrict(request, frozenset(("brief",)))
    with pytest.raises(ValueError, match="scope"):
        apply_draft_patch(
            draft,
            patch_for(
                scope,
                [{"op": "add_dependency", "predecessor_id": ids["T1"], "successor_id": ids["T2"]}],
            ),
            scope,
        )


@pytest.mark.parametrize("field", ["assignee_id", "deadline", "parent_id"])
def test_update_cannot_write_protected_fields(field: str) -> None:
    _, ids, scope = setup()
    with pytest.raises(ValidationError):
        patch_for(scope, [{"op": "update_item", "target_id": ids["T1"], field: str(uuid4())}])


def test_removing_item_requires_dependency_cleanup() -> None:
    draft, ids, scope = setup()
    draft = draft.model_copy(
        update={
            "dependencies": (
                DraftDependency[UUID](predecessor_id=ids["T1"], successor_id=ids["T2"]),
            )
        }
    )
    with pytest.raises(ValueError, match="references"):
        apply_draft_patch(
            draft, patch_for(scope, [{"op": "remove_item", "target_id": ids["T1"]}]), scope
        )


def test_new_child_and_dependency_resolve_same_id() -> None:
    draft, ids, scope = setup()
    result = apply_draft_patch(
        draft,
        patch_for(
            scope,
            [
                {"op": "add_dependency", "predecessor_id": ids["T1"], "successor_id": "new"},
                {
                    "op": "add_child",
                    "item": {
                        "plan_item_id": "new",
                        "parent_id": str(ids["A"]),
                        "title": "New",
                        "kind": "TASK",
                        "maturity": "OUTLINED",
                    },
                },
            ],
        ),
        scope,
    )
    assert isinstance(result.provisional_refs["new"], UUID)
    assert (
        result.candidate.dependencies[0].successor_id
        == result.candidate.work_items[-1].plan_item_id
        == result.provisional_refs["new"]
    )


def test_empty_and_unchanged_patches_have_empty_diff() -> None:
    draft, ids, scope = setup()
    examples: tuple[list[dict[str, object]], ...] = (
        [],
        [{"op": "update_item", "target_id": ids["T1"], "title": "  T1  "}],
    )
    for operations in examples:
        assert not apply_draft_patch(draft, patch_for(scope, operations), scope).diff


def test_verified_title_edit_cannot_change_schedule() -> None:
    draft, ids, scope = setup()
    patch = patch_for(
        scope,
        [
            {
                "op": "update_item",
                "target_id": ids["T1"],
                "title": "Publish",
                "schedule": {"start_day": 2, "end_day": 4},
            }
        ],
    )
    with pytest.raises(ValueError, match=r"fields.*scope"):
        apply_draft_patch(draft, patch, scope)


def test_requested_schedule_edit_cannot_add_evidence_outside_its_scope() -> None:
    draft, ids, scope = setup()
    patch = patch_for(
        scope,
        [
            {
                "op": "update_item",
                "target_id": ids["T1"],
                "schedule": {"start_day": 2, "end_day": 4, "source_refs": ["other-job"]},
            }
        ],
    )
    scope = replace(scope, field_masks={ids["T1"]: frozenset({"schedule"})})
    with pytest.raises(ValueError, match=r"evidence.*scope"):
        apply_draft_patch(draft, patch, scope)


def test_mixed_scope_cannot_remove_item_bound_only_for_update() -> None:
    draft, ids, scope = setup()
    scope = replace(
        scope,
        target_ids=scope.target_ids | {ids["T2"]},
        node_grants={"remove_item": frozenset({str(ids["T2"])})},
    )
    patch = patch_for(scope, [{"op": "remove_item", "target_id": ids["T1"]}])
    with pytest.raises(ValueError, match="structural"):
        apply_draft_patch(draft, patch, scope)


def test_dependency_scope_is_directional() -> None:
    draft, ids, scope = setup()
    scope = replace(
        scope,
        target_ids=scope.target_ids | {ids["T2"]},
        edge_grants={"add_dependency": frozenset({(str(ids["T1"]), str(ids["T2"]))})},
    )
    patch = patch_for(
        scope,
        [
            {
                "op": "add_dependency",
                "predecessor_id": ids["T2"],
                "successor_id": ids["T1"],
            }
        ],
    )
    with pytest.raises(ValueError, match="pair"):
        apply_draft_patch(draft, patch, scope)


def test_refine_package_and_add_its_child_in_one_patch() -> None:
    draft, ids, scope = setup()
    scope = replace(
        scope,
        node_grants={"add_child": frozenset({str(ids["A"]), "new-package"})},
    )
    items = [
        {"plan_item_id": "new-package", "parent_id": str(ids["A"]), "kind": "WORK_PACKAGE"},
        {"plan_item_id": "new-task", "parent_id": "new-package", "kind": "TASK"},
    ]
    operations: list[dict[str, object]] = [
        {
            "op": "add_child",
            "item": {**item, "title": item["plan_item_id"], "maturity": "OUTLINED"},
        }
        for item in items
    ]
    result = apply_draft_patch(draft, patch_for(scope, operations), scope)
    assert result.candidate.work_items[-1].parent_id == result.provisional_refs["new-package"]


def test_objective_patch_requires_the_bound_draft_and_preserves_deliverables() -> None:
    draft, _, scope = setup()
    target = scope.binding.draft_id
    authorized = replace(
        scope,
        target_ids=frozenset({target}),
        operations=frozenset({"update_objective"}),
        field_masks={target: frozenset({"objective"})},
    )
    patch = patch_for(
        authorized,
        [
            {
                "op": "update_objective",
                "target_id": target,
                "objective": {
                    "value": "Launch a pilot course",
                    "status": "USER_STATED",
                    "source_refs": ["brief"],
                },
            }
        ],
    )
    result = apply_draft_patch(draft, patch, authorized)
    assert result.candidate.objective.value == "Launch a pilot course"
    assert result.candidate.deliverables == draft.deliverables
    assert result.candidate.work_items == draft.work_items
    assert [(change.collection, change.target_ids) for change in result.diff] == [
        ("objective", (target,))
    ]
    with pytest.raises(ValueError, match="scope"):
        apply_draft_patch(draft, patch, scope)
    with pytest.raises(ValueError, match="binding"):
        apply_draft_patch(
            draft,
            patch,
            replace(authorized, binding=scope.binding.model_copy(update={"draft_id": uuid4()})),
        )
