"""Validate and compare offline evidence from the hosted adaptive planning matrix."""

import json
import math
from collections.abc import Iterable, Mapping, Sequence, Set
from hashlib import sha256
from statistics import median
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from work_management_ai.evaluation.model_observation import ObservedModelFailure

type Status = Literal["PASS", "FAIL", "NOT_RUN"]
type Split = Literal["development", "holdout"]
type Configuration = Literal[
    "baseline", "candidate", "without_construct", "without_maintain", "without_evaluate"
]
type Count = Annotated[int, Field(strict=True, ge=0)]
type Measurement = Annotated[float, Field(strict=True, ge=0, allow_inf_nan=False)]
type Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
type Identifier = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]

CONFIGURATIONS: tuple[Configuration, ...] = (
    "baseline",
    "candidate",
    "without_construct",
    "without_maintain",
    "without_evaluate",
)
MIN_REPETITIONS = 3
ASSESSMENT_CONFIGURATIONS: tuple[Configuration, ...] = ("candidate", "without_evaluate")


class MissingPlanningRequirement(BaseModel):
    """Review finding tied to an excerpt of the synthetic brief and optional draft evidence."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    brief_quote: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
    ]
    missing_evidence: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
    ]
    plan_quote: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
        | None
    ) = None


class SemanticReviewDiagnostics(BaseModel):
    """Structured diagnostics captured when a semantic review returns NOT_RUN."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    observed_work_item_ids: tuple[str, ...] = ()
    unnecessary_item_ids: tuple[str, ...] = ()
    overdecomposed_item_ids: tuple[str, ...] = ()
    unknown_item_ids: tuple[str, ...] = ()
    overlapping_item_ids: tuple[str, ...] = ()
    completeness: bool | None = None
    failed_dimensions: tuple[Identifier, ...] = ()
    ungrounded_brief_quotes: tuple[str, ...] = ()
    ungrounded_plan_quotes: tuple[str, ...] = ()
    rejected_missing_requirements: tuple[MissingPlanningRequirement, ...] = ()


class SemanticPlanningRating(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    status: Status
    rated_items: Count | None = None
    unnecessary_items: Count | None = None
    overdecomposed_items: Count | None = None
    failed_dimensions: tuple[Identifier, ...] = ()
    missing_requirements: tuple[MissingPlanningRequirement, ...] = ()
    not_run_reasons: tuple[Identifier, ...] = ()
    diagnostics: SemanticReviewDiagnostics | None = None

    @model_validator(mode="after")
    def validate_counts(self) -> "SemanticPlanningRating":
        if self.rated_items is not None and (
            max(self.unnecessary_items or 0, self.overdecomposed_items or 0) > self.rated_items
        ):
            raise ValueError("review findings cannot exceed the number of reviewed work items")
        return self


class CalibrationSampleEvidence(BaseModel):
    """Per-sample verdict and diagnostics captured during reviewer calibration."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    repetition: int = Field(strict=True, ge=1)
    verdict: Status
    expected_work_counts: tuple[Count, Count] | None = None
    observed_work_counts: tuple[Count, Count] | None = None
    failed_dimensions: tuple[Identifier, ...] = ()
    not_run_reasons: tuple[Identifier, ...] = ()
    missing_requirements: tuple[MissingPlanningRequirement, ...] = ()
    diagnostics: SemanticReviewDiagnostics | None = None
    model_failures: tuple[ObservedModelFailure, ...] = ()


class CalibrationCaseEvidence(BaseModel):
    """Aggregated calibration result paired with per-sample verdicts and reasons."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    status: Status
    expected: Status
    aggregation_reason: Identifier
    samples: tuple[CalibrationSampleEvidence, ...] = ()


class HostedPlanningRun(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    configuration: Configuration
    case_id: Identifier
    repetition: int = Field(strict=True, ge=1)
    deterministic_status: Status
    failed_checks: tuple[Identifier, ...] = ()
    unmeasured_checks: tuple[Identifier, ...] = ()
    execution_error: Identifier | None = None
    model_failures: tuple[ObservedModelFailure, ...] = ()
    question_text: str | None = None
    question_keyword_match: bool | None = None
    repair_codes: tuple[Identifier, ...] = ()
    semantic: SemanticPlanningRating | None = None
    review_snapshot: dict[str, object] | None = None
    latency_ms: Measurement | None = None
    model_calls: Count | None = None
    input_tokens: Count | None = None
    output_tokens: Count | None = None
    provider_cost_usd: Measurement | None = None
    model_refs: tuple[Identifier, ...] = ()
    required_deliverable_coverage: Annotated[float, Field(ge=0, le=1)] | None = None
    unaffected_preservation: Annotated[float, Field(ge=0, le=1)] | None = None


class HostedPromotionPolicy(BaseModel):
    """Reviewed limits and configuration selected before the holdout run."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    model_ref: Identifier
    route: Identifier
    reviewer_id: Identifier
    repetitions: int = Field(default=MIN_REPETITIONS, strict=True, ge=MIN_REPETITIONS)
    max_p95_latency_ms: Measurement
    max_p95_cost_usd: Measurement


def promotion_policy_digest(policy: HostedPromotionPolicy) -> str:
    content = json.dumps(policy.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return sha256(content.encode()).hexdigest()


class ProductionPlanningSample(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    runs: Count
    reviewed_runs: Count
    hard_gate_violations: Count
    semantic_failures: Count
    latency_ms_p95: Measurement | None = None
    provider_cost_usd_p95: Measurement | None = None

    @model_validator(mode="after")
    def valid_review_counts(self) -> "ProductionPlanningSample":
        if self.semantic_failures > self.reviewed_runs or self.reviewed_runs > self.runs:
            raise ValueError("production review counts exceed the sampled runs")
        return self


class ProductionPlanningEvidence(BaseModel):
    """Reviewed report from an observed production cohort for this release and policy."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    source_ref: Identifier
    runner_digest: Digest
    policy_digest: Digest
    by_locale: dict[Literal["vi", "en"], ProductionPlanningSample]


def evaluate_production_promotion(
    evidence: ProductionPlanningEvidence | None,
    policy: HostedPromotionPolicy | None,
    *,
    runner_digest: str,
) -> Status:
    if (
        evidence is None
        or policy is None
        or evidence.runner_digest != runner_digest
        or evidence.policy_digest != promotion_policy_digest(policy)
    ):
        return "NOT_RUN"
    pending = set(evidence.by_locale) != {"vi", "en"}
    for sample in evidence.by_locale.values():
        if sample.hard_gate_violations or sample.semantic_failures:
            return "FAIL"
        if sample.latency_ms_p95 is not None and sample.latency_ms_p95 > policy.max_p95_latency_ms:
            return "FAIL"
        if (
            sample.provider_cost_usd_p95 is not None
            and sample.provider_cost_usd_p95 > policy.max_p95_cost_usd
        ):
            return "FAIL"
        pending |= (
            sample.runs == 0
            or sample.reviewed_runs != sample.runs
            or sample.latency_ms_p95 is None
            or sample.provider_cost_usd_p95 is None
        )
    return "NOT_RUN" if pending else "PASS"


class HostedPlanningEvidence(BaseModel):
    """Artifact from a hosted runner and an independent calibrated review."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    fixture_digest: Digest
    runner_digest: Digest | None = None
    policy_digest: Digest | None = None
    model_ref: Identifier
    route: Identifier
    reviewer_id: Identifier | None = None
    calibration: dict[str, Status] = Field(default_factory=lambda: dict[str, Status]())
    calibration_details: dict[str, CalibrationCaseEvidence] = Field(
        default_factory=lambda: dict[str, CalibrationCaseEvidence]()
    )
    development: tuple[HostedPlanningRun, ...] = ()
    holdout: tuple[HostedPlanningRun, ...] = ()
    assessments: dict[Split, tuple[HostedPlanningRun, ...]] = Field(
        default_factory=lambda: dict[Split, tuple[HostedPlanningRun, ...]]()
    )


class HostedPlanningMetrics(BaseModel):
    runs: int
    deterministic_passed: int
    deterministic_failed: int
    semantic_passed: int
    semantic_failed: int
    semantic_samples: int
    latency_samples: int
    usage_samples: int
    cost_samples: int
    latency_ms_p50: float | None
    latency_ms_p95: float | None
    provider_cost_usd_p50: float | None
    provider_cost_usd_p95: float | None
    model_calls: int | None
    input_tokens: int | None
    output_tokens: int | None
    rated_items: int
    unnecessary_items: int
    overdecomposed_items: int
    unnecessary_work_rate: float | None
    overdecomposition_rate: float | None


class HostedPromotionResult(BaseModel):
    status: Status = "NOT_RUN"
    development_status: Status = "NOT_RUN"
    holdout_status: Status = "NOT_RUN"
    unmeasured_checks: tuple[str, ...] = ()
    failed_checks: tuple[str, ...] = ()
    metrics: dict[Split, dict[Configuration, HostedPlanningMetrics]] = Field(
        default_factory=lambda: dict[Split, dict[Configuration, HostedPlanningMetrics]]()
    )
    assessment_metrics: dict[Split, dict[Configuration, HostedPlanningMetrics]] = Field(
        default_factory=lambda: dict[Split, dict[Configuration, HostedPlanningMetrics]]()
    )


def _deterministic_status(row: HostedPlanningRun) -> Status:
    if (
        row.failed_checks
        or row.deterministic_status == "FAIL"
        or any(
            value is not None and value < 1
            for value in (row.required_deliverable_coverage, row.unaffected_preservation)
        )
    ):
        return "FAIL"
    if row.unmeasured_checks or row.execution_error:
        return "NOT_RUN"
    return row.deterministic_status


def _deterministic_measured(row: HostedPlanningRun) -> bool:
    # Progressive v1 cannot represent work left at outline maturity.
    if (
        row.configuration == "baseline"
        and row.unmeasured_checks == ("OUTLINE_ONLY",)
        and row.execution_error is None
    ):
        return True
    return not row.unmeasured_checks and _deterministic_status(row) != "NOT_RUN"


def _semantic_status(rating: SemanticPlanningRating | None) -> Status:
    if rating is None:
        return "NOT_RUN"
    if rating.failed_dimensions:
        return "FAIL"
    return rating.status


def _total(values: Iterable[int | None]) -> int | None:
    measured = [value for value in values if value is not None]
    return sum(measured) if measured else None


def summarize_hosted_runs(rows: Sequence[HostedPlanningRun]) -> HostedPlanningMetrics:
    """Summarize available measurements and report how many runs supplied each."""
    latencies = sorted(row.latency_ms for row in rows if row.latency_ms is not None)
    costs = sorted(row.provider_cost_usd for row in rows if row.provider_cost_usd is not None)
    reviewed = [
        rating
        for row in rows
        if (rating := row.semantic) is not None
        and _semantic_status(rating) != "NOT_RUN"
        and rating.rated_items is not None
        and rating.unnecessary_items is not None
        and rating.overdecomposed_items is not None
    ]
    rated_items = sum(rating.rated_items or 0 for rating in reviewed)
    unnecessary_items = sum(rating.unnecessary_items or 0 for rating in reviewed)
    overdecomposed_items = sum(rating.overdecomposed_items or 0 for rating in reviewed)

    return HostedPlanningMetrics(
        runs=len(rows),
        deterministic_passed=sum(_deterministic_status(row) == "PASS" for row in rows),
        deterministic_failed=sum(_deterministic_status(row) == "FAIL" for row in rows),
        semantic_passed=sum(_semantic_status(rating) == "PASS" for rating in reviewed),
        semantic_failed=sum(_semantic_status(row.semantic) == "FAIL" for row in rows),
        semantic_samples=len(reviewed),
        latency_samples=len(latencies),
        usage_samples=sum(
            bool(row.model_calls) and row.input_tokens is not None and row.output_tokens is not None
            for row in rows
        ),
        cost_samples=len(costs),
        latency_ms_p50=median(latencies) if latencies else None,
        latency_ms_p95=latencies[math.ceil(len(latencies) * 0.95) - 1] if latencies else None,
        provider_cost_usd_p50=median(costs) if costs else None,
        provider_cost_usd_p95=costs[math.ceil(len(costs) * 0.95) - 1] if costs else None,
        model_calls=_total(row.model_calls for row in rows),
        input_tokens=_total(row.input_tokens for row in rows),
        output_tokens=_total(row.output_tokens for row in rows),
        rated_items=rated_items,
        unnecessary_items=unnecessary_items,
        overdecomposed_items=overdecomposed_items,
        unnecessary_work_rate=unnecessary_items / rated_items if rated_items else None,
        overdecomposition_rate=overdecomposed_items / rated_items if rated_items else None,
    )


def _group_hosted_runs(
    rows: Sequence[HostedPlanningRun],
    case_ids: Set[str],
    repetitions: int,
    configurations: tuple[Configuration, ...] = CONFIGURATIONS,
) -> tuple[dict[Configuration, list[HostedPlanningRun]], set[Configuration]]:
    grouped: dict[Configuration, list[HostedPlanningRun]] = {name: [] for name in configurations}
    for row in rows:
        if (
            row.configuration in grouped
            and row.case_id in case_ids
            and 1 <= row.repetition <= repetitions
        ):
            grouped[row.configuration].append(row)
    complete: set[Configuration] = {
        name
        for name, runs in grouped.items()
        if case_ids
        and len(runs)
        == len({(run.case_id, run.repetition) for run in runs})
        == len(case_ids) * repetitions
    }
    return grouped, complete


def _assessment_checks(
    rows: tuple[HostedPlanningRun, ...],
    case_ids: Set[str],
    repetitions: int,
    model_ref: str,
    split: Split,
    *,
    calibrated: bool,
    policy: HostedPromotionPolicy | None,
    failed: set[str],
    unmeasured: set[str],
) -> dict[Configuration, HostedPlanningMetrics]:
    matching = tuple(row for row in rows if set(row.model_refs) == {model_ref})
    grouped, complete = _group_hosted_runs(
        matching, case_ids, repetitions, ASSESSMENT_CONFIGURATIONS
    )
    if len(complete) != len(grouped) or len(rows) != sum(map(len, grouped.values())):
        unmeasured.add(f"ASSESSMENT_REPETITIONS_{split.upper()}")
    metrics: dict[Configuration, HostedPlanningMetrics] = {
        name: summarize_hosted_runs(runs) for name, runs in grouped.items()
    }
    for group in metrics.values():
        if group.deterministic_failed:
            failed.add("ASSESSMENT_DETERMINISTIC")
        if (
            group.deterministic_passed != group.runs
            or group.semantic_samples != group.runs
            or group.latency_samples != group.runs
            or group.cost_samples != group.runs
            or group.usage_samples != group.runs
        ):
            unmeasured.add("ASSESSMENT_MEASUREMENTS")
    if calibrated and metrics["candidate"].semantic_failed:
        failed.add("ASSESSMENT_SEMANTIC")
    if split == "holdout" and policy is not None and "candidate" in complete:
        _check_provider_limits(metrics["candidate"], policy, "ASSESSMENT", failed)
    return metrics


def _check_provider_limits(
    metrics: HostedPlanningMetrics, policy: HostedPromotionPolicy, prefix: str, failed: set[str]
) -> None:
    if (
        metrics.latency_samples == metrics.runs
        and metrics.latency_ms_p95 is not None
        and metrics.latency_ms_p95 > policy.max_p95_latency_ms
    ):
        failed.add(f"{prefix}_P95_LATENCY")
    if (
        metrics.cost_samples == metrics.runs
        and metrics.provider_cost_usd_p95 is not None
        and metrics.provider_cost_usd_p95 > policy.max_p95_cost_usd
    ):
        failed.add(f"{prefix}_P95_COST")


def _holdout_checks(
    metrics: Mapping[Configuration, HostedPlanningMetrics],
    complete: Set[Configuration],
    policy: HostedPromotionPolicy,
    *,
    calibrated: bool,
    failed: set[str],
    unmeasured: set[str],
) -> None:
    candidate, baseline = metrics["candidate"], metrics["baseline"]
    if "candidate" in complete:
        _check_provider_limits(candidate, policy, "HOSTED", failed)

    if not (
        calibrated
        and {"baseline", "candidate"} <= complete
        and all(
            group.semantic_samples == group.runs and group.rated_items
            for group in (baseline, candidate)
        )
    ):
        unmeasured.add("HOSTED_OVERPLANNING")
        return
    for candidate_count, baseline_count, check in (
        (candidate.unnecessary_items, baseline.unnecessary_items, "UNNECESSARY_WORK_REGRESSION"),
        (
            candidate.overdecomposed_items,
            baseline.overdecomposed_items,
            "OVERDECOMPOSITION_REGRESSION",
        ),
    ):
        if candidate_count * baseline.rated_items > baseline_count * candidate.rated_items:
            failed.add(check)


def evaluate_hosted_promotion(
    evidence: HostedPlanningEvidence | None,
    *,
    fixture_digest: str,
    development_case_ids: Set[str],
    holdout_case_ids: Set[str],
    policy: HostedPromotionPolicy | None = None,
    calibration_expected: Mapping[str, Status] | None = None,
    coverage_case_ids: Set[str] = frozenset(),
    preservation_case_ids: Set[str] = frozenset(),
    assessment_case_ids: Mapping[Split, Set[str]] | None = None,
) -> HostedPromotionResult:
    """Use trusted fixture and policy inputs to grade a hosted comparison artifact."""
    if evidence is None:
        return HostedPromotionResult(unmeasured_checks=("HOSTED_EVIDENCE",))
    if evidence.fixture_digest != fixture_digest or development_case_ids & holdout_case_ids:
        return HostedPromotionResult(unmeasured_checks=("HOSTED_FIXTURE_DIGEST",))
    if policy and (evidence.model_ref, evidence.route) != (policy.model_ref, policy.route):
        return HostedPromotionResult(unmeasured_checks=("HOSTED_CONFIGURATION",))

    failed: set[str] = set()
    unmeasured: set[str] = set()
    frozen = (
        policy if policy and evidence.policy_digest == promotion_policy_digest(policy) else None
    )
    if frozen is None:
        unmeasured.add("HOSTED_POLICY")
    calibrated = (
        policy is not None
        and evidence.reviewer_id == policy.reviewer_id
        and calibration_expected is not None
        and set(calibration_expected.values()) == {"PASS", "FAIL"}
        and evidence.calibration == calibration_expected
    )
    if not calibrated:
        unmeasured.add("CALIBRATED_SEMANTIC_AND_OVERPLANNING_THRESHOLDS")

    repetitions = policy.repetitions if policy else MIN_REPETITIONS
    matrix: tuple[tuple[Split, tuple[HostedPlanningRun, ...], Set[str]], ...] = (
        ("development", evidence.development, development_case_ids),
        ("holdout", evidence.holdout if frozen else (), holdout_case_ids),
    )
    summaries: dict[Split, dict[Configuration, HostedPlanningMetrics]] = {}
    assessment_metrics: dict[Split, dict[Configuration, HostedPlanningMetrics]] = {}
    split_statuses: dict[Split, Status] = {}
    for split, rows, case_ids in matrix:
        missing: set[str] = set()
        violations: set[str] = set()
        matching_model_rows = tuple(
            row
            for row in rows
            if set(row.model_refs) == {evidence.model_ref}
            or (not row.model_refs and _deterministic_status(row) != "PASS")
        )
        if len(matching_model_rows) != len(rows):
            missing.add("HOSTED_RUN_MODEL_IDENTITY")
        grouped, complete = _group_hosted_runs(matching_model_rows, case_ids, repetitions)
        if len(complete) != len(CONFIGURATIONS) or len(rows) != sum(map(len, grouped.values())):
            missing.add(f"HOSTED_REPETITIONS_{split.upper()}")
        metrics: dict[Configuration, HostedPlanningMetrics] = {
            name: summarize_hosted_runs(runs) for name, runs in grouped.items()
        }
        summaries[split] = metrics
        if any(not _deterministic_measured(row) for runs in grouped.values() for row in runs):
            missing.add("HOSTED_DETERMINISTIC")
        if any(
            _deterministic_status(row) == "PASS"
            and (
                (row.case_id in coverage_case_ids and row.required_deliverable_coverage is None)
                or (row.case_id in preservation_case_ids and row.unaffected_preservation is None)
            )
            for row in grouped["candidate"]
        ):
            missing.add("HOSTED_CANDIDATE_COVERAGE_AND_PRESERVATION")
        if metrics["candidate"].deterministic_failed:
            violations.add("CANDIDATE_DETERMINISTIC")
        if calibrated and metrics["candidate"].semantic_failed:
            violations.add("CANDIDATE_SEMANTIC")
        if any(group.semantic_samples != group.runs for group in metrics.values()):
            missing.add("HOSTED_SEMANTIC")
        if any(group.latency_samples != group.runs for group in metrics.values()):
            missing.add("HOSTED_LATENCY")
        if any(
            group.usage_samples != group.runs or group.cost_samples != group.runs
            for group in metrics.values()
        ):
            missing.add("HOSTED_INPUT_OUTPUT_TOKENS_AND_COST")
        if split == "holdout" and frozen:
            _holdout_checks(
                metrics,
                complete,
                frozen,
                calibrated=calibrated,
                failed=violations,
                unmeasured=missing,
            )
        if assessment_case_ids is not None:
            assessment_metrics[split] = _assessment_checks(
                evidence.assessments.get(split, ()) if split == "development" or frozen else (),
                assessment_case_ids[split],
                repetitions,
                evidence.model_ref,
                split,
                calibrated=calibrated,
                policy=frozen,
                failed=violations,
                unmeasured=missing,
            )
        split_statuses[split] = (
            "FAIL" if violations else "NOT_RUN" if missing or not calibrated else "PASS"
        )
        failed.update(violations)
        unmeasured.update(missing)

    return HostedPromotionResult(
        status="FAIL" if failed else "NOT_RUN" if unmeasured else "PASS",
        development_status=split_statuses["development"],
        holdout_status=split_statuses["holdout"],
        failed_checks=tuple(sorted(failed)),
        unmeasured_checks=tuple(sorted(unmeasured)),
        metrics=summaries,
        assessment_metrics=assessment_metrics,
    )
