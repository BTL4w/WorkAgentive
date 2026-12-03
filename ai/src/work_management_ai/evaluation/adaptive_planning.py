"""Grade adaptive planning against independently authored expectations."""

import asyncio
import json
import math
import os
import re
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
from work_management_ai.evaluation.adaptive_promotion import HostedPromotionResult
from work_management_ai.evaluation.model_observation import ObservedGateway
from work_management_ai.evaluation.progressive_planning import (
    ROOT,
    EvaluationActor,
    EvaluationCase,
    MockProgressiveEvaluationGateway,
    execute_progressive_graph_case,
    measure_postgres_boundaries,
)
from work_management_ai.model_gateway.contracts import (
    ModelGateway,
    StructuredModelRequest,
    StructuredModelResponse,
)
from work_management_ai.model_gateway.errors import ModelGatewayError
from work_management_ai.model_gateway.mock import MockModelGateway
from work_management_ai.runtime.contracts import PlanningDraftResponseBlock, QuestionResponseBlock
from work_management_ai.schemas.adaptive_planning import PlanningDraftCandidate, PlanningDraftV2
from work_management_ai.schemas.progressive_planning import (
    DraftBinding,
    DraftTask,
    PlanningDraft,
    PlanningField,
    ProgressivePlanningCandidate,
)
from work_management_ai.workflows.planning.adaptive_graph import (
    AdaptivePlanningRejection,
    AdaptivePlanningState,
    PlanningRepairFeedback,
    run_adaptive_planning,
)
from work_management_ai.workflows.planning.adaptive_materialization import (
    MaterializationScope,
    evaluate_materialization,
)
from work_management_ai.workflows.planning.adaptive_patch import (
    DraftPatch,
    DraftReferenceError,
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
    title_aliases: dict[str, tuple[str, ...]] = Field(default_factory=dict)
    expected_scope_out: tuple[str, ...] = ()
    expected_acceptance_terms: tuple[str | tuple[str, ...], ...] = ()
    expected_plan_terms: tuple[str, ...] = ()
    expected_question_topics: tuple[str, ...] = ()
    expected_outline_only_deliverables: tuple[str, ...] = ()
    expected_dependency_chain: tuple[str, ...] = ()
    expected_step_duration_days: int | None = Field(default=None, gt=0)
    expected_prepare_blocker_codes: tuple[str, ...] = ()
    expected_deadline_days: int | None = Field(default=None, gt=0)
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
        titles = set(
            self.expected_required_deliverables
            + self.forbidden_deliverables
            + self.expected_scope_out
            + self.expected_outline_only_deliverables
            + self.expected_dependency_chain
        )
        if not self.title_aliases.keys() <= titles:
            raise ValueError("title aliases must refer to an expected title")
        labels = [
            _label(name) for title in titles for name in (title, *self.title_aliases.get(title, ()))
        ]
        if not all(labels) or len(labels) != len(set(labels)):
            raise ValueError("expectations and their aliases must use distinct nonempty titles")
        if len(self.expected_dependency_chain) == 1:
            raise ValueError("a dependency chain requires at least two work items")
        if self.baseline_candidates and (
            self.layer != "GRAPH" or len(self.baseline_candidates) != len(self.turns)
        ):
            raise ValueError("a scripted graph case needs one answer per turn")
        return self


class AdaptivePlanningObservation(BaseModel):
    """Evidence from a runner. Missing fields mean the check was not measured."""

    outcome: str | None = None
    deliverables: tuple[str, ...] | None = None
    planned_titles: tuple[str, ...] | None = None
    plan_details: tuple[str, ...] = ()
    scope_out: tuple[str, ...] | None = None
    acceptance_criteria: tuple[str, ...] | None = None
    question_text: str | None = None
    outline_only_deliverables: tuple[str, ...] | None = None
    work_item_titles: dict[str, str] | None = None
    dependency_edges: tuple[tuple[str, str], ...] | None = None
    work_item_duration_days: dict[str, int] | None = None
    prepare_blocker_codes: tuple[str, ...] | None = None
    prepare_blocker_targets: tuple[tuple[str, tuple[str, ...]], ...] | None = None
    confirmed_deadline_days: int | None = None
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
    provider_cost_usd: float | None = None
    latency_ms: float | None = None
    model_refs: tuple[str, ...] = ()
    loaded_skills: tuple[str, ...] = ()
    repair_codes: tuple[str, ...] = ()
    execution_error: str | None = None
    review_snapshot: dict[str, object] | None = Field(default=None, exclude=True)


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


def _titles(case: AdaptivePlanningCase, title: str) -> frozenset[str]:
    return frozenset(map(_label, (title, *case.title_aliases.get(title, ()))))


def _contains_term(text: str, term: str) -> bool:
    normalized = _label(term)
    return (
        bool(normalized)
        and re.search(rf"(?<!\w){re.escape(normalized)}(?!\w)", _label(text)) is not None
    )


def _grounded(field: PlanningField) -> bool:
    return field.value is not None and field.status in {"USER_STATED", "AUTHORIZED_SOURCE"}


def _matches_endpoint(statement: str, endpoint: str, code: str) -> bool:
    return _contains_term(statement, endpoint) and _contains_term(statement, code)


def _scope_out(fields: tuple[PlanningField, ...]) -> tuple[str, ...]:
    values: list[str] = []
    for field in fields:
        if not _grounded(field):
            continue
        if isinstance(field.value, str):
            values.append(field.value)
        elif isinstance(field.value, list):
            values.extend(field.value)
    return tuple(values)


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


def _dependency_chain_endpoints(
    case: AdaptivePlanningCase, observed: AdaptivePlanningObservation
) -> set[str] | None:
    titles, edges = observed.work_item_titles, observed.dependency_edges
    if titles is None or edges is None:
        return None

    days = case.expected_step_duration_days
    durations = observed.work_item_duration_days
    if days is not None and durations is None:
        return None
    first, *remaining = case.expected_dependency_chain
    matching_refs: dict[str, set[str]] = {
        title: {
            ref
            for ref, observed_title in titles.items()
            if any(_contains_term(observed_title, label) for label in _titles(case, title))
            and (days is None or (durations is not None and durations.get(ref) == days))
        }
        for title in case.expected_dependency_chain
    }
    reachable = matching_refs[first]
    for title in remaining:
        reachable = {
            after
            for before, after in edges
            if before in reachable and after in matching_refs[title]
        }
    return reachable


def _content_checks(
    case: AdaptivePlanningCase,
    observed: AdaptivePlanningObservation,
    *,
    check_question_terms: bool,
) -> dict[str, bool | None]:
    checks: dict[str, bool | None] = {}
    if case.forbidden_deliverables:
        # A known forbidden entry is a failure even if the full work list was unavailable.
        planned = set(observed.planned_titles or ()) | set(observed.deliverables or ())
        forbidden = any(
            _contains_term(title, alias)
            for title in planned
            for label in case.forbidden_deliverables
            for alias in _titles(case, label)
        )
        checks["FORBIDDEN_WORK"] = (
            False if forbidden else (True if observed.planned_titles is not None else None)
        )
    for check, required, measured in (
        ("SCOPE_OUT", case.expected_scope_out, observed.scope_out),
        (
            "OUTLINE_ONLY",
            case.expected_outline_only_deliverables,
            observed.outline_only_deliverables,
        ),
    ):
        if required:
            checks[check] = (
                all(
                    any(
                        _contains_term(value, label)
                        for value in measured
                        for label in _titles(case, title)
                    )
                    for title in required
                )
                if measured is not None
                else None
            )
    if case.expected_acceptance_terms:
        checks["ACCEPTANCE_CRITERIA"] = (
            all(
                any(
                    _contains_term(text, term)
                    for text in observed.acceptance_criteria
                    for term in ((terms,) if isinstance(terms, str) else terms)
                )
                for terms in case.expected_acceptance_terms
            )
            if observed.acceptance_criteria is not None
            else None
        )
    if case.expected_plan_terms:
        checks["PLAN_TERMS"] = (
            all(
                any(
                    _contains_term(value, term)
                    for value in (
                        *observed.planned_titles,
                        *observed.plan_details,
                        *observed.acceptance_criteria,
                    )
                )
                for term in case.expected_plan_terms
            )
            if observed.planned_titles is not None and observed.acceptance_criteria is not None
            else None
        )
    if check_question_terms and case.expected_question_topics:
        checks["QUESTION_FOCUS"] = question_keyword_match(case, observed.question_text)
    if case.expected_deadline_days is not None:
        checks["DEADLINE_DAYS"] = (
            observed.confirmed_deadline_days == case.expected_deadline_days
            if observed.timing_confirmed is not None
            else None
        )
    endpoints = None
    if case.expected_dependency_chain:
        endpoints = _dependency_chain_endpoints(case, observed)
        checks["DEPENDENCY_CHAIN"] = bool(endpoints) if endpoints is not None else None
    if case.expected_prepare_blocker_codes:
        codes = observed.prepare_blocker_codes
        checks["PREPARE_REASON"] = (
            bool(set(case.expected_prepare_blocker_codes).intersection(codes))
            if codes is not None
            else None
        )
        if checks["PREPARE_REASON"] and endpoints:
            blockers = observed.prepare_blocker_targets
            checks["PREPARE_REASON"] = (
                any(
                    code in case.expected_prepare_blocker_codes and endpoints.intersection(refs)
                    for code, refs in blockers
                )
                if blockers is not None
                else None
            )
    return checks


def question_keyword_match(case: AdaptivePlanningCase, question: str | None) -> bool | None:
    if question is None or not case.expected_question_topics:
        return None
    return any(_contains_term(question, term) for term in case.expected_question_topics)


def _grade(
    case: AdaptivePlanningCase,
    observed: AdaptivePlanningObservation,
    *,
    check_question_terms: bool = True,
) -> AdaptivePlanningCaseResult:
    labels = observed.deliverables or ()
    missing = (
        tuple(
            label
            for label in case.expected_required_deliverables
            if not any(
                _contains_term(title, alias) for title in labels for alias in _titles(case, label)
            )
        )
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
    checks.update(_content_checks(case, observed, check_question_terms=check_question_terms))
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
    """Exercise the v1 harness and graph with an injected or scripted gateway."""

    def __init__(
        self,
        *,
        boundaries: Mapping[tuple[str, str], bool] | None = None,
        gateway: ModelGateway | None = None,
    ) -> None:
        self.boundaries = boundaries or {}
        self.gateway = gateway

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

        if self.gateway is None and not case.baseline_candidates:
            return None
        started = time.monotonic()
        actor = EvaluationActor()
        conversation_id, workflow_id = uuid4(), uuid4()
        gateway = self.gateway if self.gateway is not None else MockProgressiveEvaluationGateway()
        published: list[PlanningDraft] = []
        bindings: list[DraftBinding] = []
        refs: list[str] = []
        model_calls = inputs = outputs = 0
        usage_known = True
        cost_known = True
        cost = 0.0
        outcome: str | None = None
        question_text: str | None = None
        prepare_blocker_codes: tuple[str, ...] | None = None
        prepare_blocker_targets: tuple[tuple[str, tuple[str, ...]], ...] | None = None
        gates: dict[Gate, bool] = {}
        failed = False
        for index, message in enumerate(case.turns):
            script = case.baseline_candidates[index] if self.gateway is None else None
            base = published[-1] if published else None
            binding = bindings[-1] if bindings else None
            execution = await execute_progressive_graph_case(
                EvaluationCase(
                    case_id=case.case_id,
                    scenario=case.scenario,
                    locale=case.locale,
                    message=message,
                    expected=script.decision.kind if script else "DRAFT",
                    layer="GRAPH",
                    active=base is not None,
                    base=base.model_dump(mode="json") if base else None,
                    candidate=script.model_dump(mode="json") if script else None,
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
            cost_known &= observed.cost_known
            cost += observed.cost_usd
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
                prepare_blocker_codes = tuple(
                    finding.code
                    for finding in (*result.validation.errors, *result.validation.conflicts)
                )
                prepare_blocker_targets = tuple(
                    (conflict.code, conflict.chain_refs) for conflict in result.validation.conflicts
                )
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
            direct_goal_question = (
                result is None
                and execution.output.execution_plan is not None
                and execution.output.execution_plan.goal_question is not None
                and not execution.output.agent_results
            )
            delegated_goal_question = (
                result is not None
                and result.decision is not None
                and result.decision.kind == "ASK_GOAL"
                and not specialist.persistence.published
            )
            if (direct_goal_question or delegated_goal_question) and (
                len(execution.output.blocks) == 1
                and isinstance(execution.output.blocks[0], QuestionResponseBlock)
            ):
                outcome = "ASK_GOAL"
                question_text = execution.output.blocks[0].question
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
        if self.gateway is not None and changed is not None and unchanged is not None:
            labels = {
                task.ref: label
                for label, endpoint, code in (
                    ("api", "POST /orders", "201"),
                    ("smoke", "GET /health", "200"),
                )
                for task in published[0].tasks
                if any(
                    _matches_endpoint(criterion, endpoint, code)
                    for criterion in task.acceptance_criteria
                )
            }
            if set(labels.values()) != {"api", "smoke"} or len(labels) != 2:
                failed = True
            else:
                changed = frozenset(labels.get(ref, f"unlabeled:{ref}") for ref in changed)
                unchanged = frozenset(labels.get(ref, f"unlabeled:{ref}") for ref in unchanged)
        timing = draft.brief.timing if draft else None
        timing_confirmed = _grounded(timing) if timing is not None else None
        confirmed_deadline_days = (
            timing.value
            if timing is not None and timing_confirmed and type(timing.value) is int
            else None
        )
        deliverables = (
            tuple(
                field.value
                for field in draft.brief.expected_outcomes
                if isinstance(field.value, str)
            )
            if draft
            else ()
        )
        task_titles = {task.ref: task.title for task in draft.tasks} if draft else {}
        prior_criteria: set[tuple[str, str]] = (
            {
                (task.ref, criterion)
                for task in published[0].tasks
                for criterion in task.acceptance_criteria
            }
            if len(published) > 1
            else set()
        )
        return AdaptivePlanningObservation(
            outcome=outcome,
            question_text=question_text,
            deliverables=deliverables,
            planned_titles=(*deliverables, *task_titles.values()) if draft else None,
            plan_details=tuple(task.description for task in draft.tasks if task.description)
            if draft
            else (),
            scope_out=_scope_out(draft.brief.scope_out) if draft else None,
            acceptance_criteria=tuple(
                criterion
                for task in draft.tasks
                for criterion in task.acceptance_criteria
                if (task.ref, criterion) not in prior_criteria
            )
            if draft
            else None,
            work_item_titles=task_titles if draft else None,
            dependency_edges=tuple(
                (edge.predecessor_ref, edge.successor_ref) for edge in draft.dependencies
            )
            if draft
            else None,
            prepare_blocker_codes=prepare_blocker_codes,
            prepare_blocker_targets=prepare_blocker_targets,
            work_item_duration_days={task.ref: task.duration_days for task in draft.tasks}
            if draft
            else None,
            timing_confirmed=timing_confirmed,
            confirmed_deadline_days=confirmed_deadline_days,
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
            provider_cost_usd=cost if model_calls and cost_known else None,
            latency_ms=round((time.monotonic() - started) * 1000, 3),
            model_refs=tuple(dict.fromkeys(refs)),
            review_snapshot={
                "draft": draft.model_dump(mode="json") if draft else None,
                "previous_draft": published[0].model_dump(mode="json")
                if len(published) > 1
                else None,
                "question": question_text,
                "prepare_allowed": gates.get("PREPARE"),
                "prepare_blocker_codes": prepare_blocker_codes,
            }
            if self.gateway is not None
            else None,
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
        self.comparison_labels: dict[UUID, str] = {}
        self.repair_codes: list[str] = []

    async def load_permitted_context(
        self, request: PlanningContextRequest
    ) -> PermittedPlanningContext:
        facts: dict[str, object] = (
            {
                "initial_goal_source": "fixture:brief",
                "current_message_ref": "fixture:revision" if self.binding else "fixture:brief",
            }
            if "fixture:brief" in self.context.permitted_source_refs
            else {}
        )
        return PermittedPlanningContext(
            tuple(sorted(self.context.permitted_source_refs)), (), facts
        )

    async def record_repair(
        self,
        codes: tuple[str, ...],
        candidate_digest: str | None,
        *,
        feedback: tuple[PlanningRepairFeedback, ...] = (),
    ) -> None:
        self.repair_codes.extend(codes)

    def _save(self, draft: PlanningDraftV2, local_ids: dict[str, UUID]) -> DraftBinding:
        findings = validate_draft_integrity(draft, self.context)
        if any("SAVE" in item.blocking_gates for item in findings):
            raise AdaptivePlanningRejection.from_save_findings(findings, local_ids)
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
        except DraftReferenceError as error:
            raise AdaptivePlanningRejection.from_reference(error) from error
        binding = self._save(draft, ids)
        self.ids = ids
        return binding

    async def patch_draft(
        self, patch: DraftPatch, requested_scope: RequestedChangeScope
    ) -> DraftBinding:
        assert self.draft is not None and self.scope is not None
        try:
            scope = self.scope.restrict(requested_scope, self.context.permitted_source_refs)
            result = apply_draft_patch(self.draft, patch, scope)
        except DraftReferenceError as error:
            raise AdaptivePlanningRejection.from_reference(error) from error
        except ValueError as error:
            raise AdaptivePlanningRejection(("PATCH_INVALID_OR_OUTSIDE_SCOPE",)) from error
        if not result.diff and self.binding is not None:
            return self.binding
        return self._save(result.candidate, result.provisional_refs)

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
        ref_by_id = self.comparison_labels or {stable: label for label, stable in self.ids.items()}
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
    has_timing = _grounded(timing) and type(timing.value) is int
    for index, outcome in enumerate(draft.brief.expected_outcomes):
        if not isinstance(outcome.value, str):
            continue
        task = draft.tasks[index] if index < len(draft.tasks) else None
        ref = task.ref if task is not None else f"outcome-{index}"
        deliverables.append(
            {
                "id": ref,
                "title": outcome.value,
                "requiredness": "REQUIRED",
                "acceptance_criteria": [
                    {
                        "id": f"{ref}-acceptance-{number}",
                        "statement": statement,
                        "requiredness": "REQUIRED",
                    }
                    for number, statement in enumerate(task.acceptance_criteria if task else ())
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
                    "id": f"{task.ref}-check-{number}",
                    "statement": statement,
                    "requiredness": "REQUIRED",
                }
                for number, statement in enumerate(task.acceptance_criteria)
            ]
        if case.scenario == "hard-constraint":
            row["schedule"] = {"start_day": task.start_day, "end_day": task.end_day}
            row["duration_days"] = task.duration_days
            row["estimated_effort_hours"] = task.estimated_effort_hours
            if task.duration_source != "AI_ASSUMPTION":
                row["estimate_source_refs"] = [source]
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
                    "value": timing.value,
                    "status": timing.status,
                    "source_refs": [source],
                },
            }
        ]
        if has_timing
        else []
    )
    if (budget := draft.brief.budget) is not None:
        constraints.append(
            {
                "id": "known-budget",
                "kind": "BUDGET",
                "hardness": "SOFT",
                "description": "Printing budget",
                "unit": budget.currency,
                "limit": {
                    "value": budget.amount,
                    "status": budget.status,
                    "source_refs": [source] if budget.source_refs else [],
                    "assumption_reason": budget.assumption_reason,
                },
            }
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
            "scope_out": [
                {
                    **field.model_dump(mode="json"),
                    "source_refs": [source] if field.source_refs else [],
                }
                for field in draft.brief.scope_out
            ],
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


def _outline_only_deliverables(draft: PlanningDraftV2) -> tuple[str, ...]:
    items = {item.plan_item_id: item for item in draft.work_items}
    represented: set[UUID] = set()
    planned: set[UUID] = set()
    for item in items.values():
        root = item.parent_id
        while root in items:
            root = items[root].parent_id
        represented.add(root)
        if item.maturity == "DETAILED" or any(
            value is not None
            for value in (
                item.schedule,
                item.duration_days,
                item.estimated_effort_hours,
            )
        ):
            planned.add(root)
    return tuple(item.title for item in draft.deliverables if item.id in represented - planned)


def _adaptive_criteria(draft: PlanningDraftV2) -> dict[UUID, str]:
    return {
        criterion.id: criterion.statement
        for criterion in (
            *draft.success_criteria,
            *(
                criterion
                for item in (*draft.deliverables, *draft.work_items)
                for criterion in item.acceptance_criteria
            ),
        )
        if criterion.requiredness == "REQUIRED"
    }


class AdaptiveMockRunner:
    def __init__(
        self,
        skills: tuple[str, ...],
        boundaries: Mapping[str, bool] | None = None,
        *,
        gateway: ModelGateway | None = None,
    ) -> None:
        self.skills = skills
        self.boundaries = boundaries or {}
        self.gateway = gateway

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
        if self.gateway is None and not case.baseline_candidates:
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
        question_text: str | None = None
        prepare_blocker_codes: tuple[str, ...] | None = None
        prepare_blocker_targets: tuple[tuple[str, tuple[str, ...]], ...] | None = None
        gates: dict[Gate, bool] = {}
        failed = False
        execution_error: str | None = None
        observed = ObservedGateway(self.gateway) if self.gateway is not None else None
        for index, turn in enumerate(case.turns):
            script = case.baseline_candidates[index].decision if observed is None else None
            mode = "revise" if store.binding is not None else "create"
            if store.binding is not None and store.draft is not None:
                if script is None:
                    # Model-generated IDs are never used as fixture labels. Simulate the
                    # manager selecting the API criterion on the exact persisted card.
                    matches = [
                        (item.id, criterion.id)
                        for item in store.draft.deliverables
                        for criterion in item.acceptance_criteria
                        if _matches_endpoint(criterion.statement, "POST /orders", "201")
                    ]
                    smoke_ids = {
                        item.id
                        for item in store.draft.deliverables
                        if any(
                            _matches_endpoint(criterion.statement, "GET /health", "200")
                            for criterion in item.acceptance_criteria
                        )
                    }
                    if len(matches) != 1 or len(smoke_ids) != 1 or matches[0][0] in smoke_ids:
                        failed = True
                        execution_error = "REVISION_TARGET_NOT_FOUND"
                        break
                    ((owner_id, target),) = matches
                    store.comparison_labels = {owner_id: "api", smoke_ids.pop(): "smoke"}
                else:
                    owner = next(
                        item for item in store.draft.deliverables if item.id == store.ids["api"]
                    )
                    owner_id, target = owner.id, owner.acceptance_criteria[0].id
                scope = RequestedChangeScope(
                    target_ids=(owner_id, target),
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
                state = replace(
                    state,
                    current_draft=store.draft,
                    current_binding=store.binding,
                    authorized_scope=scope,
                )
            if script is None:
                assert observed is not None
                gateway: ModelGateway = observed
            else:
                if script.draft is None:
                    reply: dict[str, object] = {"question": script.question}
                elif mode == "create":
                    reply = _adaptive_script(case, script.draft)
                else:
                    assert state.authorized_scope is not None
                    owner_id, target = state.authorized_scope.target_ids
                    scripted_task = next(item for item in script.draft.tasks if item.ref == "api")
                    reply = {
                        "requested_scope": state.authorized_scope,
                        "patch": {
                            "binding": state.current_binding,
                            "operations": [
                                {
                                    "op": "update_acceptance",
                                    "target_id": owner_id,
                                    "criterion_id": target,
                                    "statement": scripted_task.acceptance_criteria[0],
                                }
                            ],
                        },
                    }
                gateway = _RecordingAdaptiveGateway(
                    f"planning.adaptive.{case.locale}.{mode}", reply
                )
            try:
                async with asyncio.timeout(120):
                    result = await run_adaptive_planning(
                        replace(state, user_brief=turn),
                        gateway=gateway,
                        context_port=store,
                        persistence=store,
                    )
            except (ModelGatewayError, TimeoutError) as error:
                failed = True
                execution_error = type(error).__name__
                break
            calls += result.model_calls_used
            if isinstance(gateway, _RecordingAdaptiveGateway):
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
                question_text = result.question.text
                gates["SAVE"] = False
            else:
                failed = True
                execution_error = result.safe_error_code or result.outcome
                break
        draft, binding = store.draft, store.binding
        deadlines = tuple(
            constraint
            for constraint in (draft.constraints if draft else ())
            if constraint.kind == "DEADLINE" and _grounded(constraint.limit)
        )
        hard_deadlines = tuple(
            constraint
            for constraint in deadlines
            if constraint.hardness == "HARD"
            and constraint.unit == "CALENDAR_DAYS"
            and not constraint.affected_item_ids
            and type(constraint.limit.value) is int
        )
        horizon = (draft.horizon_days or case.expected_deadline_days) if draft else None
        if draft and horizon is not None and case.expected_gate.name == "PREPARE":
            # Use only the deadline independently supplied by this fixture's brief.
            trusted = tuple(
                constraint
                for constraint in hard_deadlines
                if constraint.limit.value == case.expected_deadline_days
            )
            projected = evaluate_materialization(
                draft,
                MaterializationScope(
                    horizon_days=horizon,
                    selected_item_ids=tuple(item.plan_item_id for item in draft.work_items),
                ),
                date(2027, 1, 4),
                "UTC",
                context=replace(store.context, trusted_constraints=trusted),
            )
            gates["PREPARE"] = projected.projection is not None
            prepare_blocker_codes = tuple(
                finding.code
                for finding in projected.findings
                if "PREPARE" in finding.blocking_gates
            )
            prepare_blocker_targets = tuple(
                (finding.code, finding.affected_entities)
                for finding in projected.findings
                if "PREPARE" in finding.blocking_gates
            )
        changed, unchanged = store.compare_versions()
        prior_criteria: dict[UUID, str] = (
            _adaptive_criteria(store.initial)
            if store.initial is not None and changed is not None
            else {}
        )
        task_titles = {item.plan_item_id: item.title for item in draft.work_items} if draft else {}
        return AdaptivePlanningObservation(
            outcome=outcome,
            question_text=question_text,
            deliverables=tuple(
                item.title for item in draft.deliverables if item.requiredness == "REQUIRED"
            )
            if draft
            else (),
            planned_titles=(*(item.title for item in draft.deliverables), *task_titles.values())
            if draft
            else None,
            plan_details=tuple(item.description for item in draft.work_items if item.description)
            if draft
            else (),
            scope_out=_scope_out(draft.scope_out) if draft else None,
            acceptance_criteria=tuple(
                statement
                for key, statement in _adaptive_criteria(draft).items()
                if prior_criteria.get(key) != statement
            )
            if draft
            else None,
            outline_only_deliverables=_outline_only_deliverables(draft) if draft else None,
            work_item_titles={str(item_id): title for item_id, title in task_titles.items()}
            if draft
            else None,
            dependency_edges=tuple(
                (str(edge.predecessor_id), str(edge.successor_id)) for edge in draft.dependencies
            )
            if draft
            else None,
            prepare_blocker_codes=prepare_blocker_codes,
            prepare_blocker_targets=prepare_blocker_targets,
            work_item_duration_days={
                str(item.plan_item_id): item.duration_days
                for item in draft.work_items
                if item.duration_days is not None
            }
            if draft
            else None,
            timing_confirmed=bool(deadlines) if draft else None,
            confirmed_deadline_days=min(
                (
                    constraint.limit.value
                    for constraint in hard_deadlines
                    if type(constraint.limit.value) is int
                ),
                default=None,
            ),
            changed_ids=changed,
            unchanged_ids=unchanged,
            preserved_draft_id=binding.draft_id == state.current_binding.draft_id
            if binding and state.current_binding
            else None,
            gates=gates,
            persisted_effects={"draft_versions": binding.draft_version if binding else 0},
            execution_failed=failed,
            model_calls=observed.calls if observed else calls,
            input_tokens=observed.inputs
            if observed and observed.calls and observed.usage_known
            else None,
            output_tokens=observed.outputs
            if observed and observed.calls and observed.usage_known
            else None,
            provider_cost_usd=observed.cost_usd
            if observed and observed.calls and observed.cost_known
            else None,
            latency_ms=round((time.monotonic() - start) * 1000, 3),
            model_refs=tuple(dict.fromkeys(observed.refs))
            if observed
            else ("mock:adaptive-planning",),
            loaded_skills=tuple(loaded),
            repair_codes=tuple(store.repair_codes),
            execution_error=execution_error,
            review_snapshot={
                "draft": draft.model_dump(mode="json") if draft else None,
                "previous_draft": store.initial.model_dump(mode="json")
                if store.initial and changed is not None
                else None,
                "question": question_text,
                "prepare_allowed": gates.get("PREPARE"),
                "prepare_blocker_codes": prepare_blocker_codes,
            }
            if observed is not None
            else None,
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
    hosted: HostedPromotionResult | None = None
    production_status: Status = "NOT_RUN"
    promotion_status: Status = "NOT_RUN"
    promotion_failed_checks: tuple[str, ...] = ()
    unmeasured_promotion_checks: tuple[str, ...] = ()


async def evaluate_adaptive_matrix(
    *,
    baseline_boundaries: Mapping[tuple[str, str], bool] | None = None,
    adaptive_boundaries: Mapping[str, bool] | None = None,
    hosted: HostedPromotionResult | None = None,
    production_status: Status = "NOT_RUN",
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
    postgres: dict[str, Status] = {
        locale: "PASS" if passed else "FAIL"
        for locale, passed in (adaptive_boundaries or {}).items()
    }
    for locale in ("vi", "en"):
        postgres.setdefault(locale, "NOT_RUN")
    failed = list(hosted.failed_checks if hosted else ())
    graph_statuses = {
        result.status
        for name, report in mock.items()
        for result in report.cases
        if result.layer == "GRAPH"
        and not (
            name == "baseline"
            and result.status == "NOT_RUN"
            and result.unmeasured_checks == ("OUTLINE_ONLY",)
        )
    }
    if "FAIL" in graph_statuses or "FAIL" in postgres.values():
        failed.append("SCRIPTED_OR_POSTGRES_INVARIANTS")
    pending = list(hosted.unmeasured_checks if hosted else ("HOSTED_EVIDENCE",))
    if "NOT_RUN" in graph_statuses:
        pending.append("SCRIPTED_PLANNING_INVARIANTS")
    if hosted and hosted.status == "NOT_RUN" and not pending:
        pending.append("HOSTED_EVIDENCE")
    if production_status == "FAIL":
        failed.append("PRODUCTION_OBSERVATIONS")
    elif production_status == "NOT_RUN":
        pending.append("PRODUCTION_OBSERVATIONS")
    if "NOT_RUN" in postgres.values():
        pending.append("POSTGRES_ADAPTIVE_LIFECYCLE")
    legacy = [result.status for result in mock["baseline"].cases if result.layer == "POSTGRES"]
    if "FAIL" in legacy:
        failed.append("POSTGRES_PROGRESSIVE_STALE_APPROVAL")
    if "NOT_RUN" in legacy:
        pending.append("POSTGRES_PROGRESSIVE_STALE_APPROVAL")
    promotion_status: Status = "PASS"
    if failed or (hosted and hosted.status == "FAIL"):
        promotion_status = "FAIL"
    elif pending:
        promotion_status = "NOT_RUN"
    return AdaptivePlanningMatrixReport(
        mock=mock,
        mock_graph_metrics={
            name: {locale: _mock_metrics(report, locale) for locale in ("vi", "en")}
            for name, report in mock.items()
        },
        hosted=hosted,
        hosted_status=hosted.status if hosted else "NOT_RUN",
        production_status=production_status,
        promotion_status=promotion_status,
        promotion_failed_checks=tuple(failed),
        unmeasured_promotion_checks=tuple(pending),
        postgres=postgres,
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
                    "python",
                    "-m",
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
