"""Grade adaptive planning against independently authored expectations."""

import asyncio
import json
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from work_management_ai.evaluation.progressive_planning import (
    ROOT,
    EvaluationActor,
    EvaluationCase,
    MockProgressiveEvaluationGateway,
    execute_progressive_graph_case,
    measure_postgres_boundaries,
)
from work_management_ai.runtime.contracts import PlanningDraftResponseBlock
from work_management_ai.schemas.progressive_planning import (
    DraftBinding,
    DraftTask,
    PlanningDraft,
    ProgressivePlanningCandidate,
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


async def _baseline() -> AdaptivePlanningEvaluationReport:
    boundaries = await asyncio.to_thread(measure_postgres_boundaries)
    return await evaluate_adaptive_planning(
        load_adaptive_cases(), ProgressiveBaselineRunner(boundaries=boundaries)
    )


if __name__ == "__main__":
    report = asyncio.run(_baseline())
    print(report.model_dump_json())
    raise SystemExit(0 if report.passed else 1)
