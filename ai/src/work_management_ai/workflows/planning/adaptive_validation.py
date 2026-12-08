"""Draft integrity and feasibility findings without approval or persistence."""

from collections import Counter
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from graphlib import CycleError, TopologicalSorter
from typing import Literal, cast
from uuid import UUID

from work_management_ai.runtime.specialist_retrieval import PlanningResearchEvidence
from work_management_ai.schemas.adaptive_planning import (
    DraftConstraint,
    DraftWorkItem,
    PlanningDraftV2,
)
from work_management_ai.schemas.progressive_planning import PlanningFieldStatus

type PlanningGate = Literal["SAVE", "PREPARE", "APPLY"]
_ALL_GATES: tuple[PlanningGate, ...] = ("SAVE", "PREPARE", "APPLY")
_COMMITMENT_GATES: tuple[PlanningGate, ...] = ("PREPARE", "APPLY")
_GROUNDED_STATUSES = frozenset(
    {PlanningFieldStatus.USER_STATED, PlanningFieldStatus.AUTHORIZED_SOURCE}
)


@dataclass(frozen=True, slots=True)
class PlanningValidationContext:
    """Evidence and protected hard constraints bound by the application."""

    permitted_source_refs: frozenset[str] = frozenset()
    trusted_constraints: tuple[DraftConstraint[UUID], ...] = ()
    public_research: PlanningResearchEvidence | None = None
    public_research_unavailable: bool = False


@dataclass(frozen=True, slots=True)
class PlanningFinding:
    code: str
    severity: Literal["ERROR", "WARNING"]
    blocking_gates: tuple[PlanningGate, ...]
    affected_entities: tuple[str, ...]
    evidence_refs: tuple[str, ...]
    resolution: str
    feasibility: Literal["FAIL", "INCONCLUSIVE"] | None = None


def _has_cycle(graph: Mapping[UUID, Iterable[UUID]]) -> bool:
    try:
        TopologicalSorter(graph).prepare()
    except CycleError:
        return True
    return False


def evidence_findings(
    value: object, permitted: frozenset[str], path: str = ""
) -> Iterator[PlanningFinding]:
    """Return findings for source references missing from the supplied allowlist."""
    if isinstance(value, dict):
        for name, child in cast(dict[str, object], value).items():
            field_path = f"{path}.{name}" if path else name
            if name.endswith("source_refs") and isinstance(child, list):
                refs = cast(list[str], child)
                if any(ref not in permitted for ref in refs):
                    yield PlanningFinding(
                        "SOURCE_NOT_PERMITTED",
                        "ERROR",
                        _ALL_GATES,
                        (field_path,),
                        tuple(sorted(set(refs).intersection(permitted))),
                        "Use only source references authorized for this draft.",
                    )
            else:
                yield from evidence_findings(child, permitted, field_path)
    elif isinstance(value, list):
        for index, child in enumerate(cast(list[object], value)):
            yield from evidence_findings(child, permitted, f"{path}[{index}]")


def _structural(code: str, resolution: str, *entities: UUID | str) -> PlanningFinding:
    return PlanningFinding(code, "ERROR", _ALL_GATES, tuple(map(str, entities)), (), resolution)


def _graph_findings(
    draft: PlanningDraftV2, external_predecessor_ids: frozenset[UUID]
) -> Iterable[PlanningFinding]:
    deliverables = {item.id for item in draft.deliverables}
    items = {item.plan_item_id: item for item in draft.work_items}
    refs = [
        *(item.id for item in draft.deliverables),
        *(item.plan_item_id for item in draft.work_items),
        *(item.id for item in draft.success_criteria),
        *(criterion.id for item in draft.deliverables for criterion in item.acceptance_criteria),
        *(criterion.id for item in draft.work_items for criterion in item.acceptance_criteria),
        *(item.id for item in draft.milestones),
        *(item.id for item in draft.constraints),
        *(item.id for item in draft.assumptions),
        *(item.id for item in draft.review_checkpoints),
    ]
    duplicate_ids = [ref for ref, count in Counter(refs).items() if count > 1]
    if duplicate_ids:
        yield _structural(
            "ID_DUPLICATE", "Assign a unique ID to each draft entity.", *duplicate_ids
        )

    parents: dict[UUID, tuple[UUID, ...]] = {}
    for item in draft.work_items:
        item_id, parent_id = item.plan_item_id, item.parent_id
        if parent_id in deliverables:
            continue
        parent = items.get(parent_id)
        if parent is None:
            yield _structural(
                "PARENT_REF_UNKNOWN",
                "Choose an existing deliverable or work package.",
                item_id,
                parent_id,
            )
        elif parent.kind != "WORK_PACKAGE":
            yield _structural(
                "PARENT_TYPE_INVALID",
                "Only a deliverable or work package can be a parent.",
                item_id,
                parent_id,
            )
        else:
            parents[item_id] = (parent_id,)
    if _has_cycle(parents):
        yield _structural("PARENT_CYCLE", "Break the work package parent cycle.", "work_items")

    for milestone in draft.milestones:
        if any(ref not in deliverables for ref in milestone.deliverable_ids):
            yield _structural(
                "MILESTONE_DELIVERABLE_UNKNOWN",
                "Link milestones to existing deliverables.",
                milestone.id,
            )
    for entry in (*draft.constraints, *draft.assumptions, *draft.review_checkpoints):
        if any(ref not in items for ref in entry.affected_item_ids):
            yield _structural("WORK_ITEM_REF_UNKNOWN", "Choose existing work items.", entry.id)

    task_refs = {ref for ref, item in items.items() if item.kind == "TASK"}
    graph: dict[UUID, set[UUID]] = {}
    edges: set[tuple[UUID, UUID]] = set()
    known_ids = set(refs) | external_predecessor_ids
    for dependency in draft.dependencies:
        predecessor, successor = dependency.predecessor_id, dependency.successor_id
        pair = (predecessor, successor)
        if predecessor not in known_ids or successor not in known_ids:
            yield _structural("DEPENDENCY_REF_UNKNOWN", "Choose existing tasks.", *pair)
        elif predecessor not in task_refs | external_predecessor_ids or successor not in task_refs:
            yield _structural(
                "DEPENDENCY_TYPE_INVALID", "Finish-to-start links must connect tasks.", *pair
            )
        elif predecessor == successor:
            yield _structural("DEPENDENCY_SELF_EDGE", "Remove the self-dependency.", predecessor)
        elif pair in edges:
            yield _structural("DEPENDENCY_DUPLICATE", "Remove the duplicate dependency.", *pair)
        else:
            edges.add(pair)
            graph.setdefault(successor, set()).add(predecessor)
    if _has_cycle(graph):
        yield _structural(
            "DEPENDENCY_CYCLE", "Break the finish-to-start dependency cycle.", "dependencies"
        )


def _constraint_findings(
    draft: PlanningDraftV2, context: PlanningValidationContext
) -> Iterable[PlanningFinding]:
    by_id = {constraint.id: constraint for constraint in draft.constraints}
    for trusted in context.trusted_constraints:
        if by_id.get(trusted.id) != trusted:
            yield _structural(
                "TRUSTED_CONSTRAINT_CHANGED",
                "Restore the application-bound constraint.",
                trusted.id,
            )


def _scoped_work(
    scope: tuple[UUID, ...],
    children: Mapping[UUID, list[UUID]],
    items: Mapping[UUID, DraftWorkItem[UUID]],
) -> tuple[DraftWorkItem[UUID], ...]:
    if not scope:
        return tuple(items.values())
    included: set[UUID] = set()
    pending = list(scope)
    while pending:
        ref = pending.pop()
        if ref not in included:
            included.add(ref)
            pending.extend(children.get(ref, ()))
    return tuple(item for ref, item in items.items() if ref in included)


def _bound_limit(
    constraint: DraftConstraint[UUID], trusted_ids: frozenset[UUID], unit: str
) -> int | None:
    limit = constraint.limit.value
    if (
        constraint.id in trusted_ids
        and constraint.limit.status in _GROUNDED_STATUSES
        and constraint.unit == unit
        and type(limit) is int
        and limit >= 0
    ):
        return limit
    return None


def _capacity_finding(
    constraint: DraftConstraint[UUID],
    work: tuple[DraftWorkItem[UUID], ...],
    leaves: tuple[DraftWorkItem[UUID], ...],
    trusted_ids: frozenset[UUID],
) -> PlanningFinding | None:
    capacity = _bound_limit(constraint, trusted_ids, "HOURS")
    effort = [item.estimated_effort_hours if item.kind == "TASK" else None for item in leaves]
    total = sum(hours for hours in effort if hours is not None)
    entities = (str(constraint.id), *(str(item.plan_item_id) for item in work))
    if capacity is not None and total > capacity:
        return PlanningFinding(
            "CAPACITY_EXCEEDED",
            "ERROR",
            _COMMITMENT_GATES,
            entities,
            constraint.limit.source_refs,
            f"Known estimates total {total} hours against {capacity} available. "
            "Adjust the work or confirm more capacity.",
            "FAIL",
        )
    if capacity is None or not effort or any(hours is None for hours in effort):
        return PlanningFinding(
            "CAPACITY_INCONCLUSIVE",
            "WARNING",
            _COMMITMENT_GATES,
            entities,
            constraint.limit.source_refs if capacity is not None else (),
            "Confirm the available capacity and the necessary effort estimates.",
            "INCONCLUSIVE",
        )
    return None


def _deadline_finding(
    constraint: DraftConstraint[UUID],
    work: tuple[DraftWorkItem[UUID], ...],
    leaves: tuple[DraftWorkItem[UUID], ...],
    trusted_ids: frozenset[UUID],
) -> PlanningFinding | None:
    deadline = _bound_limit(constraint, trusted_ids, "CALENDAR_DAYS")
    if deadline is not None:
        late = tuple(
            str(item.plan_item_id)
            for item in work
            if item.schedule is not None and item.schedule.end_day > deadline
        )
        if late:
            return PlanningFinding(
                "DEADLINE_SCHEDULE_CONFLICT",
                "ERROR",
                _COMMITMENT_GATES,
                (str(constraint.id), *late),
                constraint.limit.source_refs,
                "Move the affected work within the confirmed deadline or revise the scope.",
                "FAIL",
            )
    if deadline is None or not leaves or any(item.schedule is None for item in leaves):
        return PlanningFinding(
            "DEADLINE_INCONCLUSIVE",
            "WARNING",
            _COMMITMENT_GATES,
            (str(constraint.id), *(str(item.plan_item_id) for item in work)),
            constraint.limit.source_refs if deadline is not None else (),
            "Confirm the deadline on the plan calendar and schedule the work in scope.",
            "INCONCLUSIVE",
        )
    return None


def _feasibility_findings(
    draft: PlanningDraftV2,
    context: PlanningValidationContext,
    items: Mapping[UUID, DraftWorkItem[UUID]],
    commitment_item_ids: frozenset[UUID] | None,
) -> Iterable[PlanningFinding]:
    children: dict[UUID, list[UUID]] = {}
    for item in items.values():
        children.setdefault(item.parent_id, []).append(item.plan_item_id)
    trusted_ids = frozenset(constraint.id for constraint in context.trusted_constraints)
    for constraint in draft.constraints:
        if constraint.hardness != "HARD":
            continue
        work = _scoped_work(constraint.affected_item_ids, children, items)
        if commitment_item_ids is not None:
            work = tuple(item for item in work if item.plan_item_id in commitment_item_ids)
            if not work:
                continue
        if constraint.kind not in {"DEADLINE", "CAPACITY"}:
            if commitment_item_ids is not None:
                yield PlanningFinding(
                    "HARD_CONSTRAINT_INCONCLUSIVE",
                    "WARNING",
                    _COMMITMENT_GATES,
                    (str(constraint.id), *(str(item.plan_item_id) for item in work)),
                    (),
                    "Verify the hard constraint before committing this work.",
                    "INCONCLUSIVE",
                )
            continue
        leaves = tuple(item for item in work if item.plan_item_id not in children)
        check = _deadline_finding if constraint.kind == "DEADLINE" else _capacity_finding
        if (finding := check(constraint, work, leaves, trusted_ids)) is not None:
            yield finding


def _schedule_findings(
    draft: PlanningDraftV2,
    items: Mapping[UUID, DraftWorkItem[UUID]],
    commitment_item_ids: frozenset[UUID] | None,
) -> Iterable[PlanningFinding]:
    for item in items.values():
        if commitment_item_ids is not None and item.plan_item_id not in commitment_item_ids:
            continue
        schedule = item.schedule
        if (
            schedule is not None
            and item.duration_days is not None
            and item.duration_days > schedule.end_day - schedule.start_day
        ):
            yield PlanningFinding(
                "DURATION_EXCEEDS_SCHEDULE",
                "ERROR",
                _COMMITMENT_GATES,
                (str(item.plan_item_id),),
                tuple(sorted(set(schedule.source_refs + item.estimate_source_refs))),
                "Allow enough calendar days for the estimated duration.",
                "FAIL",
            )
    for dependency in draft.dependencies:
        predecessor = items.get(dependency.predecessor_id)
        successor = items[dependency.successor_id]
        if predecessor is None or (
            commitment_item_ids is not None
            and not {predecessor.plan_item_id, successor.plan_item_id} <= commitment_item_ids
        ):
            continue
        if (
            predecessor.schedule is not None
            and successor.schedule is not None
            and predecessor.schedule.end_day > successor.schedule.start_day
        ):
            yield PlanningFinding(
                "DEPENDENCY_SCHEDULE_CONFLICT",
                "ERROR",
                _COMMITMENT_GATES,
                (str(predecessor.plan_item_id), str(successor.plan_item_id)),
                tuple(
                    sorted(set(predecessor.schedule.source_refs + successor.schedule.source_refs))
                ),
                "Schedule the successor after its predecessor ends.",
                "FAIL",
            )


def validate_draft_integrity(
    draft: PlanningDraftV2,
    context: PlanningValidationContext,
    *,
    commitment_item_ids: frozenset[UUID] | None = None,
    external_predecessor_ids: frozenset[UUID] = frozenset(),
) -> tuple[PlanningFinding, ...]:
    """Validate a stored-shape draft using trusted evidence rather than model authority."""

    findings = [
        *evidence_findings(draft.model_dump(mode="json"), context.permitted_source_refs),
        *_graph_findings(draft, external_predecessor_ids),
        *_constraint_findings(draft, context),
    ]
    objective = draft.objective
    if (
        not isinstance(objective.value, str)
        or not objective.value.strip()
        or objective.status not in _GROUNDED_STATUSES
    ):
        findings.append(
            _structural("GOAL_REQUIRED", "Provide a concrete, sourced goal.", "objective")
        )
    if findings:
        return tuple(findings)

    items = {item.plan_item_id: item for item in draft.work_items}
    findings.extend(_schedule_findings(draft, items, commitment_item_ids))
    findings.extend(_feasibility_findings(draft, context, items, commitment_item_ids))
    return tuple(findings)
