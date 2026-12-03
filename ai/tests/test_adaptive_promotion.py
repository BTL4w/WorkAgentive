"""Promotion requires matched measurements from every hosted configuration."""

import pytest
from pydantic import ValidationError

from work_management_ai.evaluation.adaptive_promotion import (
    Configuration,
    HostedPlanningEvidence,
    HostedPlanningRun,
    HostedPromotionPolicy,
    HostedPromotionResult,
    SemanticPlanningRating,
    Status,
    evaluate_hosted_promotion,
    promotion_policy_digest,
)

FIXTURE_DIGEST = "a" * 64
CALIBRATION: dict[str, Status] = {"an-actionable-plan": "PASS", "invented-commitment": "FAIL"}
CONFIGURATIONS: tuple[Configuration, ...] = (
    "baseline",
    "candidate",
    "without_construct",
    "without_maintain",
    "without_evaluate",
)
POLICY = HostedPromotionPolicy(
    model_ref="provider:planning-model",
    route="configured-route",
    reviewer_id="independent-reviewer:rubric-v1",
    max_p95_latency_ms=150,
    max_p95_cost_usd=0.004,
)


def _runs(case_id: str) -> tuple[HostedPlanningRun, ...]:
    return tuple(
        HostedPlanningRun(
            configuration=configuration,
            case_id=case_id,
            repetition=repetition,
            deterministic_status="PASS",
            semantic=SemanticPlanningRating(
                status="PASS" if configuration in {"baseline", "candidate"} else "FAIL",
                rated_items=4,
                unnecessary_items=1,
                overdecomposed_items=1,
            ),
            latency_ms=100 + 10 * repetition,
            model_calls=1,
            input_tokens=20,
            output_tokens=10,
            provider_cost_usd=0.002,
            model_refs=(POLICY.model_ref,),
        )
        for configuration in CONFIGURATIONS
        for repetition in range(1, 4)
    )


@pytest.fixture
def measured() -> HostedPlanningEvidence:
    return HostedPlanningEvidence(
        fixture_digest=FIXTURE_DIGEST,
        policy_digest=promotion_policy_digest(POLICY),
        model_ref=POLICY.model_ref,
        route=POLICY.route,
        reviewer_id=POLICY.reviewer_id,
        calibration=CALIBRATION,
        development=_runs("development-en"),
        holdout=_runs("holdout-vi"),
    )


def _evaluate(
    evidence: HostedPlanningEvidence | None,
    *,
    policy: HostedPromotionPolicy | None = POLICY,
    calibration_expected: dict[str, Status] | None = CALIBRATION,
) -> HostedPromotionResult:
    return evaluate_hosted_promotion(
        evidence,
        fixture_digest=FIXTURE_DIGEST,
        development_case_ids={"development-en"},
        holdout_case_ids={"holdout-vi"},
        policy=policy,
        calibration_expected=calibration_expected,
    )


def test_measured_evidence_passes_with_comparative_ablation_results(
    measured: HostedPlanningEvidence,
) -> None:
    restored = HostedPlanningEvidence.model_validate_json(measured.model_dump_json())
    result = _evaluate(restored)
    assert result.status == "PASS"
    assert result.failed_checks == result.unmeasured_checks == ()
    candidate = result.metrics["holdout"]["candidate"]
    assert candidate.latency_ms_p50 == 120
    assert candidate.latency_ms_p95 == 130
    assert candidate.provider_cost_usd_p95 == 0.002
    assert candidate.input_tokens == 60
    assert candidate.unnecessary_work_rate == 0.25
    assert result.metrics["holdout"]["without_evaluate"].semantic_failed == 3


def test_plan_graph_runs_do_not_satisfy_assessment_ablation(
    measured: HostedPlanningEvidence,
) -> None:
    result = evaluate_hosted_promotion(
        measured,
        fixture_digest=FIXTURE_DIGEST,
        development_case_ids={"development-en"},
        holdout_case_ids={"holdout-vi"},
        policy=POLICY,
        calibration_expected=CALIBRATION,
        assessment_case_ids={"development": {"assessment-en"}, "holdout": {"assessment-vi"}},
    )

    assert result.status == "NOT_RUN"
    assert "ASSESSMENT_REPETITIONS_HOLDOUT" in result.unmeasured_checks


@pytest.mark.parametrize(
    ("replacement", "expected", "checks"),
    [
        ({}, "PASS", ()),
        ({"latency_ms": 200.0}, "FAIL", ("ASSESSMENT_P95_LATENCY",)),
        ({"provider_cost_usd": 0.01}, "FAIL", ("ASSESSMENT_P95_COST",)),
    ],
)
def test_holdout_assessment_is_subject_to_frozen_limits(
    measured: HostedPlanningEvidence,
    replacement: dict[str, object],
    expected: str,
    checks: tuple[str, ...],
) -> None:
    assessments = {
        split: tuple(
            row.model_copy(
                update={
                    "case_id": case_id,
                    **(
                        replacement
                        if split == "holdout" and row.configuration == "candidate"
                        else {}
                    ),
                }
            )
            for row in rows
            if row.configuration in {"candidate", "without_evaluate"}
        )
        for split, rows, case_id in (
            ("development", measured.development, "assessment-en"),
            ("holdout", measured.holdout, "assessment-vi"),
        )
    }
    result = evaluate_hosted_promotion(
        measured.model_copy(update={"assessments": assessments}),
        fixture_digest=FIXTURE_DIGEST,
        development_case_ids={"development-en"},
        holdout_case_ids={"holdout-vi"},
        policy=POLICY,
        calibration_expected=CALIBRATION,
        assessment_case_ids={"development": {"assessment-en"}, "holdout": {"assessment-vi"}},
    )

    assert result.status == expected
    assert result.failed_checks == checks


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({}, "PASS"),
        ({"reviewed_runs": 1}, "NOT_RUN"),
        ({"hard_gate_violations": 1}, "FAIL"),
        ({"semantic_failures": 1}, "FAIL"),
        ({"latency_ms_p95": 200.0}, "FAIL"),
        ({"provider_cost_usd_p95": None}, "NOT_RUN"),
    ],
)
def test_production_promotion_uses_reviewed_observations_and_frozen_limits(
    change: dict[str, object], expected: str
) -> None:
    from work_management_ai.evaluation.adaptive_promotion import (
        ProductionPlanningEvidence,
        evaluate_production_promotion,
    )

    sample = {
        "runs": 3,
        "reviewed_runs": 3,
        "hard_gate_violations": 0,
        "semantic_failures": 0,
        "latency_ms_p95": 125.0,
        "provider_cost_usd_p95": 0.003,
    }
    evidence = ProductionPlanningEvidence.model_validate(
        {
            "source_ref": "production-review:123",
            "runner_digest": FIXTURE_DIGEST,
            "policy_digest": promotion_policy_digest(POLICY),
            "by_locale": {"en": sample, "vi": {**sample, **change}},
        }
    )

    assert evaluate_production_promotion(evidence, POLICY, runner_digest=FIXTURE_DIGEST) == expected
    assert evaluate_production_promotion(evidence, POLICY, runner_digest="b" * 64) == "NOT_RUN"


@pytest.mark.parametrize("metric", ["required_deliverable_coverage", "unaffected_preservation"])
def test_numeric_invariant_cannot_conflict_with_pass(
    measured: HostedPlanningEvidence, metric: str
) -> None:
    holdout = tuple(
        row.model_copy(update={metric: 0.5}) if row.configuration == "candidate" else row
        for row in measured.holdout
    )
    result = _evaluate(measured.model_copy(update={"holdout": holdout}))
    assert result.status == "FAIL"
    assert "CANDIDATE_DETERMINISTIC" in result.failed_checks


def test_rows_from_another_model_cannot_pass(measured: HostedPlanningEvidence) -> None:
    rows = tuple(
        row.model_copy(update={"model_refs": ("provider:other",)}) for row in measured.holdout
    )
    result = _evaluate(measured.model_copy(update={"holdout": rows}))
    assert result.status == "NOT_RUN"
    assert "HOSTED_RUN_MODEL_IDENTITY" in result.unmeasured_checks


@pytest.mark.parametrize("change", ["missing", "duplicate", "substitute", "extra", "repetition"])
def test_holdout_matrix_requires_each_unique_expected_run(
    measured: HostedPlanningEvidence, change: str
) -> None:
    first, second, *rest = measured.holdout
    holdout = {
        "missing": (second, *rest),
        "duplicate": (second, second, *rest),
        "substitute": (first.model_copy(update={"case_id": "development-en"}), second, *rest),
        "extra": (*measured.holdout, first),
        "repetition": (first.model_copy(update={"repetition": 4}), second, *rest),
    }[change]
    result = _evaluate(measured.model_copy(update={"holdout": holdout}))
    assert result.status == "NOT_RUN"
    assert "HOSTED_REPETITIONS_HOLDOUT" in result.unmeasured_checks


def test_measured_development_failure_takes_precedence_over_unfinished_evidence(
    measured: HostedPlanningEvidence,
) -> None:
    failed_run = HostedPlanningRun(
        configuration="candidate",
        case_id="development-en",
        repetition=1,
        deterministic_status="FAIL",
        failed_checks=("UNAFFECTED_ITEMS",),
    )
    pilot = measured.model_copy(
        update={"policy_digest": None, "development": (failed_run,), "holdout": ()}
    )
    result = _evaluate(pilot, policy=None)
    assert result.status == "FAIL"
    assert "CANDIDATE_DETERMINISTIC" in result.failed_checks
    assert "HOSTED_REPETITIONS_HOLDOUT" in result.unmeasured_checks


def test_unknown_usage_on_any_configuration_blocks_promotion(
    measured: HostedPlanningEvidence,
) -> None:
    *rest, row = measured.holdout
    evidence = measured.model_copy(
        update={"holdout": (*rest, row.model_copy(update={"provider_cost_usd": None}))}
    )
    result = _evaluate(evidence)
    assert result.status == "NOT_RUN"
    assert "HOSTED_INPUT_OUTPUT_TOKENS_AND_COST" in result.unmeasured_checks


@pytest.mark.parametrize(
    ("replacement", "check"),
    [
        ({"fixture_digest": "b" * 64}, "HOSTED_FIXTURE_DIGEST"),
        ({"route": "substituted-route"}, "HOSTED_CONFIGURATION"),
        ({"policy_digest": "b" * 64}, "HOSTED_POLICY"),
        ({"reviewer_id": "another-reviewer"}, "CALIBRATED_SEMANTIC_AND_OVERPLANNING_THRESHOLDS"),
        (
            {"calibration": {"an-actionable-plan": "PASS", "invented-commitment": "PASS"}},
            "CALIBRATED_SEMANTIC_AND_OVERPLANNING_THRESHOLDS",
        ),
    ],
)
def test_fixture_policy_route_and_independent_calibration_must_match(
    measured: HostedPlanningEvidence, replacement: dict[str, object], check: str
) -> None:
    result = _evaluate(measured.model_copy(update=replacement))
    assert result.status == "NOT_RUN"
    assert check in result.unmeasured_checks


def test_holdout_evidence_cannot_use_thresholds_set_after_the_run(
    measured: HostedPlanningEvidence,
) -> None:
    replacement = POLICY.model_copy(update={"max_p95_latency_ms": 151.0})
    result = _evaluate(measured, policy=replacement)
    assert result.status == "NOT_RUN"
    assert "HOSTED_POLICY" in result.unmeasured_checks


def test_unknown_hosted_evidence_and_unlabeled_calibration_cannot_pass(
    measured: HostedPlanningEvidence,
) -> None:
    assert _evaluate(None).status == "NOT_RUN"
    assert _evaluate(measured, calibration_expected=None).status == "NOT_RUN"


def test_holdout_readiness_checks_calibration_and_all_development_measurements(
    measured: HostedPlanningEvidence,
) -> None:
    development = measured.model_copy(update={"holdout": ()})
    assert _evaluate(development).development_status == "PASS"
    assert _evaluate(development).holdout_status == "NOT_RUN"
    assert _evaluate(development, calibration_expected=None).development_status == "NOT_RUN"

    *rest, row = development.development
    incomplete = development.model_copy(
        update={"development": (*rest, row.model_copy(update={"input_tokens": None}))}
    )
    assert _evaluate(incomplete).development_status == "NOT_RUN"


def test_unavailable_provider_run_remains_unmeasured(measured: HostedPlanningEvidence) -> None:
    unmeasured_run = HostedPlanningRun(
        configuration="candidate",
        case_id="development-en",
        repetition=1,
        deterministic_status="NOT_RUN",
        execution_error="ProviderUnavailable",
    )
    pilot = measured.model_copy(
        update={"policy_digest": None, "development": (unmeasured_run,), "holdout": ()}
    )
    result = _evaluate(pilot, policy=None)
    assert result.status == "NOT_RUN"
    assert "HOSTED_DETERMINISTIC" in result.unmeasured_checks


def test_progressive_baseline_outline_limitation_keeps_comparison_available(
    measured: HostedPlanningEvidence,
) -> None:
    baseline, *rest = measured.holdout
    missing_outline = baseline.model_copy(
        update={"deterministic_status": "NOT_RUN", "unmeasured_checks": ("OUTLINE_ONLY",)}
    )
    evidence = measured.model_copy(update={"holdout": (missing_outline, *rest)})
    assert _evaluate(evidence).status == "PASS"

    missing_integrity = missing_outline.model_copy(update={"unmeasured_checks": ("GATE",)})
    unmeasured = measured.model_copy(update={"holdout": (missing_integrity, *rest)})
    assert _evaluate(unmeasured).status == "NOT_RUN"


@pytest.mark.parametrize(
    ("replacement", "check"),
    [
        ({"latency_ms": 151.0}, "HOSTED_P95_LATENCY"),
        ({"provider_cost_usd": 0.005}, "HOSTED_P95_COST"),
        (
            {
                "semantic": SemanticPlanningRating(
                    status="FAIL", rated_items=4, unnecessary_items=1, overdecomposed_items=1
                )
            },
            "CANDIDATE_SEMANTIC",
        ),
        (
            {
                "semantic": SemanticPlanningRating(
                    status="PASS", rated_items=4, unnecessary_items=2, overdecomposed_items=1
                )
            },
            "UNNECESSARY_WORK_REGRESSION",
        ),
        (
            {
                "semantic": SemanticPlanningRating(
                    status="PASS", rated_items=4, unnecessary_items=1, overdecomposed_items=2
                )
            },
            "OVERDECOMPOSITION_REGRESSION",
        ),
    ],
)
def test_measured_holdout_thresholds_fail_independently(
    measured: HostedPlanningEvidence, replacement: dict[str, object], check: str
) -> None:
    holdout = tuple(
        row.model_copy(update=replacement)
        if row.configuration == "candidate" and row.repetition == 3
        else row
        for row in measured.holdout
    )
    result = _evaluate(measured.model_copy(update={"holdout": holdout}))
    assert result.status == "FAIL"
    assert check in result.failed_checks


@pytest.mark.parametrize("replacement", [{"latency_ms": float("inf")}, {"input_tokens": True}])
def test_invalid_numeric_measurements_cannot_load(
    measured: HostedPlanningEvidence, replacement: dict[str, object]
) -> None:
    with pytest.raises(ValidationError):
        HostedPlanningRun.model_validate({**measured.holdout[0].model_dump(), **replacement})


def test_diagnostics_and_calibration_details_round_trip_without_bypassing_gates(
    measured: HostedPlanningEvidence,
) -> None:
    from work_management_ai.evaluation.adaptive_promotion import (
        CalibrationCaseEvidence,
        CalibrationSampleEvidence,
        SemanticReviewDiagnostics,
    )

    not_run_rating = SemanticPlanningRating(
        status="NOT_RUN",
        not_run_reasons=("UNGROUNDED_PLAN_QUOTE",),
        diagnostics=SemanticReviewDiagnostics(
            observed_work_item_ids=("task-1",),
            completeness=False,
            failed_dimensions=("completeness",),
            ungrounded_plan_quotes=("invented",),
        ),
    )
    first, *rest = measured.development
    updated = measured.model_copy(
        update={
            "development": (
                first.model_copy(
                    update={
                        "semantic": not_run_rating,
                        "review_snapshot": {"draft": {"objective": {"value": "Launch portal"}}},
                    }
                ),
                *rest,
            ),
            "calibration_details": {
                "an-actionable-plan": CalibrationCaseEvidence(
                    status="PASS",
                    expected="PASS",
                    aggregation_reason="UNANIMOUS_VERDICT",
                    samples=(
                        CalibrationSampleEvidence(repetition=1, verdict="PASS"),
                        CalibrationSampleEvidence(repetition=2, verdict="PASS"),
                    ),
                )
            },
        }
    )
    restored = HostedPlanningEvidence.model_validate_json(updated.model_dump_json())
    result = _evaluate(restored)

    assert restored.development[0].semantic is not None
    assert restored.development[0].semantic.not_run_reasons == ("UNGROUNDED_PLAN_QUOTE",)
    assert restored.development[0].review_snapshot == {
        "draft": {"objective": {"value": "Launch portal"}}
    }
    assert restored.calibration_details["an-actionable-plan"].aggregation_reason == (
        "UNANIMOUS_VERDICT"
    )
    # NOT_RUN semantic rating with raw diagnostics.failed_dimensions remains unmeasured, never PASS.
    assert result.development_status == "NOT_RUN"
    assert "HOSTED_SEMANTIC" in result.unmeasured_checks
