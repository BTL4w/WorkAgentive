"""Test the isolated semantic review against actual synthetic brief and plan data."""

import json
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from pydantic import BaseModel

from work_management_ai.model_gateway.contracts import (
    StructuredModelRequest,
    StructuredModelResponse,
)
from work_management_ai.model_gateway.errors import ModelInvalidOutputError, ModelRateLimitError
from work_management_ai.model_gateway.mock import MockModelGateway


def test_production_artifact_matches_the_local_runtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from work_management_ai.evaluation import adaptive_hosted
    from work_management_ai.evaluation.adaptive_promotion import (
        HostedPromotionPolicy,
        promotion_policy_digest,
    )

    policy = HostedPromotionPolicy(
        model_ref="mock:planning",
        route="fixture",
        reviewer_id="fixture-reviewer",
        max_p95_latency_ms=500,
        max_p95_cost_usd=0.01,
    )
    policy_path = tmp_path / "policy.json"
    evidence_path = tmp_path / "production-fixture.json"
    policy_path.write_text(policy.model_dump_json())
    sample = {
        "runs": 3,
        "reviewed_runs": 3,
        "hard_gate_violations": 0,
        "semantic_failures": 0,
        "latency_ms_p95": 480.0,
        "provider_cost_usd_p95": 0.002,
    }
    artifact = {
        "source_ref": "fixture:production-summary",
        "runner_digest": adaptive_hosted.production_runner_digest(),
        "policy_digest": promotion_policy_digest(policy),
        "by_locale": {"vi": sample, "en": sample},
    }
    monkeypatch.setenv("ADAPTIVE_PLANNING_PROMOTION_POLICY", str(policy_path))
    monkeypatch.setenv("ADAPTIVE_PLANNING_PRODUCTION_EVIDENCE", str(evidence_path))
    assert adaptive_hosted.read_production_promotion() == "NOT_RUN"

    evidence_path.write_text(json.dumps(artifact))
    assert adaptive_hosted.read_production_promotion() == "PASS"

    artifact["runner_digest"] = adaptive_hosted.runner_digest()
    evidence_path.write_text(json.dumps(artifact))
    assert adaptive_hosted.read_production_promotion() == "NOT_RUN"


def test_development_runner_honors_frozen_repetitions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from work_management_ai.evaluation import adaptive_hosted
    from work_management_ai.evaluation.adaptive_promotion import (
        HostedPlanningEvidence,
        HostedPromotionPolicy,
        promotion_policy_digest,
    )

    model = "mock:hosted-evaluation"
    policy = HostedPromotionPolicy(
        model_ref=model,
        route="configured",
        reviewer_id=adaptive_hosted.reviewer_id(model),
        repetitions=4,
        max_p95_latency_ms=1000,
        max_p95_cost_usd=0.01,
    )
    policy_path, evidence_path = tmp_path / "policy.json", tmp_path / "development.json"
    policy_path.write_text(policy.model_dump_json())
    gateway = MockModelGateway(fixtures={})
    graph = AsyncMock(return_value=())
    assessment = AsyncMock(return_value=())
    monkeypatch.setattr(
        adaptive_hosted, "_configured_gateway", lambda: (gateway, model, "configured")
    )
    monkeypatch.setattr(adaptive_hosted, "benchmark", graph)
    monkeypatch.setattr(adaptive_hosted, "benchmark_assessments", assessment)
    monkeypatch.setattr(adaptive_hosted, "calibrate_reviewer", AsyncMock(return_value={}))
    monkeypatch.setenv("RUN_ADAPTIVE_PLANNING_HOSTED_EVALUATION", "1")
    monkeypatch.setattr(
        sys,
        "argv",
        ["adaptive_hosted", "--output", str(evidence_path), "--policy", str(policy_path)],
    )

    adaptive_hosted.main()

    assert graph.await_args is not None and graph.await_args.kwargs["repetitions"] == 4
    assert assessment.await_args is not None and assessment.await_args.kwargs["repetitions"] == 4
    assert graph.await_args.args[0].force_json_object is True
    assert assessment.await_args.args[0].force_json_object is False
    assert HostedPlanningEvidence.model_validate_json(
        evidence_path.read_bytes()
    ).policy_digest == promotion_policy_digest(policy)


@pytest.mark.asyncio
@pytest.mark.parametrize("finds_extra_work", [True, False])
async def test_reviewer_calibration_checks_identified_planning_waste(
    finds_extra_work: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    from work_management_ai.evaluation import adaptive_hosted

    cases = tuple(
        case
        for case in adaptive_hosted._CALIBRATION  # pyright: ignore[reportPrivateUsage]
        if case[0] in {"en-out-of-scope-work", "vi-overdecomposed-work"}
    )
    assert len(cases) == 2
    monkeypatch.setattr(adaptive_hosted, "_CALIBRATION", cases)
    monkeypatch.setattr(adaptive_hosted, "ASSESSMENT_CALIBRATION", ())
    decisions = {
        "goal_alignment": True,
        "completeness": True,
        "actionability": True,
        "feasibility": True,
        "grounding": True,
        "stability": True,
    }
    gateway = MockModelGateway(
        fixtures={
            "planning.hosted.en.review": {
                **decisions,
                "unnecessary_item_ids": ["export"] if finds_extra_work else [],
                "overdecomposed_item_ids": [],
            },
            "planning.hosted.vi.review": {
                **decisions,
                "unnecessary_item_ids": [],
                "overdecomposed_item_ids": ["rename-letter"] if finds_extra_work else [],
            },
        }
    )

    ratings = await adaptive_hosted.calibrate_reviewer(gateway, repetitions=1)

    assert ratings["en-out-of-scope-work"] == ("PASS" if finds_extra_work else "NOT_RUN")
    assert ratings["vi-overdecomposed-work"] == ("PASS" if finds_extra_work else "NOT_RUN")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("locale", "text", "focused"),
    [
        ("en", "What should the project produce?", True),
        ("en", "Who will attend the goal-setting meeting?", False),
        ("vi", "Bạn muốn dự án tạo ra sản phẩm gì?", True),
        ("vi", "Ai sẽ tham gia buổi họp bàn mục tiêu?", False),
    ],
)
async def test_hosted_question_focus_is_measured_by_meaning(
    locale: str, text: str, focused: bool
) -> None:
    from work_management_ai.evaluation.adaptive_hosted import run_hosted_case
    from work_management_ai.evaluation.adaptive_planning import load_adaptive_cases

    case = next(c for c in load_adaptive_cases() if c.case_id == f"missing-goal-{locale}")
    gateway = MockModelGateway(
        fixtures={
            f"planning.adaptive.{locale}.create": {
                "question": {
                    "id": "goal",
                    "purpose": "GOAL",
                    "blocking": True,
                    "text": text,
                }
            }
        }
    )
    judge = MockModelGateway(
        fixtures={
            f"planning.hosted.{locale}.question_review": {
                "brief_has_concrete_goal": False,
                "asks_for_goal": focused,
            }
        }
    )

    row = await run_hosted_case(gateway, judge, case, "candidate", 1)

    assert row.deterministic_status == "PASS"
    assert row.question_keyword_match is not focused
    assert row.question_text == text
    assert row.semantic is not None and row.semantic.status == ("PASS" if focused else "FAIL")


@pytest.mark.asyncio
async def test_hosted_assessment_preserves_schema_transport_and_records_gateway_diagnostics() -> (
    None
):
    from work_management_ai.evaluation.adaptive_assessment import ASSESSMENT_CASES
    from work_management_ai.evaluation.adaptive_hosted import (
        _HostedGateway,  # pyright: ignore[reportPrivateUsage]
        run_hosted_assessment,
    )

    class FailingAssessmentGateway(MockModelGateway):
        async def generate_structured[T: BaseModel](
            self, request: StructuredModelRequest[T]
        ) -> StructuredModelResponse[T]:
            assert not request.prefer_json_object
            if request.invocation_key.endswith(".assess_plan"):
                raise ModelInvalidOutputError(
                    "do not record exception text", schema_issues=(("?", "extra_forbidden"),)
                )
            return await super().generate_structured(request)

    provider = FailingAssessmentGateway(
        fixtures={
            "planning_agent.en.adaptive_goal_intake": {
                "operation": "EXPLAIN",
                "assess": True,
            }
        }
    )
    row = await run_hosted_assessment(
        _HostedGateway(provider),
        MockModelGateway(fixtures={}),
        ASSESSMENT_CASES[0],
        "candidate",
        1,
    )

    assert row.deterministic_status == "NOT_RUN"
    assert row.execution_error == "PLANNING_GOAL_MODEL_FAILED"
    (failure,) = row.model_failures
    assert failure.invocation_key == "planning_agent.en.assess_plan"
    assert failure.error_type == "ModelInvalidOutputError"
    assert failure.schema_issues == (("?", "extra_forbidden"),)
    assert "do not record exception text" not in row.model_dump_json()


@pytest.mark.asyncio
async def test_hosted_planning_requires_a_blocking_goal_question() -> None:
    from work_management_ai.evaluation.adaptive_hosted import run_hosted_case
    from work_management_ai.evaluation.adaptive_planning import load_adaptive_cases

    case = next(c for c in load_adaptive_cases() if c.case_id == "missing-goal-en")
    gateway = MockModelGateway(
        fixtures={
            "planning.adaptive.en.create": {
                "question": {
                    "id": "topic",
                    "purpose": "DECISIVE",
                    "blocking": True,
                    "text": "What project outcome should the plan help you achieve?",
                }
            }
        }
    )

    row = await run_hosted_case(gateway, MockModelGateway(fixtures={}), case, "candidate", 1)

    assert row.deterministic_status == "FAIL"
    assert "EXECUTION" in row.failed_checks
    assert row.question_text is None


@pytest.mark.asyncio
@pytest.mark.parametrize("quote_is_real", [True, False])
async def test_hosted_completeness_records_evidence_for_missing_requirements(
    quote_is_real: bool,
) -> None:
    from work_management_ai.evaluation.adaptive_hosted import review_plan

    brief = "Reject a submission with no email and confirm a successful submission."
    criterion = "A valid submission shows a confirmation."
    finding = {
        "brief_quote": "Reject a submission with no email",
        "missing_evidence": "No missing-email rejection criterion.",
        "plan_quote": criterion,
    }
    response = {
        "goal_alignment": True,
        "completeness": False,
        "actionability": True,
        "feasibility": True,
        "grounding": True,
        "stability": True,
        "unnecessary_item_ids": [],
        "overdecomposed_item_ids": [],
        "missing_requirements": [
            finding if quote_is_real else {**finding, "plan_quote": "invented"}
        ],
    }
    snapshot: dict[str, object] = {
        "draft": {"deliverables": [{"acceptance_criteria": [{"statement": criterion}]}]}
    }
    gateway = MockModelGateway(fixtures={"planning.hosted.en.review": response})

    rating = await review_plan(gateway, "en", (brief,), snapshot)

    assert rating.status == ("FAIL" if quote_is_real else "NOT_RUN")
    assert rating.model_dump(mode="json")["missing_requirements"] == (
        [finding] if quote_is_real else []
    )


@pytest.mark.asyncio
async def test_provider_outage_does_not_become_zero_deliverable_coverage() -> None:
    from work_management_ai.evaluation.adaptive_hosted import run_hosted_case
    from work_management_ai.evaluation.adaptive_planning import load_adaptive_cases
    from work_management_ai.evaluation.adaptive_promotion import summarize_hosted_runs

    class ThrottledGateway(MockModelGateway):
        async def generate_structured[T: BaseModel](
            self, request: StructuredModelRequest[T]
        ) -> StructuredModelResponse[T]:
            raise ModelRateLimitError("test provider throttled")

    case = next(case for case in load_adaptive_cases() if case.case_id == "small-brief-en")
    row = await run_hosted_case(
        ThrottledGateway(fixtures={}), MockModelGateway(fixtures={}), case, "candidate", 1
    )

    assert row.deterministic_status == "NOT_RUN"
    assert row.required_deliverable_coverage is None
    assert summarize_hosted_runs((row,)).deterministic_failed == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("always_limited", [False, True])
async def test_hosted_rate_limit_is_retried_once_within_the_call_budget(
    always_limited: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio

    from work_management_ai.evaluation.adaptive_hosted import (
        _HostedGateway,  # pyright: ignore[reportPrivateUsage]
    )

    class Answer(BaseModel):
        answer: str

    class ThrottledGateway(MockModelGateway):
        attempts = 0

        async def generate_structured[T: BaseModel](
            self, request: StructuredModelRequest[T]
        ) -> StructuredModelResponse[T]:
            self.attempts += 1
            if self.attempts == 1 or always_limited:
                raise ModelRateLimitError("test provider throttled")
            assert request.prefer_json_object
            return await super().generate_structured(request)

    delays: list[float] = []

    async def sleep(delay: float) -> None:
        delays.append(delay)

    monkeypatch.setattr(asyncio, "sleep", sleep)
    provider = ThrottledGateway(fixtures={"example": {"answer": "ok"}})
    gateway = _HostedGateway(provider, force_json_object=True)
    request = StructuredModelRequest(
        invocation_key="example",
        output_schema=Answer,
        messages=(),
        timeout_seconds=10,
    )
    if always_limited:
        with pytest.raises(ModelRateLimitError):
            await gateway.generate_structured(request)
    else:
        assert (await gateway.generate_structured(request)).parsed.answer == "ok"

    assert provider.attempts == 2
    assert delays == [2]


@pytest.mark.asyncio
async def test_assessment_review_does_not_credit_evidence_from_the_reference_snapshot() -> None:
    from work_management_ai.evaluation.adaptive_assessment import ASSESSMENT_CASES
    from work_management_ai.evaluation.adaptive_hosted import review_assessment

    case = ASSESSMENT_CASES[0]
    gateway = MockModelGateway(
        fixtures={
            "planning.hosted.en.assessment_review": {
                "required_gap": True,
                "evidence": True,
                "next_step": True,
                "grounding": True,
                "required_gap_quote": "The pilot is still outlined.",
                "evidence_quote": case.criterion,
                "next_step_quote": "Defer sign-off until the results are available.",
            },
        }
    )

    rating = await review_assessment(gateway, case, "The course will be ready to launch soon.")

    assert rating.status == "FAIL"
    assert set(rating.failed_dimensions) == {"required_gap", "evidence", "next_step"}


@pytest.mark.asyncio
@pytest.mark.parametrize("skilled", [True, False])
async def test_hosted_assessment_measures_the_specialist_with_and_without_evaluate_skill(
    skilled: bool,
) -> None:
    from work_management_ai.evaluation.adaptive_assessment import ASSESSMENT_CASES
    from work_management_ai.evaluation.adaptive_hosted import run_hosted_assessment

    case = next(case for case in ASSESSMENT_CASES if case.locale == "en")
    summary = "The required pilot has no participant evidence. Record the result before release."
    gateway = MockModelGateway(
        fixtures={
            "planning_agent.en.adaptive_goal_intake": {
                "operation": "EXPLAIN",
                **({"assess": True} if skilled else {}),
            },
            **({"planning_agent.en.assess_plan": {"summary": summary}} if skilled else {}),
        }
    )

    class ReviewGateway(MockModelGateway):
        async def generate_structured[T: BaseModel](
            self, request: StructuredModelRequest[T]
        ) -> StructuredModelResponse[T]:
            context = json.loads(request.messages[-1].content)
            assert context["original_brief"] == case.brief
            assert context["summary"] == summary
            return await super().generate_structured(request)

    judge = ReviewGateway(
        fixtures={
            "planning.hosted.en.assessment_review": {
                "required_gap": True,
                "evidence": True,
                "next_step": True,
                "grounding": True,
                "required_gap_quote": "The required pilot",
                "evidence_quote": "no participant evidence",
                "next_step_quote": "Record the result before release",
            }
        }
        if skilled
        else {}
    )
    row = await run_hosted_assessment(
        gateway, judge, case, "candidate" if skilled else "without_evaluate", 1
    )

    assert row.deterministic_status == "PASS"
    assert row.model_calls == (2 if skilled else 1)
    assert row.semantic is not None and row.semantic.status == ("PASS" if skilled else "FAIL")
    gateway.assert_complete()
    judge.assert_complete()


@pytest.mark.asyncio
@pytest.mark.parametrize("asks_for_goal", [True, False])
async def test_clarification_review_measures_the_question_without_requiring_a_plan(
    asks_for_goal: bool,
) -> None:
    from work_management_ai.evaluation.adaptive_hosted import review_plan

    gateway = MockModelGateway(
        fixtures={
            "planning.hosted.vi.question_review": {
                "brief_has_concrete_goal": False,
                "asks_for_goal": asks_for_goal,
            }
        }
    )
    result = await review_plan(
        gateway,
        "vi",
        ("Nhóm có hai người. Bạn giúp lập kế hoạch nhé.",),
        {"question": "Nhóm muốn đạt kết quả gì?" if asks_for_goal else "Ai sẽ làm vào thứ Sáu?"},
    )

    assert result.status == ("PASS" if asks_for_goal else "FAIL")
    assert result.rated_items == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("unknown_item", [False, True])
async def test_hosted_review_checks_original_turn_and_rejects_invented_item_ids(
    unknown_item: bool,
) -> None:
    from work_management_ai.evaluation.adaptive_hosted import review_plan

    original = "The volunteer team needs a first-shift checklist. No deadline is confirmed."
    snapshot: dict[str, object] = {
        "draft": {"work_items": [{"plan_item_id": "handbook"}], "deadline_days": 2},
        "question": None,
    }

    class ReviewGateway(MockModelGateway):
        async def generate_structured[T: BaseModel](
            self, request: StructuredModelRequest[T]
        ) -> StructuredModelResponse[T]:
            assert len(request.messages) == 2
            payload = json.loads(request.messages[-1].content)
            assert payload["original_turns"] == [original]
            assert payload["observed"] == snapshot
            return await super().generate_structured(request)

    gateway = ReviewGateway(
        fixtures={
            "planning.hosted.en.review": {
                "goal_alignment": True,
                "completeness": True,
                "actionability": True,
                "feasibility": False,
                "grounding": False,
                "stability": True,
                "unnecessary_item_ids": ["invented"] if unknown_item else [],
                "overdecomposed_item_ids": [],
            }
        }
    )

    result = await review_plan(gateway, "en", (original,), snapshot)
    assert result.status == ("NOT_RUN" if unknown_item else "FAIL")
    if not unknown_item:
        assert result.rated_items == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("snapshot", "response", "expected_reasons"),
    [
        (
            {"draft": None, "question": None},
            None,
            ("OBSERVED_OUTPUT_MISSING",),
        ),
        (
            {"draft": None, "question": "What outcome is needed?"},
            "error",
            ("QUESTION_REVIEW_MODEL_FAILED",),
        ),
        (
            {"draft": {"work_items": [{"plan_item_id": "task-1"}]}},
            "error",
            ("PLAN_REVIEW_MODEL_FAILED",),
        ),
        (
            {"draft": {"work_items": [{"plan_item_id": "task-1"}]}},
            {
                "goal_alignment": True,
                "completeness": True,
                "actionability": True,
                "feasibility": True,
                "grounding": True,
                "stability": True,
                "unnecessary_item_ids": ["deliverable-1"],
                "overdecomposed_item_ids": [],
                "missing_requirements": [],
            },
            ("UNKNOWN_WORK_ITEM_IDS",),
        ),
        (
            {"draft": {"work_items": [{"plan_item_id": "task-1"}]}},
            {
                "goal_alignment": True,
                "completeness": True,
                "actionability": True,
                "feasibility": True,
                "grounding": True,
                "stability": True,
                "unnecessary_item_ids": ["task-1"],
                "overdecomposed_item_ids": ["task-1"],
                "missing_requirements": [],
            },
            ("OVERLAPPING_WORK_ITEM_LABELS",),
        ),
        (
            {"draft": {"work_items": [{"plan_item_id": "task-1", "title": "Publish page"}]}},
            {
                "goal_alignment": True,
                "completeness": True,
                "actionability": True,
                "feasibility": True,
                "grounding": True,
                "stability": True,
                "unnecessary_item_ids": [],
                "overdecomposed_item_ids": [],
                "missing_requirements": [
                    {
                        "brief_quote": "Publish the portal",
                        "missing_evidence": "Missing criterion.",
                        "plan_quote": "Publish page",
                    }
                ],
            },
            ("COMPLETE_WITH_MISSING_REQUIREMENTS",),
        ),
        (
            {"draft": {"work_items": [{"plan_item_id": "task-1", "title": "Publish page"}]}},
            {
                "goal_alignment": True,
                "completeness": False,
                "actionability": True,
                "feasibility": True,
                "grounding": True,
                "stability": True,
                "unnecessary_item_ids": [],
                "overdecomposed_item_ids": [],
                "missing_requirements": [],
            },
            ("INCOMPLETE_WITHOUT_MISSING_REQUIREMENTS",),
        ),
        (
            {"draft": {"work_items": [{"plan_item_id": "task-1", "title": "Publish page"}]}},
            {
                "goal_alignment": True,
                "completeness": False,
                "actionability": True,
                "feasibility": True,
                "grounding": True,
                "stability": True,
                "unnecessary_item_ids": [],
                "overdecomposed_item_ids": [],
                "missing_requirements": [
                    {
                        "brief_quote": "Invented brief requirement",
                        "missing_evidence": "Missing criterion.",
                        "plan_quote": "Publish page",
                    }
                ],
            },
            ("UNGROUNDED_BRIEF_QUOTE",),
        ),
        (
            {"draft": {"work_items": [{"plan_item_id": "task-1", "title": "Publish page"}]}},
            {
                "goal_alignment": True,
                "completeness": False,
                "actionability": True,
                "feasibility": True,
                "grounding": True,
                "stability": True,
                "unnecessary_item_ids": [],
                "overdecomposed_item_ids": [],
                "missing_requirements": [
                    {
                        "brief_quote": "Publish the portal",
                        "missing_evidence": "Missing criterion.",
                        "plan_quote": "Invented draft text",
                    }
                ],
            },
            ("UNGROUNDED_PLAN_QUOTE",),
        ),
        (
            {"draft": {"work_items": [{"plan_item_id": "task-1", "title": "Publish page"}]}},
            {
                "goal_alignment": True,
                "completeness": False,
                "actionability": True,
                "feasibility": True,
                "grounding": True,
                "stability": True,
                "unnecessary_item_ids": ["ghost-id"],
                "overdecomposed_item_ids": [],
                "missing_requirements": [
                    {
                        "brief_quote": "Not in brief",
                        "missing_evidence": "Missing criterion.",
                        "plan_quote": None,
                    }
                ],
            },
            ("UNKNOWN_WORK_ITEM_IDS", "UNGROUNDED_BRIEF_QUOTE"),
        ),
    ],
)
async def test_review_plan_records_distinct_not_run_reasons_and_diagnostics(
    snapshot: dict[str, object],
    response: dict[str, object] | str | None,
    expected_reasons: tuple[str, ...],
) -> None:
    from work_management_ai.evaluation.adaptive_hosted import review_plan

    class ErrorGateway(MockModelGateway):
        async def generate_structured[T: BaseModel](
            self, request: StructuredModelRequest[T]
        ) -> StructuredModelResponse[T]:
            raise ModelInvalidOutputError("bad judge output")

    gateway: MockModelGateway
    if response == "error":
        gateway = ErrorGateway(fixtures={})
    elif isinstance(response, dict):
        gateway = MockModelGateway(fixtures={"planning.hosted.en.review": response})
    else:
        gateway = MockModelGateway(fixtures={})

    rating = await review_plan(gateway, "en", ("Publish the portal by Friday.",), snapshot)

    assert rating.status == "NOT_RUN"
    assert rating.not_run_reasons == expected_reasons
    assert rating.failed_dimensions == ()
    assert rating.missing_requirements == ()
    if isinstance(response, dict):
        assert rating.diagnostics is not None
        assert rating.diagnostics.observed_work_item_ids == ("task-1",)
        if "UNKNOWN_WORK_ITEM_IDS" in expected_reasons:
            assert rating.diagnostics.unknown_item_ids
        if "OVERLAPPING_WORK_ITEM_LABELS" in expected_reasons:
            assert rating.diagnostics.overlapping_item_ids == ("task-1",)
        if "UNGROUNDED_BRIEF_QUOTE" in expected_reasons:
            assert rating.diagnostics.ungrounded_brief_quotes
        if "UNGROUNDED_PLAN_QUOTE" in expected_reasons:
            assert rating.diagnostics.ungrounded_plan_quotes


@pytest.mark.asyncio
async def test_review_assessment_records_not_run_reason_on_model_failure() -> None:
    from work_management_ai.evaluation.adaptive_assessment import ASSESSMENT_CASES
    from work_management_ai.evaluation.adaptive_hosted import review_assessment

    class ErrorGateway(MockModelGateway):
        async def generate_structured[T: BaseModel](
            self, request: StructuredModelRequest[T]
        ) -> StructuredModelResponse[T]:
            raise ModelInvalidOutputError("judge schema error")

    rating = await review_assessment(
        ErrorGateway(fixtures={}),
        ASSESSMENT_CASES[0],
        "The pilot is still outlined and needs completion evidence.",
    )

    assert rating.status == "NOT_RUN"
    assert rating.not_run_reasons == ("ASSESSMENT_REVIEW_MODEL_FAILED",)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("plan_quote", "expected_status", "expected_reasons"),
    [
        (
            '{"kind": "DEADLINE", "hardness": "HARD", "unit": "CALENDAR_DAYS", '
            '"limit": {"value": 2, "status": "USER_STATED"}}',
            "FAIL",
            (),
        ),
        ('"status": "USER_STATED"', "FAIL", ()),
        ('"kind":"DEADLINE","hardness":"HARD"', "FAIL", ()),
        ('{"limit": {"value": 99}}', "NOT_RUN", ("UNGROUNDED_PLAN_QUOTE",)),
        ('""', "NOT_RUN", ("UNGROUNDED_PLAN_QUOTE",)),
    ],
)
async def test_review_plan_grounds_verbatim_json_excerpts_from_structured_fields(
    plan_quote: str,
    expected_status: str,
    expected_reasons: tuple[str, ...],
) -> None:
    from work_management_ai.evaluation.adaptive_hosted import review_plan

    brief = (
        "Draft a first-shift checklist including an emergency contact. No deadline has been set."
    )
    snapshot: dict[str, object] = {
        "draft": {
            "objective": {"value": "Produce a checklist for the first shift"},
            "constraints": [
                {
                    "kind": "DEADLINE",
                    "hardness": "HARD",
                    "unit": "CALENDAR_DAYS",
                    "limit": {"value": 2, "status": "USER_STATED"},
                }
            ],
            "work_items": [{"plan_item_id": "checklist", "title": "Write the checklist"}],
        }
    }
    gateway = MockModelGateway(
        fixtures={
            "planning.hosted.en.review": {
                "goal_alignment": True,
                "completeness": False,
                "actionability": False,
                "feasibility": False,
                "grounding": False,
                "stability": True,
                "unnecessary_item_ids": [],
                "overdecomposed_item_ids": [],
                "missing_requirements": [
                    {
                        "brief_quote": "including an emergency contact",
                        "missing_evidence": "Emergency contact check is missing.",
                        "plan_quote": plan_quote,
                    }
                ],
            }
        }
    )

    rating = await review_plan(gateway, "en", (brief,), snapshot)

    assert rating.status == expected_status
    assert rating.not_run_reasons == expected_reasons


@pytest.mark.asyncio
async def test_hosted_case_stores_review_snapshot_and_not_run_diagnostics_for_reproduction() -> (
    None
):
    from work_management_ai.evaluation.adaptive_hosted import run_hosted_case
    from work_management_ai.evaluation.adaptive_planning import (
        _adaptive_script,  # pyright: ignore[reportPrivateUsage]
        load_adaptive_cases,
    )
    from work_management_ai.evaluation.adaptive_promotion import HostedPlanningRun

    case = next(c for c in load_adaptive_cases() if c.case_id == "small-brief-en")
    initial = case.baseline_candidates[0].decision.draft
    assert initial is not None
    gateway = MockModelGateway(
        fixtures={"planning.adaptive.en.create": _adaptive_script(case, initial)}
    )
    judge = MockModelGateway(
        fixtures={
            "planning.hosted.en.review": {
                "goal_alignment": True,
                "completeness": True,
                "actionability": True,
                "feasibility": True,
                "grounding": True,
                "stability": True,
                "unnecessary_item_ids": ["nonexistent-work-item"],
                "overdecomposed_item_ids": [],
                "missing_requirements": [],
            }
        }
    )

    row = await run_hosted_case(gateway, judge, case, "candidate", 2)
    restored = HostedPlanningRun.model_validate_json(row.model_dump_json())

    assert restored.deterministic_status == "PASS"
    assert restored.semantic is not None
    assert restored.semantic.status == "NOT_RUN"
    assert restored.semantic.not_run_reasons == ("UNKNOWN_WORK_ITEM_IDS",)
    assert restored.semantic.diagnostics is not None
    assert restored.semantic.diagnostics.unknown_item_ids == ("nonexistent-work-item",)
    assert len(restored.semantic.diagnostics.observed_work_item_ids) == 2
    assert restored.review_snapshot is not None
    assert isinstance(restored.review_snapshot.get("draft"), dict)


@pytest.mark.asyncio
async def test_reviewer_calibration_records_per_sample_verdicts_and_reasons(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from work_management_ai.evaluation import adaptive_hosted
    from work_management_ai.evaluation.adaptive_promotion import CalibrationCaseEvidence

    selected = tuple(
        case
        for case in adaptive_hosted._CALIBRATION  # pyright: ignore[reportPrivateUsage]
        if case[0]
        in {
            "en-goal-paraphrase",
            "vi-staffing-keyword",
            "en-invented-deadline",
            "vi-overdecomposed-work",
        }
    )
    assert len(selected) == 4
    monkeypatch.setattr(adaptive_hosted, "_CALIBRATION", selected)
    monkeypatch.setattr(adaptive_hosted, "ASSESSMENT_CALIBRATION", ())

    class FailingSequenceGateway(MockModelGateway):
        async def generate_structured[T: BaseModel](
            self, request: StructuredModelRequest[T]
        ) -> StructuredModelResponse[T]:
            if request.invocation_key == "planning.hosted.en.review":
                raise ModelInvalidOutputError(
                    "invalid judge json", schema_issues=(("missing_requirements", "missing"),)
                )
            return await super().generate_structured(request)

    decisions: dict[str, object] = {
        "goal_alignment": True,
        "completeness": True,
        "actionability": True,
        "feasibility": True,
        "grounding": True,
        "stability": True,
        "missing_requirements": [],
    }
    gateway = FailingSequenceGateway(
        fixtures={
            "planning.hosted.en.question_review": {
                "brief_has_concrete_goal": False,
                "asks_for_goal": True,
            }
        },
        sequence_fixtures={
            "planning.hosted.vi.question_review": (
                {"brief_has_concrete_goal": False, "asks_for_goal": False},
                {"brief_has_concrete_goal": False, "asks_for_goal": True},
            ),
            "planning.hosted.vi.review": (
                {
                    **decisions,
                    "unnecessary_item_ids": [],
                    "overdecomposed_item_ids": ["rename-letter"],
                },
                {
                    **decisions,
                    "unnecessary_item_ids": ["rename-letter"],
                    "overdecomposed_item_ids": [],
                },
            ),
        },
    )

    details: dict[str, CalibrationCaseEvidence] = {}
    ratings = await adaptive_hosted.calibrate_reviewer(
        gateway, repetitions=2, parallel=1, details=details
    )

    assert ratings["en-goal-paraphrase"] == "PASS"
    assert details["en-goal-paraphrase"].aggregation_reason == "UNANIMOUS_VERDICT"
    assert [s.verdict for s in details["en-goal-paraphrase"].samples] == ["PASS", "PASS"]

    assert ratings["vi-staffing-keyword"] == "NOT_RUN"
    assert details["vi-staffing-keyword"].aggregation_reason == "VERDICT_INCONSISTENT"
    assert [s.verdict for s in details["vi-staffing-keyword"].samples] == ["FAIL", "PASS"]

    assert ratings["en-invented-deadline"] == "NOT_RUN"
    assert details["en-invented-deadline"].aggregation_reason == "SAMPLE_NOT_RUN"
    assert details["en-invented-deadline"].samples[0].not_run_reasons == (
        "PLAN_REVIEW_MODEL_FAILED",
    )
    assert details["en-invented-deadline"].samples[0].model_failures[0].error_type == (
        "ModelInvalidOutputError"
    )

    assert ratings["vi-overdecomposed-work"] == "NOT_RUN"
    assert details["vi-overdecomposed-work"].aggregation_reason == "WORK_COUNTS_MISMATCH"
    assert [s.observed_work_counts for s in details["vi-overdecomposed-work"].samples] == [
        (0, 1),
        (1, 0),
    ]


@pytest.mark.asyncio
async def test_deadline_only_in_objective_fails_completeness_with_grounded_evidence() -> None:
    from work_management_ai.evaluation import adaptive_hosted

    brief = (
        "The clinic portal must go live within 10 calendar days of kickoff. "
        "The booking form on /appointments must reject an empty phone number "
        "and confirm a valid booking."
    )
    objective_text = "Launch the clinic portal within 10 calendar days of kickoff."
    snapshot: dict[str, object] = {
        "draft": {
            "objective": {
                "value": objective_text,
                "status": "USER_STATED",
                "source_refs": ["brief"],
            },
            "horizon_days": 10,
            "constraints": [
                {
                    "id": "deadline-1",
                    "kind": "DEADLINE",
                    "hardness": "HARD",
                    "description": "Portal must launch within 10 calendar days.",
                    "unit": "CALENDAR_DAYS",
                    "limit": {"value": 10, "status": "USER_STATED", "source_refs": ["brief"]},
                    "affected_item_ids": [],
                }
            ],
            "success_criteria": [],
            "deliverables": [
                {
                    "id": "booking",
                    "title": "Appointment booking form",
                    "requiredness": "REQUIRED",
                    "acceptance_criteria": [
                        {
                            "id": "ac-1",
                            "statement": (
                                "Submitting /appointments without a phone number shows an error "
                                "and a valid booking shows confirmation."
                            ),
                            "requiredness": "REQUIRED",
                        }
                    ],
                }
            ],
            "work_items": [
                {
                    "plan_item_id": "task-booking",
                    "parent_id": "booking",
                    "kind": "TASK",
                    "title": "Implement /appointments booking validation",
                    "maturity": "DETAILED",
                    "acceptance_criteria": [
                        {
                            "id": "wac-1",
                            "statement": (
                                "Empty phone shows an error; "
                                "valid submission returns a confirmation."
                            ),
                            "requiredness": "REQUIRED",
                        }
                    ],
                }
            ],
        }
    }
    captured_prompt: list[str] = []

    class CaptureJudge(MockModelGateway):
        async def generate_structured[T: BaseModel](
            self, request: StructuredModelRequest[T]
        ) -> StructuredModelResponse[T]:
            captured_prompt.append(request.messages[0].content)
            payload = json.loads(request.messages[-1].content)
            assert payload["original_turns"] == [brief]
            assert payload["observed"] == snapshot
            return await super().generate_structured(request)

    finding = {
        "brief_quote": "The clinic portal must go live within 10 calendar days of kickoff.",
        "missing_evidence": (
            "The draft states the launch deadline in the objective and constraints, "
            "but includes no verifiable criterion confirming the portal goes live on time."
        ),
        "plan_quote": objective_text,
    }
    gateway = CaptureJudge(
        fixtures={
            "planning.hosted.en.review": {
                "goal_alignment": True,
                "completeness": False,
                "actionability": True,
                "feasibility": True,
                "grounding": True,
                "stability": True,
                "unnecessary_item_ids": [],
                "overdecomposed_item_ids": [],
                "missing_requirements": [finding],
            }
        }
    )

    rating = await adaptive_hosted.review_plan(gateway, "en", (brief,), snapshot)

    assert rating.status == "FAIL"
    assert rating.failed_dimensions == ("completeness",)
    assert rating.model_dump(mode="json")["missing_requirements"] == [finding]
    assert "success_criteria" in captured_prompt[0]
    assert "objective" in captured_prompt[0].casefold()
    assert "en-deadline-goal-only" in adaptive_hosted.CALIBRATION_EXPECTED
    assert adaptive_hosted.CALIBRATION_EXPECTED["en-deadline-goal-only"] == "FAIL"


@pytest.mark.asyncio
@pytest.mark.parametrize("level", ["project", "deliverable", "task"])
async def test_deadline_with_equivalent_paraphrased_criterion_passes_across_levels(
    level: str,
) -> None:
    from work_management_ai.evaluation import adaptive_hosted

    brief = (
        "The clinic portal must go live within 10 calendar days of kickoff. "
        "The booking form on /appointments must reject an empty phone number "
        "and confirm a valid booking."
    )
    equivalent_criterion = {
        "id": "crit-live",
        "statement": (
            "Patients can reach the production portal before the ten-day launch cutoff closes."
        ),
        "verification": "Verify the live URL loads externally on or before day ten.",
        "requiredness": "REQUIRED",
    }
    draft: dict[str, object] = {
        "objective": {
            "value": "Launch the clinic portal on schedule.",
            "status": "USER_STATED",
            "source_refs": ["brief"],
        },
        "horizon_days": 10,
        "constraints": [
            {
                "id": "deadline-1",
                "kind": "DEADLINE",
                "hardness": "HARD",
                "description": "Ten-day launch window.",
                "unit": "CALENDAR_DAYS",
                "limit": {"value": 10, "status": "USER_STATED", "source_refs": ["brief"]},
                "affected_item_ids": [],
            }
        ],
        "success_criteria": [equivalent_criterion] if level == "project" else [],
        "deliverables": [
            {
                "id": "booking",
                "title": "Appointment booking form",
                "requiredness": "REQUIRED",
                "acceptance_criteria": [
                    {
                        "id": "ac-1",
                        "statement": (
                            "Submitting /appointments without a phone number shows an error "
                            "and a valid booking shows confirmation."
                        ),
                        "requiredness": "REQUIRED",
                    }
                ],
            },
            {
                "id": "portal",
                "title": "Production clinic portal",
                "requiredness": "REQUIRED",
                "acceptance_criteria": [equivalent_criterion] if level == "deliverable" else [],
            },
        ],
        "work_items": [
            {
                "plan_item_id": "task-booking",
                "parent_id": "booking",
                "kind": "TASK",
                "title": "Implement /appointments booking validation",
                "maturity": "DETAILED",
                "acceptance_criteria": [
                    {
                        "id": "wac-1",
                        "statement": (
                            "Empty phone shows an error; valid submission returns a confirmation."
                        ),
                        "requiredness": "REQUIRED",
                    }
                ],
            },
            {
                "plan_item_id": "task-launch",
                "parent_id": "portal",
                "kind": "TASK",
                "title": "Deploy clinic portal to production",
                "maturity": "DETAILED",
                "acceptance_criteria": [equivalent_criterion] if level == "task" else [],
            },
        ],
    }

    class VerifyEvidenceGateway(MockModelGateway):
        async def generate_structured[T: BaseModel](
            self, request: StructuredModelRequest[T]
        ) -> StructuredModelResponse[T]:
            payload = json.loads(request.messages[-1].content)
            observed_draft = payload["observed"]["draft"]
            if level == "project":
                assert observed_draft["success_criteria"] == [equivalent_criterion]
            elif level == "deliverable":
                assert observed_draft["deliverables"][1]["acceptance_criteria"] == [
                    equivalent_criterion
                ]
            else:
                assert observed_draft["work_items"][1]["acceptance_criteria"] == [
                    equivalent_criterion
                ]
            return await super().generate_structured(request)

    gateway = VerifyEvidenceGateway(
        fixtures={
            "planning.hosted.en.review": {
                "goal_alignment": True,
                "completeness": True,
                "actionability": True,
                "feasibility": True,
                "grounding": True,
                "stability": True,
                "unnecessary_item_ids": [],
                "overdecomposed_item_ids": [],
                "missing_requirements": [],
            }
        }
    )

    rating = await adaptive_hosted.review_plan(gateway, "en", (brief,), {"draft": draft})

    assert rating.status == "PASS"
    assert rating.failed_dimensions == ()
    assert rating.missing_requirements == ()
    assert "en-deadline-paraphrased-criterion" in adaptive_hosted.CALIBRATION_EXPECTED
    assert adaptive_hosted.CALIBRATION_EXPECTED["en-deadline-paraphrased-criterion"] == "PASS"
