"""Typed draft changes, with IDs and the write set derived by trusted code."""

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field, replace
from typing import Annotated, Literal, cast
from uuid import UUID, uuid4

from pydantic import Field

from work_management_ai.schemas.adaptive_planning import (
    DraftSchedule,
    DraftWorkItem,
    NonBlank,
    PlanningDraftCandidate,
    PlanningDraftV2,
    PlanningMaturity,
    PositiveInt,
    TemporaryRef,
)
from work_management_ai.schemas.progressive_planning import (
    DraftBinding,
    PlanningField,
    StrictPlanningModel,
)
from work_management_ai.workflows.planning.adaptive_validation import evidence_findings

type DraftOperation = Literal[
    "update_objective",
    "update_item",
    "update_acceptance",
    "add_child",
    "add_dependency",
    "remove_dependency",
    "remove_item",
]
type DraftRef = UUID | TemporaryRef
type Record = dict[str, object]
type ChangeCollection = Literal["objective", "deliverables", "work_items", "dependencies"]
type NodeOperation = Literal["add_child", "remove_item"]
type EdgeOperation = Literal["add_dependency", "remove_dependency"]
type NodeGrants = dict[NodeOperation, frozenset[TemporaryRef]]
type EdgeGrants = dict[EdgeOperation, frozenset[tuple[str, str]]]


class DraftScopeSelection(StrictPlanningModel):
    target_ids: tuple[UUID, ...]
    operations: tuple[DraftOperation, ...]
    field_masks: dict[UUID, frozenset[str]] = Field(default_factory=dict[UUID, frozenset[str]])
    node_grants: NodeGrants = Field(default_factory=dict[NodeOperation, frozenset[str]])
    edge_grants: EdgeGrants = Field(default_factory=dict[EdgeOperation, frozenset[tuple[str, str]]])

    def canonical_selection(self) -> dict[str, object]:
        return {
            "target_ids": sorted(set(map(str, self.target_ids))),
            "operations": sorted(set(self.operations)),
            "field_masks": {str(item): sorted(fields) for item, fields in self.field_masks.items()},
            "node_grants": {op: sorted(refs) for op, refs in self.node_grants.items()},
            "edge_grants": {op: sorted(pairs) for op, pairs in self.edge_grants.items()},
        }


class RequestedChangeScope(DraftScopeSelection):
    evidence_refs: Annotated[tuple[NonBlank, ...], Field(min_length=1)]


@dataclass(frozen=True, slots=True)
class ValidatedDraftScope:
    """Trusted target and intent binding, supplied by the calling application."""

    binding: DraftBinding
    target_ids: frozenset[UUID]
    operations: frozenset[DraftOperation]
    source_refs: frozenset[str]
    field_masks: Mapping[UUID, frozenset[str]] = field(default_factory=dict[UUID, frozenset[str]])
    node_grants: NodeGrants = field(default_factory=dict[NodeOperation, frozenset[str]])
    edge_grants: EdgeGrants = field(default_factory=dict[EdgeOperation, frozenset[tuple[str, str]]])

    def restrict(
        self, requested: RequestedChangeScope, permitted_sources: frozenset[str]
    ) -> "ValidatedDraftScope":
        targets = frozenset(requested.target_ids)
        target_refs = frozenset(map(str, targets))
        operations = frozenset(requested.operations)
        evidence = frozenset(requested.evidence_refs)
        if not (
            targets <= self.target_ids
            and operations <= self.operations
            and evidence <= self.source_refs & permitted_sources
            and all(
                target in targets and fields <= self.field_masks.get(target, frozenset())
                for target, fields in requested.field_masks.items()
            )
            and all(
                op in operations
                and refs <= self.node_grants.get(op, frozenset())
                and all(
                    ref in target_refs or (op == "add_child" and _parse_uuid(ref) is None)
                    for ref in refs
                )
                for op, refs in requested.node_grants.items()
            )
            and all(
                op in operations and pairs <= self.edge_grants.get(op, frozenset())
                for op, pairs in requested.edge_grants.items()
            )
        ):
            raise ValueError("requested scope exceeds the verified targets, operations or evidence")
        return replace(
            self,
            target_ids=targets,
            operations=operations,
            source_refs=evidence,
            field_masks=requested.field_masks,
            node_grants=requested.node_grants,
            edge_grants=requested.edge_grants,
        )


class UpdateObjective(StrictPlanningModel):
    op: Literal["update_objective"]
    target_id: UUID
    objective: PlanningField


class UpdateItem(StrictPlanningModel):
    op: Literal["update_item"]
    target_id: UUID
    title: NonBlank | None = None
    description: NonBlank | None = None
    expected_outcome: PlanningField | None = None
    maturity: PlanningMaturity | None = None
    priority: Literal["LOW", "MEDIUM", "HIGH"] | None = None
    schedule: DraftSchedule | None = None
    duration_days: PositiveInt | None = None
    estimated_effort_hours: PositiveInt | None = None
    estimate_source_refs: tuple[str, ...] = ()


class UpdateAcceptance(StrictPlanningModel):
    op: Literal["update_acceptance"]
    target_id: UUID
    criterion_id: UUID
    statement: NonBlank | None = None
    verification: NonBlank | None = None
    source_refs: tuple[str, ...] = ()


class AddChild(StrictPlanningModel):
    op: Literal["add_child"]
    item: DraftWorkItem[TemporaryRef]


class AddDependency(StrictPlanningModel):
    op: Literal["add_dependency"]
    predecessor_id: DraftRef
    successor_id: DraftRef


class RemoveDependency(StrictPlanningModel):
    op: Literal["remove_dependency"]
    predecessor_id: UUID
    successor_id: UUID


class RemoveItem(StrictPlanningModel):
    op: Literal["remove_item"]
    target_id: UUID


type PatchOperation = Annotated[
    UpdateObjective
    | UpdateItem
    | UpdateAcceptance
    | AddChild
    | AddDependency
    | RemoveDependency
    | RemoveItem,
    Field(discriminator="op"),
]


class DraftPatch(StrictPlanningModel):
    binding: DraftBinding
    operations: tuple[PatchOperation, ...]


class DraftChange(StrictPlanningModel):
    collection: ChangeCollection
    target_ids: tuple[UUID, ...]
    before: Record | None
    after: Record | None


@dataclass(frozen=True, slots=True)
class DraftPatchResult:
    candidate: PlanningDraftV2
    diff: tuple[DraftChange, ...]
    provisional_refs: dict[str, UUID]


_ID_KEYS = frozenset({"id", "plan_item_id"})
_REF_KEYS = _ID_KEYS | {"parent_id", "predecessor_id", "successor_id"}
_REF_LIST_KEYS = frozenset({"deliverable_ids", "affected_item_ids"})


class DraftReferenceError(ValueError):
    def __init__(self, message: str, location: str) -> None:
        super().__init__(message)
        self.location = location


def _declared_refs(value: object, path: str) -> Iterator[tuple[str, str]]:
    if isinstance(value, dict):
        for key, child in cast(Record, value).items():
            location = f"{path}.{key}"
            if key in _ID_KEYS:
                yield cast(str, child), location
            else:
                yield from _declared_refs(child, location)
    elif isinstance(value, list):
        for index, child in enumerate(cast(list[object], value)):
            yield from _declared_refs(child, f"{path}[{index}]")


def _parse_uuid(ref: str) -> UUID | None:
    try:
        return UUID(ref)
    except ValueError:
        return None


def validate_chat_edit_scope(
    draft: PlanningDraftV2, binding: DraftBinding, scope: DraftScopeSelection
) -> None:
    """Validate proposed edit grants against the server-bound draft version."""
    targets, operations = set(scope.target_ids), set(scope.operations)
    items = {item.plan_item_id: item for item in draft.work_items}
    deliverables = {item.id for item in draft.deliverables}
    criteria = {
        criterion.id
        for item in (*draft.deliverables, *draft.work_items)
        for criterion in item.acceptance_criteria
    }
    if not operations or not targets <= {binding.draft_id, *items, *deliverables, *criteria}:
        raise ValueError("PLANNING_EDIT_SCOPE_INVALID")

    masks: dict[UUID, set[str]] = {}
    if "update_objective" in operations:
        masks[binding.draft_id] = {"objective"}
    if "update_item" in operations:
        fields = set(UpdateItem.model_fields) - {"op", "target_id"}
        masks.update((item, fields) for item in items)
    if "update_acceptance" in operations:
        fields = set(UpdateAcceptance.model_fields) - {"op", "target_id", "criterion_id"}
        masks.update((item, fields) for item in criteria)
    if not all(
        item in targets and bool(fields) and fields <= masks.get(item, set())
        for item, fields in scope.field_masks.items()
    ):
        raise ValueError("PLANNING_EDIT_SCOPE_INVALID")

    def eligible(ref: str, ids: set[UUID], *, allow_new: bool) -> bool:
        ref_id = _parse_uuid(ref)
        return (
            (allow_new and "add_child" in operations) if ref_id is None else ref_id in ids & targets
        )

    parents = deliverables | {
        item_id for item_id, item in items.items() if item.kind == "WORK_PACKAGE"
    }
    tasks = {item_id for item_id, item in items.items() if item.kind == "TASK"}
    for op, refs in scope.node_grants.items():
        if op not in operations or not all(
            eligible(ref, parents if op == "add_child" else set(items), allow_new=op == "add_child")
            for ref in refs
        ):
            raise ValueError("PLANNING_EDIT_SCOPE_INVALID")
    for edge_op, pairs in scope.edge_grants.items():
        if edge_op not in operations or not all(
            before != after
            and eligible(before, tasks, allow_new=edge_op == "add_dependency")
            and eligible(after, tasks, allow_new=edge_op == "add_dependency")
            for before, after in pairs
        ):
            raise ValueError("PLANNING_EDIT_SCOPE_INVALID")
    if not (
        any(scope.field_masks.values())
        or any(scope.node_grants.values())
        or any(scope.edge_grants.values())
    ):
        raise ValueError("PLANNING_EDIT_SCOPE_INVALID")


def _allocate(value: object, ids: dict[str, UUID], path: str) -> None:
    for ref, location in _declared_refs(value, path):
        if ref in ids:
            raise DraftReferenceError("duplicate temporary draft reference", location)
        if _parse_uuid(ref) is not None:
            raise DraftReferenceError(
                "temporary draft references must differ from stable IDs", location
            )
        ids[ref] = uuid4()


def _resolve(ref: DraftRef, ids: Mapping[str, UUID], location: str, *, allow_stable: bool) -> UUID:
    if isinstance(ref, str) and ref in ids:
        return ids[ref]
    stable = (ref if isinstance(ref, UUID) else _parse_uuid(ref)) if allow_stable else None
    if stable is None:
        raise DraftReferenceError("draft contains an unresolved reference", location)
    return stable


def _resolve_record(
    record: Record, ids: Mapping[str, UUID], path: str, *, allow_stable: bool
) -> None:
    for key, value in record.items():
        location = f"{path}.{key}"
        if key in _REF_KEYS:
            record[key] = str(_resolve(cast(str, value), ids, location, allow_stable=allow_stable))
        elif key in _REF_LIST_KEYS:
            record[key] = [
                str(_resolve(ref, ids, f"{location}[{index}]", allow_stable=allow_stable))
                for index, ref in enumerate(cast(list[str], value))
            ]
        elif isinstance(value, list):
            for index, child in enumerate(cast(list[object], value)):
                if isinstance(child, dict):
                    _resolve_record(
                        cast(Record, child), ids, f"{location}[{index}]", allow_stable=allow_stable
                    )


def allocate_candidate_ids(
    candidate: PlanningDraftCandidate,
) -> tuple[PlanningDraftV2, dict[str, UUID]]:
    raw = candidate.model_dump(mode="json")
    ids: dict[str, UUID] = {}
    _allocate(raw, ids, "draft")
    _resolve_record(raw, ids, "draft", allow_stable=False)
    raw["schema_version"] = "planning-draft.v2"
    return PlanningDraftV2.model_validate(raw), ids


def _records(raw: Record, collection: str) -> list[Record]:
    return cast(list[Record], raw[collection])


def _index(rows: list[Record], *keys: str) -> dict[tuple[UUID, ...], Record]:
    return {tuple(UUID(cast(str, row[key])) for key in keys): row for row in rows}


def _canonical_diff(base: Record, revised: Record, draft_id: UUID) -> tuple[DraftChange, ...]:
    changes: list[DraftChange] = []
    if base["objective"] != revised["objective"]:
        changes.append(
            DraftChange(
                collection="objective",
                target_ids=(draft_id,),
                before=cast(Record, base["objective"]),
                after=cast(Record, revised["objective"]),
            )
        )
    collections: tuple[tuple[ChangeCollection, tuple[str, ...]], ...] = (
        ("deliverables", ("id",)),
        ("work_items", ("plan_item_id",)),
        ("dependencies", ("predecessor_id", "successor_id")),
    )
    for collection, keys in collections:
        old = _index(_records(base, collection), *keys)
        new = _index(_records(revised, collection), *keys)
        for ids in sorted(old.keys() | new.keys()):
            if old.get(ids) != new.get(ids):
                changes.append(
                    DraftChange(
                        collection=collection,
                        target_ids=ids,
                        before=old.get(ids),
                        after=new.get(ids),
                    )
                )
    return tuple(changes)


def apply_draft_patch(
    base: PlanningDraftV2, patch: DraftPatch, scope: ValidatedDraftScope
) -> DraftPatchResult:
    if patch.binding != scope.binding:
        raise ValueError("patch does not match the verified draft binding")

    raw = base.model_dump(mode="json")
    deliverables = _index(_records(raw, "deliverables"), "id")
    items = _index(_records(raw, "work_items"), "plan_item_id")
    edges = _index(_records(raw, "dependencies"), "predecessor_id", "successor_id")
    ids: dict[str, UUID] = {}
    for index, operation in enumerate(patch.operations):
        if next(evidence_findings(operation.model_dump(mode="json"), scope.source_refs), None):
            raise ValueError("patch evidence is outside the verified draft scope")
        if isinstance(operation, (UpdateObjective, UpdateItem, UpdateAcceptance)):
            fields = operation.model_fields_set - {"op", "target_id", "criterion_id"}
            field_target = (
                operation.criterion_id
                if isinstance(operation, UpdateAcceptance)
                else operation.target_id
            )
            if not fields <= scope.field_masks.get(field_target, frozenset()):
                raise ValueError("patch fields are outside the verified draft scope")
        if operation.op not in scope.operations:
            raise ValueError("operation is outside the verified draft scope")
        if isinstance(operation, AddChild):
            _allocate(
                operation.item.model_dump(mode="json"), ids, f"patch.operations[{index}].item"
            )
    permitted = scope.target_ids | frozenset(ids.values())
    touched: set[tuple[UUID, ...]] = set()
    edited: set[UUID] = set()
    removed: set[UUID] = set()

    def mark(key: tuple[UUID, ...], targets: tuple[UUID, ...]) -> None:
        if not set(targets) <= permitted:
            raise ValueError("target is outside the verified draft scope")
        if key in touched:
            raise ValueError("duplicate or conflicting draft operation")
        touched.add(key)

    for index, operation in enumerate(patch.operations):
        path = f"patch.operations[{index}]"
        if isinstance(operation, UpdateObjective):
            if operation.target_id != patch.binding.draft_id:
                raise ValueError("objective target must match the verified draft binding")
            mark((operation.target_id,), (operation.target_id,))
            raw["objective"] = operation.objective.model_dump(mode="json")
        elif isinstance(operation, AddChild):
            record = operation.item.model_dump(mode="json")
            _resolve_record(record, ids, f"{path}.item", allow_stable=True)
            item_id = ids[operation.item.plan_item_id]
            parent = UUID(cast(str, record["parent_id"]))
            mark((item_id,), (parent,))
            parent_ref = operation.item.parent_id
            if (parent_ref if parent_ref in ids else str(parent)) not in scope.node_grants.get(
                "add_child", frozenset()
            ):
                raise ValueError("parent is outside the verified structural scope")
            items[item_id,] = record
        elif isinstance(operation, (AddDependency, RemoveDependency)):
            pair = (
                _resolve(
                    operation.predecessor_id, ids, f"{path}.predecessor_id", allow_stable=True
                ),
                _resolve(operation.successor_id, ids, f"{path}.successor_id", allow_stable=True),
            )
            mark(pair, pair)
            pair_refs = (
                str(operation.predecessor_id) if operation.predecessor_id in ids else str(pair[0]),
                str(operation.successor_id) if operation.successor_id in ids else str(pair[1]),
            )
            if pair_refs not in scope.edge_grants.get(operation.op, frozenset()):
                raise ValueError("dependency pair is outside the verified draft scope")
            if isinstance(operation, AddDependency) and pair not in edges:
                edges[pair] = {
                    "predecessor_id": str(pair[0]),
                    "successor_id": str(pair[1]),
                    "kind": "FINISH_TO_START",
                }
            elif isinstance(operation, RemoveDependency) and pair in edges:
                del edges[pair]
            else:
                raise ValueError("dependency operation contradicts the current draft")
        else:
            target = operation.target_id
            item = items.get((target,))
            if isinstance(operation, UpdateAcceptance):
                mark((target, operation.criterion_id), (target, operation.criterion_id))
                owner = item if item is not None else deliverables.get((target,))
                criteria = _index(_records(owner, "acceptance_criteria"), "id") if owner else {}
                criterion = criteria.get((operation.criterion_id,))
                if criterion is None:
                    raise ValueError("unknown acceptance criterion for target")
                criterion.update(
                    operation.model_dump(
                        mode="json",
                        exclude_unset=True,
                        exclude={"op", "target_id", "criterion_id"},
                    )
                )
                edited.add(target)
            else:
                mark((target,), (target,))
                if item is None:
                    raise ValueError("unknown work item")
                if isinstance(operation, RemoveItem):
                    if str(target) not in scope.node_grants.get("remove_item", frozenset()):
                        raise ValueError("item is outside the verified structural scope")
                    del items[target,]
                    removed.add(target)
                else:
                    item.update(
                        operation.model_dump(
                            mode="json",
                            exclude_unset=True,
                            exclude={"op", "target_id"},
                        )
                    )
                    edited.add(target)

    if removed & edited:
        raise ValueError("cannot edit and remove the same work item")
    if base.work_items and not items:
        raise ValueError("cannot remove the entire draft work scope")
    referenced = {
        *(UUID(cast(str, item["parent_id"])) for item in items.values()),
        *(target for edge in edges for target in edge),
        *(
            target
            for entry in (*base.constraints, *base.assumptions, *base.review_checkpoints)
            for target in entry.affected_item_ids
        ),
    }
    if removed & referenced:
        raise ValueError("remove or resolve all references to deleted work items")

    raw["work_items"] = list(items.values())
    raw["dependencies"] = list(edges.values())
    candidate = PlanningDraftV2.model_validate(raw)
    diff = _canonical_diff(
        base.model_dump(mode="json"), candidate.model_dump(mode="json"), patch.binding.draft_id
    )
    return DraftPatchResult(candidate, diff, ids)
