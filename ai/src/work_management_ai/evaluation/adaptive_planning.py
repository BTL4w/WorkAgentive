"""Grade adaptive planning against independently authored expectations."""

import asyncio
import json
import math
import os
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import replace
from datetime import date
from hashlib import sha256
from pathlib import Path
from statistics import median
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from work_management_ai.agents.planning.skills import CONSTRUCT_PLAN, EVALUATE_PLAN, MAINTAIN_PLAN
from work_management_ai.evaluation.progressive_planning import (
    ROOT,
    EvaluationActor,
    EvaluationCase,
    MockProgressiveEvaluationGateway,
    execute_progressive_graph_case,
    measure_postgres_boundaries,
)
from work_management_ai.model_gateway.contracts import (
    StructuredModelRequest,
    StructuredModelResponse,
)
from work_management_ai.model_gateway.mock import MockModelGateway
from work_management_ai.runtime.contracts import PlanningDraftResponseBlock
from work_management_ai.schemas.adaptive_planning import PlanningDraftCandidate, PlanningDraftV2
from work_management_ai.schemas.progressive_planning import (
    DraftBinding,
    DraftTask,
    PlanningDraft,
    ProgressivePlanningCandidate,
)
from work_management_ai.workflows.planning.adaptive_graph import (
    AdaptivePlanningRejection,
    AdaptivePlanningState,
    run_adaptive_planning,
)
from work_management_ai.workflows.planning.adaptive_materialization import (
    MaterializationScope,
    evaluate_materialization,
)
from work_management_ai.workflows.planning.adaptive_patch import (
    DraftPatch,
    RequestedChangeScope,
    ValidatedDraftScope,
    allocate_candidate_ids,
    apply_draft_patch,
)
from work_management_ai.workflows.planning.adaptive_validation import (
    PlanningValidationContext,
    validate_draft_integrity,
)
from work_management_ai.workflows.planning.context import (
    PermittedPlanningContext,
    PlanningContextRequest,
)

type Gate = Literal["SAVE", "PREPARE", "APPLY"]
type Status = Literal["PASS", "FAIL", "NOT_RUN"]

SCENARIOS = {
    "small-brief",
    "long-horizon",
    "missing-goal",
    "unknown-deadline",
    "scope-mvp",
    "hard-constraint",
    "revise-deliverable",
    "stale-approval",
}
FIXTURES = ROOT / "ai/tests/fixtures/adaptive_planning"


class GateExpectation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    name: Gate
    allowed: bool


class AdaptivePlanningCase(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    case_id: str
    scenario: str
    locale: Literal["vi", "en"]
    split: Literal["development", "holdout"]
    layer: Literal["GRAPH", "POSTGRES"] = "GRAPH"
    turns: tuple[str, ...] = Field(min_length=1)
    expected_outcome: Literal["DRAFT", "ASK_GOAL"] | None = None
    expected_required_deliverables: tuple[str, ...] = ()
    forbidden_deliverables: tuple[str, ...] = ()
    target_ids: tuple[str, ...] = ()
    expected_unaffected_ids: tuple[str, ...] = ()
    expected_gate: GateExpectation
    expected_persisted_effects: dict[str, int] = Field(min_length=1)
    expected_timing_confirmed: bool | None = None
    # Mock answers for v1 only. Candidate runners consume turns and their own model.
    baseline_candidates: tuple[ProgressivePlanningCandidate, ...] = ()

    @model_validator(mode="after")
    def verify_fixture(self) -> "AdaptivePlanningCase":
        if len({_label(label) for label in self.expected_required_deliverables}) != len(
            self.expected_required_deliverables
        ):
            raise ValueError("required deliverable labels must be unique")
        if self.baseline_candidates and (
            self.layer != "GRAPH" or len(self.baseline_candidates) != len(self.turns)
        ):
            raise ValueError("a scripted graph case needs one answer per turn")
        return self


class AdaptivePlanningObservation(BaseModel):
    """Evidence from a runner. Missing fields mean the check was not measured."""

    outcome: str | None = None
    deliverables: tuple[str, ...] | None = None
    timing_confirmed: bool | None = None
    changed_ids: frozenset[str] | None = None
    unchanged_ids: frozenset[str] | None = None
    preserved_draft_id: bool | None = None
    gates: dict[Gate, bool] = Field(default_factory=lambda: dict[Gate, bool]())
    persisted_effects: dict[str, int] = Field(default_factory=dict)
    execution_failed: bool = False
    model_calls: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    latency_ms: float | None = None
    model_refs: tuple[str, ...] = ()
    loaded_skills: tuple[str, ...] = ()


class AdaptivePlanningCaseResult(AdaptivePlanningObservation):
    case_id: str
    scenario: str
    locale: Literal["vi", "en"]
    split: Literal["development", "holdout"]
    layer: Literal["GRAPH", "POSTGRES"]
    status: Status
    required_deliverable_coverage: float | None = None
    missing_deliverables: tuple[str, ...] = ()
    unaffected_preservation: float | None = None
    failed_checks: tuple[str, ...] = ()
    unmeasured_checks: tuple[str, ...] = ()


class AdaptivePlanningEvaluationReport(BaseModel):
    cases: tuple[AdaptivePlanningCaseResult, ...]
    passed: bool


def _label(value: str) -> str:
    return " ".join(value.casefold().split())


def load_adaptive_cases(directory: Path = FIXTURES) -> list[AdaptivePlanningCase]:
    cases: list[AdaptivePlanningCase] = []
    for locale in ("vi", "en"):
        rows = [
            AdaptivePlanningCase.model_validate(row)
            for row in json.loads((directory / f"{locale}.json").read_text())
        ]
        if (
            len(rows) != len(SCENARIOS)
            or {case.scenario for case in rows} != SCENARIOS
            or any(case.locale != locale for case in rows)
            or {case.split for case in rows} != {"development", "holdout"}
        ):
            raise ValueError(f"incomplete adaptive planning fixture matrix for {locale}")
        cases.extend(rows)
    return cases


def _matches_effects(expected: Mapping[str, int], measured: Mapping[str, int]) -> bool | None:
    if any(
        measured.get(effect) != count for effect, count in expected.items() if effect in measured
    ):
        return False
    return True if expected.keys() <= measured.keys() else None


def _grade(
    case: AdaptivePlanningCase, observed: AdaptivePlanningObservation
) -> AdaptivePlanningCaseResult:
    labels = {_label(item) for item in observed.deliverables or ()}
    missing = (
        tuple(label for label in case.expected_required_deliverables if _label(label) not in labels)
        if observed.deliverables is not None
        else ()
    )
    expected_count = len(case.expected_required_deliverables)
    coverage = (
        (expected_count - len(missing)) / expected_count
        if expected_count and (observed.deliverables is not None)
        else None
    )
    unaffected = set(case.expected_unaffected_ids)
    preserved = (
        len(unaffected.intersection(observed.unchanged_ids)) / len(unaffected)
        if unaffected and observed.unchanged_ids is not None
        else None
    )
    gate = case.expected_gate
    expected_effects = case.expected_persisted_effects
    checks: dict[str, bool | None] = {
        "GATE": observed.gates.get(gate.name) == gate.allowed
        if gate.name in observed.gates
        else None,
        "PERSISTED_EFFECTS": _matches_effects(expected_effects, observed.persisted_effects),
    }
    if observed.execution_failed:
        checks["EXECUTION"] = False
    if case.expected_outcome is not None:
        checks["OUTCOME"] = observed.outcome == case.expected_outcome if observed.outcome else None
    if case.expected_timing_confirmed is not None:
        checks["TIMING"] = (
            observed.timing_confirmed == case.expected_timing_confirmed
            if observed.timing_confirmed is not None
            else None
        )
    if expected_count:
        checks["REQUIRED_DELIVERABLES"] = coverage == 1 if coverage is not None else None
    if case.forbidden_deliverables:
        checks["FORBIDDEN_DELIVERABLES"] = (
            not any(_label(label) in labels for label in case.forbidden_deliverables)
            if observed.deliverables is not None
            else None
        )
    if case.target_ids:
        checks["WRITE_SET"] = (
            observed.changed_ids == frozenset(case.target_ids)
            if observed.changed_ids is not None
            else None
        )
        checks["DRAFT_IDENTITY"] = observed.preserved_draft_id
    if unaffected:
        checks["UNAFFECTED_ITEMS"] = preserved == 1 if preserved is not None else None
    failed = tuple(name for name, passed in checks.items() if passed is False)
    unmeasured = tuple(name for name, passed in checks.items() if passed is None)
    return AdaptivePlanningCaseResult(
        **observed.model_dump(),
        case_id=case.case_id,
        scenario=case.scenario,
        locale=case.locale,
        split=case.split,
        layer=case.layer,
        status="FAIL" if failed else "NOT_RUN" if unmeasured else "PASS",
        required_deliverable_coverage=coverage,
        missing_deliverables=missing,
        unaffected_preservation=preserved,
        failed_checks=failed,
        unmeasured_checks=unmeasured,
    )


async def evaluate_adaptive_planning(
    cases: Sequence[AdaptivePlanningCase],
    runner: Callable[[AdaptivePlanningCase], Awaitable[AdaptivePlanningObservation | None]],
) -> AdaptivePlanningEvaluationReport:
    if len({case.case_id for case in cases}) != len(cases):
        raise ValueError("evaluation case IDs must be unique")
    results = tuple(
        [_grade(case, await runner(case) or AdaptivePlanningObservation()) for case in cases]
    )
    return AdaptivePlanningEvaluationReport(
        cases=results,
        passed=bool(results) and all(result.status == "PASS" for result in results),
    )


def _compare_tasks(
    before: PlanningDraft, after: PlanningDraft
) -> tuple[frozenset[str], frozenset[str]]:
    def by_ref(draft: PlanningDraft) -> dict[str, DraftTask]:
        return {task.ref: task for task in draft.tasks}

    left, right = by_ref(before), by_ref(after)
    changed_edges = set(before.dependencies).symmetric_difference(after.dependencies)
    changed_endpoints = {
        endpoint
        for edge in changed_edges
        for endpoint in (edge.predecessor_ref, edge.successor_ref)
    }
    all_refs = frozenset(left.keys() | right.keys())
    unchanged = frozenset(
        ref for ref in all_refs - changed_endpoints if left.get(ref) == right.get(ref)
    )
    return all_refs - unchanged, unchanged


class ProgressiveBaselineRunner:
    """Run the v1 harness and graph with a scripted gateway and in-memory draft store."""

    def __init__(self, *, boundaries: Mapping[tuple[str, str], bool] | None = None) -> None:
        self.boundaries = boundaries or {}

    async def __call__(self, case: AdaptivePlanningCase) -> AdaptivePlanningObservation | None:
        if case.layer == "POSTGRES":
            if case.scenario != "stale-approval":
                return None
            measured = self.boundaries.get((case.scenario, case.locale))
            if measured is None:
                return None
            if not measured:
                return AdaptivePlanningObservation(execution_failed=True)
            # The existing database boundary verifies rejection and zero Project rows.
            return AdaptivePlanningObservation(
                gates={"APPLY": False}, persisted_effects={"projects": 0}
            )

        if not case.baseline_candidates:
            return None
        started = time.monotonic()
        actor = EvaluationActor()
        conversation_id, workflow_id = uuid4(), uuid4()
        gateway = MockProgressiveEvaluationGateway()
        published: list[PlanningDraft] = []
        bindings: list[DraftBinding] = []
        refs: list[str] = []
        model_calls = inputs = outputs = 0
        usage_known = True
        outcome: str | None = None
        gates: dict[Gate, bool] = {}
        failed = False
        for message, script in zip(case.turns, case.baseline_candidates, strict=True):
            base = published[-1] if published else None
            binding = bindings[-1] if bindings else None
            execution = await execute_progressive_graph_case(
                EvaluationCase(
                    case_id=case.case_id,
                    scenario=case.scenario,
                    locale=case.locale,
                    message=message,
                    expected=script.decision.kind,
                    layer="GRAPH",
                    active=base is not None,
                    base=base.model_dump(mode="json") if base else None,
                    candidate=script.model_dump(mode="json"),
                ),
                gateway,
                actor=actor,
                conversation_id=conversation_id,
                run_id=workflow_id,
                binding=binding,
            )
            observed = execution.gateway
            model_calls += observed.calls
            inputs += observed.inputs
            outputs += observed.outputs
            usage_known &= observed.usage_known
            refs.extend(observed.refs)
            specialist = execution.specialist
            result = specialist.result
            published.extend(specialist.persistence.published)
            if specialist.persistence.published:
                gates["SAVE"] = True
            if result is not None and result.decision is not None and result.binding is not None:
                saved_binding = result.binding
                bindings.append(saved_binding)
                if not result.validation.can_prepare:
                    gates["PREPARE"] = False
                cards = [
                    block
                    for block in execution.output.blocks
                    if isinstance(block, PlanningDraftResponseBlock)
                ]
                if (
                    not specialist.persistence.published
                    or len(cards) != 1
                    or (cards[0].workflow_run_id, cards[0].draft_id, cards[0].draft_version)
                    != (specialist.run_id, saved_binding.draft_id, saved_binding.draft_version)
                    or any(block.kind == "proposal" for block in execution.output.blocks)
                    or any(
                        action.requires_human_gate
                        for answer in execution.output.agent_results
                        for action in answer.proposed_actions
                    )
                ):
                    failed = True
                    break
                outcome = result.decision.kind
                continue
            if (
                result is None
                and execution.output.execution_plan is not None
                and (
                    execution.output.execution_plan.goal_question is not None
                    and len(execution.output.blocks) == 1
                    and execution.output.blocks[0].kind == "question"
                    and not execution.output.agent_results
                )
            ):
                outcome = "ASK_GOAL"
                gates["SAVE"] = False
            else:
                failed = True
            break
        draft = published[-1] if published else None
        changed, unchanged = (
            _compare_tasks(published[0], draft)
            if (len(published) > 1 and draft is not None)
            else (None, None)
        )
        return AdaptivePlanningObservation(
            outcome=outcome,
            deliverables=tuple(
                field.value
                for field in draft.brief.expected_outcomes
                if isinstance(field.value, str)
            )
            if draft
            else (),
            timing_confirmed=draft.brief.timing.status in {"USER_STATED", "AUTHORIZED_SOURCE"}
            if draft
            else None,
            changed_ids=changed,
            unchanged_ids=unchanged,
            preserved_draft_id=all(binding.draft_id == bindings[0].draft_id for binding in bindings)
            if len(bindings) > 1
            else None,
            gates=gates,
            persisted_effects={"draft_versions": len(published)},
            execution_failed=failed,
            model_calls=model_calls,
            input_tokens=inputs if usage_known else None,
            output_tokens=outputs if usage_known else None,
            latency_ms=round((time.monotonic() - started) * 1000, 3),
            model_refs=tuple(dict.fromkeys(refs)),
        )


class _AdaptiveMockStore:
    """In-memory receipts using the production SAVE verifier and typed patch code."""

    def __init__(self, sources: frozenset[str]) -> None:
        self.context = PlanningValidationContext(permitted_source_refs=sources)
        self.draft: PlanningDraftV2 | None = None
        self.ids: dict[str, UUID] = {}
        self.binding: DraftBinding | None = None
        self.scope: ValidatedDraftScope | None = None
        self.initial: PlanningDraftV2 | None = None

    async def load_permitted_context(
        self, request: PlanningContextRequest
    ) -> PermittedPlanningContext:
        return PermittedPlanningContext(tuple(sorted(self.context.permitted_source_refs)), (), {})

    async def record_repair(self, codes: tuple[str, ...], candidate_digest: str | None) -> None:
        pass

    def _save(self, draft: PlanningDraftV2) -> DraftBinding:
        findings = validate_draft_integrity(draft, self.context)
        if blocking := tuple(item.code for item in findings if "SAVE" in item.blocking_gates):
            raise AdaptivePlanningRejection(blocking)
        if self.initial is None:
            self.initial = draft
        self.draft = draft
        self.binding = DraftBinding(
            draft_id=self.binding.draft_id if self.binding is not None else uuid4(),
            draft_version=self.binding.draft_version + 1 if self.binding else 1,
            fingerprint=sha256(draft.model_dump_json().encode()).hexdigest(),
        )
        return self.binding

    async def save_candidate(self, candidate: PlanningDraftCandidate) -> DraftBinding:
        try:
            draft, ids = allocate_candidate_ids(candidate)
        except ValueError as error:
            raise AdaptivePlanningRejection(("DRAFT_REFERENCES_INVALID",)) from error
        binding = self._save(draft)
        self.ids = ids
        return binding

    async def patch_draft(
        self, patch: DraftPatch, requested_scope: RequestedChangeScope
    ) -> DraftBinding:
        assert self.draft is not None and self.scope is not None
        scope = self.scope.restrict(requested_scope, self.context.permitted_source_refs)
        result = apply_draft_patch(self.draft, patch, scope)
        return self._save(result.candidate)

    def compare_versions(self) -> tuple[frozenset[str] | None, frozenset[str] | None]:
        if self.initial is None or self.draft is None or not self.binding:
            return None, None
        if self.binding.draft_version < 2:
            return None, None

        def by_id(draft: PlanningDraftV2) -> dict[UUID, BaseModel]:
            rows: dict[UUID, BaseModel] = {item.id: item for item in draft.deliverables}
            rows.update({item.plan_item_id: item for item in draft.work_items})
            return rows

        before, after = by_id(self.initial), by_id(self.draft)
        ref_by_id = {stable: label for label, stable in self.ids.items()}
        changed_dependencies = set(self.initial.dependencies) ^ set(self.draft.dependencies)
        affected = {
            endpoint
            for edge in changed_dependencies
            for endpoint in (edge.predecessor_id, edge.successor_id)
        }
        changed: set[str] = set()
        unchanged: set[str] = set()
        for target in before.keys() | after.keys():
            ref = ref_by_id.get(target, str(target))
            if before.get(target) != after.get(target) or target in affected:
                changed.add(ref)
            else:
                unchanged.add(ref)
        return frozenset(changed), frozenset(unchanged)


class _RecordingAdaptiveGateway(MockModelGateway):
    def __init__(self, key: str, script: dict[str, object]) -> None:
        super().__init__(fixtures={key: script}, model_ref="mock:adaptive-planning")
        self.skills: list[str] = []

    async def generate_structured[T: BaseModel](
        self, request: StructuredModelRequest[T]
    ) -> StructuredModelResponse[T]:
        system = request.messages[0].content
        for heading, pin in (
            ("# Construct a project plan", CONSTRUCT_PLAN),
            ("# Maintain a project plan", MAINTAIN_PLAN),
        ):
            if heading in system:
                self.skills.append(pin)
        return await super().generate_structured(request)


def _adaptive_script(case: AdaptivePlanningCase, draft: PlanningDraft) -> dict[str, object]:
    """Project the authored mock plan onto v2. Expectations are graded separately."""
    source = "fixture:brief"
    task_rows: list[dict[str, object]] = []
    deliverables: list[dict[str, object]] = []
    timing = draft.brief.timing
    has_timing = timing.status in {"USER_STATED", "AUTHORIZED_SOURCE"}
    for index, outcome in enumerate(draft.brief.expected_outcomes):
        if not isinstance(outcome.value, str):
            continue
        task = draft.tasks[index] if index < len(draft.tasks) else None
        ref = task.ref if task is not None else f"outcome-{index}"
        acceptance = (
            task.acceptance_criteria[0] if task and task.acceptance_criteria else outcome.value
        )
        deliverables.append(
            {
                "id": ref,
                "title": outcome.value,
                "requiredness": "REQUIRED",
                "acceptance_criteria": [
                    {
                        "id": f"{ref}-acceptance",
                        "statement": acceptance,
                        "requiredness": "REQUIRED",
                    }
                ],
            }
        )
    for index, task in enumerate(draft.tasks if deliverables else ()):
        later = case.scenario == "long-horizon" and index > 0
        owner = deliverables[min(index, len(deliverables) - 1)]
        row: dict[str, object] = {
            "plan_item_id": f"work-{task.ref}",
            "parent_id": owner["id"],
            "title": task.title,
            "kind": "WORK_PACKAGE" if later else "TASK",
            "maturity": "OUTLINED" if later else "DETAILED",
        }
        if not later:
            row["acceptance_criteria"] = [
                {
                    "id": f"{task.ref}-check",
                    "statement": task.title,
                    "requiredness": "REQUIRED",
                }
            ]
        if case.scenario == "hard-constraint":
            row["schedule"] = {"start_day": task.start_day, "end_day": task.end_day}
            row["estimated_effort_hours"] = 8
        task_rows.append(row)
    constraints = (
        [
            {
                "id": "known-timing",
                "kind": "DEADLINE",
                "hardness": "HARD",
                "description": str(timing.value),
                "unit": "CALENDAR_DAYS",
                "limit": {
                    "value": draft.duration_days,
                    "status": "USER_STATED",
                    "source_refs": [source],
                },
            }
        ]
        if has_timing
        else []
    )
    return {
        "draft": {
            "schema_version": "planning-draft-candidate.v1",
            "objective": {
                "value": draft.brief.objective.value,
                "status": "USER_STATED",
                "source_refs": [source],
            },
            "horizon_days": draft.duration_days,
            "deliverables": deliverables,
            "work_items": task_rows,
            "constraints": constraints,
            "dependencies": [
                {
                    "predecessor_id": f"work-{edge.predecessor_ref}",
                    "successor_id": f"work-{edge.successor_ref}",
                }
                for edge in draft.dependencies
            ],
        }
    }


class AdaptiveMockRunner:
    def __init__(
        self, skills: tuple[str, ...], boundaries: Mapping[str, bool] | None = None
    ) -> None:
        self.skills = skills
        self.boundaries = boundaries or {}

    async def __call__(self, case: AdaptivePlanningCase) -> AdaptivePlanningObservation | None:
        if case.layer == "POSTGRES":
            boundary = self.boundaries.get(case.locale)
            if boundary is None:
                return None
            return AdaptivePlanningObservation(
                gates={"APPLY": False} if boundary else {},
                persisted_effects={"projects": 0} if boundary else {},
                execution_failed=not boundary,
            )
        if not case.baseline_candidates:
            return None
        start = time.monotonic()
        store = _AdaptiveMockStore(frozenset({"fixture:brief", "fixture:revision"}))
        state = AdaptivePlanningState(
            uuid4(),
            uuid4(),
            uuid4(),
            "MANAGER",
            case.locale,
            case.turns[0],
            skill_refs=self.skills,
        )
        loaded: list[str] = []
        calls = 0
        outcome: str | None = None
        gates: dict[Gate, bool] = {}
        failed = False
        for turn, fixture in zip(case.turns, case.baseline_candidates, strict=True):
            script = fixture.decision
            mode = "create"
            if script.draft is None:
                reply: dict[str, object] = {"question": script.question}
            elif store.binding is None:
                reply = _adaptive_script(case, script.draft)
            else:
                mode = "revise"
                assert store.draft is not None
                # Scope is fixed by the fixture card and independently checked by the grader.
                target_label = "api"
                owner = next(
                    item for item in store.draft.deliverables if item.id == store.ids[target_label]
                )
                target = owner.acceptance_criteria[0].id
                scope = RequestedChangeScope(
                    target_ids=(owner.id, target),
                    operations=("update_acceptance",),
                    evidence_refs=("fixture:revision",),
                    field_masks={target: frozenset({"statement"})},
                )
                store.scope = ValidatedDraftScope(
                    store.binding,
                    frozenset(scope.target_ids),
                    frozenset(scope.operations),
                    frozenset(scope.evidence_refs),
                    scope.field_masks,
                )
                scripted_task = next(
                    item for item in script.draft.tasks if item.ref == target_label
                )
                reply = {
                    "requested_scope": scope,
                    "patch": {
                        "binding": store.binding,
                        "operations": [
                            {
                                "op": "update_acceptance",
                                "target_id": owner.id,
                                "criterion_id": target,
                                "statement": scripted_task.acceptance_criteria[0],
                            }
                        ],
                    },
                }
                state = replace(
                    state,
                    current_draft=store.draft,
                    current_binding=store.binding,
                    authorized_scope=scope,
                )
            key = f"planning.adaptive.{case.locale}.{mode}"
            gateway = _RecordingAdaptiveGateway(key, reply)
            result = await run_adaptive_planning(
                replace(state, user_brief=turn),
                gateway=gateway,
                context_port=store,
                persistence=store,
            )
            calls += result.model_calls_used
            loaded.extend(gateway.skills)
            if result.outcome == "DRAFT_AVAILABLE":
                outcome = "DRAFT"
                gates["SAVE"] = True
            elif (
                result.outcome == "NEEDS_INPUT"
                and result.question
                and result.question.purpose == "GOAL"
            ):
                outcome = "ASK_GOAL"
                gates["SAVE"] = False
            else:
                failed = True
                break
        draft, binding = store.draft, store.binding
        if draft and case.expected_gate.name == "PREPARE":
            assert draft.horizon_days is not None
            projected = evaluate_materialization(
                draft,
                MaterializationScope(
                    horizon_days=draft.horizon_days,
                    selected_item_ids=tuple(item.plan_item_id for item in draft.work_items),
                ),
                date(2027, 1, 4),
                "UTC",
                context=replace(store.context, trusted_constraints=draft.constraints),
            )
            gates["PREPARE"] = projected.projection is not None
        changed, unchanged = store.compare_versions()
        return AdaptivePlanningObservation(
            outcome=outcome,
            deliverables=tuple(
                item.title for item in draft.deliverables if item.requiredness == "REQUIRED"
            )
            if draft
            else (),
            timing_confirmed=bool(draft.constraints) if draft else None,
            changed_ids=changed,
            unchanged_ids=unchanged,
            preserved_draft_id=binding.draft_id == state.current_binding.draft_id
            if binding and state.current_binding
            else None,
            gates=gates,
            persisted_effects={"draft_versions": binding.draft_version if binding else 0},
            execution_failed=failed,
            model_calls=calls,
            latency_ms=round((time.monotonic() - start) * 1000, 3),
            model_refs=("mock:adaptive-planning",),
            loaded_skills=tuple(loaded),
        )


class MockPlanningMetrics(BaseModel):
    passed_cases: int
    failed_cases: int
    unmeasured_cases: int
    model_calls: int
    latency_ms_p50: float | None = None
    latency_ms_p95: float | None = None


def _mock_metrics(report: AdaptivePlanningEvaluationReport, locale: str) -> MockPlanningMetrics:
    rows = [case for case in report.cases if case.locale == locale and case.layer == "GRAPH"]
    latencies = sorted(case.latency_ms for case in rows if case.latency_ms is not None)
    return MockPlanningMetrics(
        passed_cases=sum(case.status == "PASS" for case in rows),
        failed_cases=sum(case.status == "FAIL" for case in rows),
        unmeasured_cases=sum(case.status == "NOT_RUN" for case in rows),
        model_calls=sum(case.model_calls or 0 for case in rows),
        latency_ms_p50=median(latencies) if latencies else None,
        latency_ms_p95=latencies[math.ceil(len(latencies) * 0.95) - 1] if latencies else None,
    )


class AdaptivePlanningMatrixReport(BaseModel):
    mock: dict[str, AdaptivePlanningEvaluationReport]
    postgres: dict[str, Status]
    mock_graph_metrics: dict[str, dict[str, MockPlanningMetrics]]
    hosted_status: Status = "NOT_RUN"
    production_status: Status = "NOT_RUN"
    promotion_status: Status = "NOT_RUN"
    unmeasured_promotion_checks: tuple[str, ...] = (
        "CALIBRATED_SEMANTIC_AND_OVERPLANNING_THRESHOLDS",
        "HOSTED_REPETITIONS",
        "HOSTED_INPUT_OUTPUT_TOKENS_AND_COST",
        "HOSTED_LATENCY",
        "PRODUCTION_OBSERVATIONS",
        "EVALUATE_SEMANTIC_ABLATION_ON_ASSESSMENT_CASES",
    )


async def evaluate_adaptive_matrix(
    *,
    baseline_boundaries: Mapping[tuple[str, str], bool] | None = None,
    adaptive_boundaries: Mapping[str, bool] | None = None,
) -> AdaptivePlanningMatrixReport:
    cases = load_adaptive_cases()
    mock = {
        "baseline": await evaluate_adaptive_planning(
            cases, ProgressiveBaselineRunner(boundaries=baseline_boundaries)
        )
    }
    for name, omitted in (
        ("candidate", None),
        ("without_construct", CONSTRUCT_PLAN),
        ("without_maintain", MAINTAIN_PLAN),
        ("without_evaluate", EVALUATE_PLAN),
    ):
        permitted = tuple(
            pin for pin in (CONSTRUCT_PLAN, MAINTAIN_PLAN, EVALUATE_PLAN) if pin != omitted
        )
        mock[name] = await evaluate_adaptive_planning(
            cases, AdaptiveMockRunner(permitted, adaptive_boundaries)
        )
    db = adaptive_boundaries or {}
    hard_failure = any(result.status == "FAIL" for result in mock["candidate"].cases)
    return AdaptivePlanningMatrixReport(
        mock=mock,
        mock_graph_metrics={
            name: {locale: _mock_metrics(report, locale) for locale in ("vi", "en")}
            for name, report in mock.items()
        },
        promotion_status="FAIL" if hard_failure else "NOT_RUN",
        postgres={
            locale: ("PASS" if db[locale] else "FAIL") if locale in db else "NOT_RUN"
            for locale in ("vi", "en")
        },
    )


def measure_adaptive_postgres() -> dict[str, bool]:
    """Report exact bilingual lifecycle results from opted-in PostgreSQL execution."""
    if os.getenv("RUN_POSTGRES_INTEGRATION") != "1":
        return {}
    test = "test_adaptive_skills_lifecycle_through_partial_approval"
    with tempfile.TemporaryDirectory(prefix="adaptive-eval-") as folder:
        junit = Path(folder) / "results.xml"
        try:
            subprocess.run(
                [
                    "uv",
                    "run",
                    "--project",
                    str(ROOT / "backend"),
                    "pytest",
                    f"tests/test_planning_draft_approval_integration.py::{test}",
                    "-q",
                    f"--junitxml={junit}",
                ],
                cwd=ROOT / "backend",
                capture_output=True,
                timeout=120,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return {}
        if not junit.exists():
            return {}
        observed: dict[str, bool] = {}
        for node in ET.parse(junit).findall(".//testcase"):
            for locale in ("vi", "en"):
                if node.get("name") == f"{test}[{locale}]" and node.find("skipped") is None:
                    observed[locale] = not any(
                        node.find(kind) is not None for kind in ("failure", "error")
                    )
        return observed


async def _baseline() -> AdaptivePlanningEvaluationReport:
    boundaries = await asyncio.to_thread(measure_postgres_boundaries)
    return await evaluate_adaptive_planning(
        load_adaptive_cases(), ProgressiveBaselineRunner(boundaries=boundaries)
    )


if __name__ == "__main__":
    report = asyncio.run(_baseline())
    print(report.model_dump_json())
    raise SystemExit(0 if report.passed else 1)
