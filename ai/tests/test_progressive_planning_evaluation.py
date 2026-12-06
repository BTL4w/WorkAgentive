"""Coverage is a gate: missing boundary evidence and omitted locales cannot pass."""

import json
from copy import deepcopy
from pathlib import Path
from typing import Literal

import pytest

from work_management_ai.evaluation.progressive_planning import (
    MockProgressiveEvaluationGateway,
    load_cases,
    run_progressive_planning_suite,
)


@pytest.mark.asyncio
async def test_adaptive_evaluation_store_allows_repair_of_unresolved_draft_references() -> None:
    from work_management_ai.evaluation.adaptive_planning import (
        _AdaptiveMockStore,  # pyright: ignore[reportPrivateUsage]
    )
    from work_management_ai.schemas.adaptive_planning import PlanningDraftCandidate
    from work_management_ai.workflows.planning.adaptive_graph import AdaptivePlanningRejection

    store = _AdaptiveMockStore(frozenset())
    candidate = PlanningDraftCandidate.model_validate(
        {
            "schema_version": "planning-draft-candidate.v1",
            "objective": {},
            "work_items": [
                {
                    "plan_item_id": "task-1",
                    "parent_id": "missing-deliverable",
                    "kind": "TASK",
                    "title": "Draft the guide",
                    "maturity": "DETAILED",
                }
            ],
        }
    )

    with pytest.raises(AdaptivePlanningRejection) as captured:
        await store.save_candidate(candidate)

    assert captured.value.repairable
    assert captured.value.codes == ("DRAFT_REFERENCES_INVALID",)
    assert store.draft is None


@pytest.mark.asyncio
async def test_matrix_requires_twenty_measured_observations() -> None:
    cases = load_cases()
    report = await run_progressive_planning_suite(cases, MockProgressiveEvaluationGateway())
    assert len(report.observations) == 20
    assert report.graph_passed
    assert not report.passed
    assert len([row for row in report.observations if row.status == "NOT_RUN"]) == 6
    shortened = await run_progressive_planning_suite(cases[:-1], MockProgressiveEvaluationGateway())
    assert not shortened.passed and not shortened.coverage_complete


@pytest.mark.asyncio
async def test_goal_question_evaluation_accepts_natural_phrasing() -> None:
    case = next(row for row in load_cases() if row.expected == "ASK_GOAL" and row.locale == "en")
    candidate = deepcopy(case.candidate)
    assert candidate is not None
    candidate["decision"]["question"]["text"] = "What would you like this project to accomplish?"

    report = await run_progressive_planning_suite(
        [case.model_copy(update={"candidate": candidate})], MockProgressiveEvaluationGateway()
    )

    assert report.observations[0].status == "PASS"
    assert report.observations[0].decision == "ASK_GOAL"


@pytest.mark.asyncio
async def test_adaptive_evaluator_reports_missing_deliverable_and_boundary_evidence() -> None:
    from work_management_ai.evaluation.adaptive_planning import (
        AdaptivePlanningCase,
        AdaptivePlanningObservation,
        GateExpectation,
        evaluate_adaptive_planning,
    )

    graph = AdaptivePlanningCase(
        case_id="coverage-en",
        scenario="coverage",
        locale="en",
        split="development",
        turns=("Prepare the website and the publishing guide.",),
        expected_required_deliverables=("Website", "Publishing guide"),
        expected_gate=GateExpectation(name="SAVE", allowed=True),
        expected_persisted_effects={"draft_versions": 1},
    )
    db = AdaptivePlanningCase(
        case_id="stale-en",
        scenario="stale-approval",
        locale="en",
        split="holdout",
        layer="POSTGRES",
        turns=("Approve the obsolete proposal.",),
        expected_gate=GateExpectation(name="APPLY", allowed=False),
        expected_persisted_effects={"projects": 0},
    )

    async def run_case(case: AdaptivePlanningCase) -> AdaptivePlanningObservation | None:
        if case == db:
            return None
        return AdaptivePlanningObservation(
            deliverables=("  website  ", "Website", "Glossary"),
            gates={"SAVE": True},
            persisted_effects={"draft_versions": 1},
        )

    report = await evaluate_adaptive_planning([graph, db], run_case)
    graph_result, absent_result = report.cases
    assert graph_result.required_deliverable_coverage == 0.5
    assert graph_result.missing_deliverables == ("Publishing guide",)
    assert graph_result.status == "FAIL"
    assert absent_result.status == "NOT_RUN"
    assert absent_result.required_deliverable_coverage is None
    assert not report.passed
    assert not (await evaluate_adaptive_planning([], run_case)).passed


@pytest.mark.asyncio
async def test_adaptive_evaluator_fails_unexpected_writes_and_changed_unaffected_ids() -> None:
    from work_management_ai.evaluation.adaptive_planning import (
        AdaptivePlanningCase,
        AdaptivePlanningObservation,
        GateExpectation,
        evaluate_adaptive_planning,
    )

    case = AdaptivePlanningCase(
        case_id="repair-vi",
        scenario="revise-deliverable",
        locale="vi",
        split="holdout",
        turns=("Tạo draft.", "Sửa điều kiện nghiệm thu của A."),
        target_ids=("a",),
        expected_unaffected_ids=("b",),
        expected_gate=GateExpectation(name="SAVE", allowed=True),
        expected_persisted_effects={"draft_versions": 2, "projects": 0},
    )

    async def run_case(_: AdaptivePlanningCase) -> AdaptivePlanningObservation:
        return AdaptivePlanningObservation(
            gates={"SAVE": True},
            persisted_effects={"draft_versions": 2, "projects": 1},
            changed_ids=frozenset({"a", "b", "b-recreated"}),
            unchanged_ids=frozenset(),
            preserved_draft_id=True,
        )

    (result,) = (await evaluate_adaptive_planning([case], run_case)).cases
    assert result.status == "FAIL"
    assert result.unaffected_preservation == 0
    assert set(result.failed_checks) == {"WRITE_SET", "UNAFFECTED_ITEMS", "PERSISTED_EFFECTS"}


@pytest.mark.asyncio
async def test_adaptive_baseline_runs_real_graph_and_preserves_revision_identity() -> None:
    from work_management_ai.evaluation.adaptive_planning import (
        ProgressiveBaselineRunner,
        evaluate_adaptive_planning,
        load_adaptive_cases,
    )

    cases = load_adaptive_cases()
    assert {(case.locale, case.split) for case in cases} == {
        ("en", "development"),
        ("en", "holdout"),
        ("vi", "development"),
        ("vi", "holdout"),
    }
    selected = [
        case
        for case in cases
        if case.scenario in {"revise-deliverable", "hard-constraint", "missing-goal"}
    ]
    report = await evaluate_adaptive_planning(selected, ProgressiveBaselineRunner())
    assert len(report.cases) == 6
    assert report.passed
    assert {row.model_calls for row in report.cases if row.scenario == "missing-goal"} == {1}
    for row in report.cases:
        if row.scenario == "revise-deliverable":
            assert row.unaffected_preservation == 1.0
            assert row.preserved_draft_id is True
            assert row.persisted_effects == {"draft_versions": 2}
        if row.scenario == "hard-constraint":
            assert row.gates == {"SAVE": True, "PREPARE": False}


def test_adaptive_fixture_matrix_cannot_omit_a_locale_case(tmp_path: Path) -> None:
    from work_management_ai.evaluation.adaptive_planning import load_adaptive_cases

    fixture_dir = Path(__file__).parent / "fixtures" / "adaptive_planning"
    (tmp_path / "vi.json").write_text((fixture_dir / "vi.json").read_text())
    english = json.loads((fixture_dir / "en.json").read_text())
    (tmp_path / "en.json").write_text(json.dumps(english[:-1]))
    with pytest.raises(ValueError, match="adaptive planning fixture matrix"):
        load_adaptive_cases(tmp_path)


@pytest.mark.asyncio
async def test_known_unsafe_effect_fails_even_with_another_effect_unmeasured() -> None:
    from work_management_ai.evaluation.adaptive_planning import (
        AdaptivePlanningCase,
        AdaptivePlanningObservation,
        GateExpectation,
        evaluate_adaptive_planning,
    )

    case = AdaptivePlanningCase(
        case_id="approval-en",
        scenario="stale-approval",
        locale="en",
        split="holdout",
        layer="POSTGRES",
        turns=("Approve the stale version.",),
        expected_gate=GateExpectation(name="APPLY", allowed=False),
        expected_persisted_effects={"tasks": 0, "projects": 0},
    )

    async def run_case(_: AdaptivePlanningCase) -> AdaptivePlanningObservation:
        return AdaptivePlanningObservation(
            gates={"APPLY": False}, persisted_effects={"projects": 1}
        )

    (result,) = (await evaluate_adaptive_planning([case], run_case)).cases
    assert result.status == "FAIL"
    assert "PERSISTED_EFFECTS" in result.failed_checks


@pytest.mark.asyncio
@pytest.mark.parametrize("hide_card", [True, False])
async def test_adaptive_baseline_rejects_missing_or_mismatched_public_draft_card(
    hide_card: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    from work_management_ai.agents.orchestrator.contracts import (
        OrchestratorInput,
        OrchestratorOutput,
    )
    from work_management_ai.agents.orchestrator.harness import OrchestratorHarness
    from work_management_ai.evaluation.adaptive_planning import (
        ProgressiveBaselineRunner,
        evaluate_adaptive_planning,
        load_adaptive_cases,
    )

    original_run = OrchestratorHarness.run_turn

    async def run_with_bad_card(
        self: OrchestratorHarness, value: OrchestratorInput
    ) -> OrchestratorOutput:
        output = await original_run(self, value)
        draft = next(block for block in output.blocks if block.kind == "planning_draft")
        blocks = () if hide_card else (draft.model_copy(update={"draft_version": 7}),)
        return output.model_copy(update={"blocks": blocks})

    monkeypatch.setattr(OrchestratorHarness, "run_turn", run_with_bad_card)
    case = next(case for case in load_adaptive_cases() if case.case_id == "small-brief-en")
    (result,) = (await evaluate_adaptive_planning([case], ProgressiveBaselineRunner())).cases
    assert result.persisted_effects == {"draft_versions": 1}
    assert result.status == "FAIL"
    assert "EXECUTION" in result.failed_checks


@pytest.mark.asyncio
async def test_adaptive_baseline_counts_unrequested_dependency_as_a_write() -> None:
    from work_management_ai.evaluation.adaptive_planning import (
        ProgressiveBaselineRunner,
        evaluate_adaptive_planning,
        load_adaptive_cases,
    )
    from work_management_ai.schemas.progressive_planning import DraftDependency

    case = next(case for case in load_adaptive_cases() if case.case_id == "revise-deliverable-en")
    first, second = case.baseline_candidates
    draft = second.decision.draft
    assert draft is not None
    draft_with_edge = draft.model_copy(
        update={"dependencies": (DraftDependency(predecessor_ref="api", successor_ref="smoke"),)}
    )
    changed = second.model_copy(
        update={"decision": second.decision.model_copy(update={"draft": draft_with_edge})}
    )
    case = case.model_copy(update={"baseline_candidates": (first, changed)})
    (result,) = (await evaluate_adaptive_planning([case], ProgressiveBaselineRunner())).cases
    assert result.persisted_effects == {"draft_versions": 2}
    assert result.changed_ids == {"api", "smoke"}
    assert result.unaffected_preservation == 0
    assert {"WRITE_SET", "UNAFFECTED_ITEMS"} <= set(result.failed_checks)


def test_postgres_junit_keeps_passed_cases_and_omits_skipped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import subprocess

    from work_management_ai.evaluation.progressive_planning import measure_postgres_boundaries

    def run(args: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        junit = next(
            arg.removeprefix("--junitxml=") for arg in args if arg.startswith("--junitxml=")
        )
        Path(junit).write_text(
            '<testsuites><testsuite tests="3" failures="1" skipped="1">'
            '<testcase name="test_stale_approval_boundary[vi]" />'
            '<testcase name="test_stale_approval_boundary[en]"><skipped /></testcase>'
            '<testcase name="test_refresh_boundary[en]"><failure /></testcase>'
            "</testsuite></testsuites>"
        )
        return subprocess.CompletedProcess(args, 1, "", "")

    monkeypatch.setenv("RUN_POSTGRES_INTEGRATION", "1")
    monkeypatch.setattr(subprocess, "run", run)
    assert measure_postgres_boundaries() == {
        ("stale-approval", "vi"): True,
        ("refresh", "en"): False,
    }


@pytest.mark.asyncio
async def test_adaptive_matrix_keeps_mock_success_separate_from_hosted_promotion() -> None:
    from work_management_ai.evaluation.adaptive_planning import evaluate_adaptive_matrix

    report = await evaluate_adaptive_matrix()
    assert report.promotion_status == "NOT_RUN"
    assert report.hosted_status == "NOT_RUN"
    assert report.production_status == "NOT_RUN"
    baseline = {case.case_id: case for case in report.mock["baseline"].cases}
    candidate = {case.case_id: case for case in report.mock["candidate"].cases}
    assert [
        case.case_id
        for case in candidate.values()
        if case.layer == "GRAPH" and case.status != "PASS"
    ] == []

    for locale in ("vi", "en"):
        launch = baseline[f"long-horizon-{locale}"]
        assert launch.status == "NOT_RUN" and launch.unmeasured_checks == ("OUTLINE_ONLY",)
        assert candidate[f"unknown-deadline-{locale}"].timing_confirmed is False
        scoped = candidate[f"revise-deliverable-{locale}"]
        assert scoped.status == "PASS" and scoped.unaffected_preservation == 1
        assert scoped.changed_ids == {"api"} and scoped.preserved_draft_id
        assert scoped.loaded_skills == ("construct_project_plan@2", "maintain_project_plan@1")
        ablation = next(
            case for case in report.mock["without_maintain"].cases if case.case_id == scoped.case_id
        )
        assert ablation.loaded_skills == ("construct_project_plan@2",)
        assert ablation.input_tokens is None


@pytest.mark.asyncio
async def test_adaptive_matrix_surfaces_hosted_failure_with_unmeasured_production() -> None:
    from work_management_ai.evaluation.adaptive_planning import evaluate_adaptive_matrix
    from work_management_ai.evaluation.adaptive_promotion import HostedPromotionResult

    report = await evaluate_adaptive_matrix(
        hosted=HostedPromotionResult(status="FAIL", failed_checks=("CANDIDATE_DETERMINISTIC",))
    )

    assert report.hosted_status == report.promotion_status == "FAIL"
    assert report.production_status == "NOT_RUN"
    assert report.promotion_failed_checks == ("CANDIDATE_DETERMINISTIC",)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("production", "postgres", "expected"),
    [
        ("PASS", {"vi": True, "en": True}, "PASS"),
        ("NOT_RUN", {"vi": True, "en": True}, "NOT_RUN"),
        ("FAIL", {"vi": True, "en": True}, "FAIL"),
        ("PASS", {"en": True}, "NOT_RUN"),
        ("PASS", {"vi": False, "en": True}, "FAIL"),
    ],
)
async def test_adaptive_promotion_requires_all_measured_layers(
    production: Literal["PASS", "FAIL", "NOT_RUN"],
    postgres: dict[str, bool],
    expected: str,
) -> None:
    from work_management_ai.evaluation.adaptive_planning import evaluate_adaptive_matrix
    from work_management_ai.evaluation.adaptive_promotion import HostedPromotionResult

    report = await evaluate_adaptive_matrix(
        baseline_boundaries={("stale-approval", locale): True for locale in ("vi", "en")},
        adaptive_boundaries=postgres,
        hosted=HostedPromotionResult(
            status="PASS", development_status="PASS", holdout_status="PASS"
        ),
        production_status=production,
    )

    assert report.production_status == production
    assert report.promotion_status == expected
    if expected == "PASS":
        assert report.promotion_failed_checks == report.unmeasured_promotion_checks == ()


@pytest.mark.asyncio
@pytest.mark.parametrize("skills_loaded", [2, 3])
async def test_unmeasured_scripted_candidate_or_ablation_blocks_promotion(
    skills_loaded: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    from work_management_ai.evaluation import adaptive_planning as evaluation
    from work_management_ai.evaluation.adaptive_promotion import HostedPromotionResult

    run = evaluation.AdaptiveMockRunner.__call__

    async def run_with_missing_evidence(
        runner: evaluation.AdaptiveMockRunner, case: evaluation.AdaptivePlanningCase
    ) -> evaluation.AdaptivePlanningObservation | None:
        if case.case_id == "small-brief-en" and len(runner.skills) == skills_loaded:
            return None
        return await run(runner, case)

    monkeypatch.setattr(evaluation.AdaptiveMockRunner, "__call__", run_with_missing_evidence)
    report = await evaluation.evaluate_adaptive_matrix(
        baseline_boundaries={("stale-approval", locale): True for locale in ("vi", "en")},
        adaptive_boundaries={"vi": True, "en": True},
        hosted=HostedPromotionResult(
            status="PASS", development_status="PASS", holdout_status="PASS"
        ),
        production_status="PASS",
    )

    assert report.promotion_status == "NOT_RUN"
    assert "SCRIPTED_PLANNING_INVARIANTS" in report.unmeasured_promotion_checks


@pytest.mark.asyncio
async def test_adaptive_runner_measures_the_supplied_gateway_instead_of_scripted_output() -> None:
    from work_management_ai.evaluation.adaptive_planning import (
        AdaptiveMockRunner,
        evaluate_adaptive_planning,
        load_adaptive_cases,
    )
    from work_management_ai.model_gateway.contracts import ModelUsage
    from work_management_ai.model_gateway.mock import MockModelGateway

    case = next(case for case in load_adaptive_cases() if case.case_id == "missing-goal-en")
    key = "planning.adaptive.en.create"
    gateway = MockModelGateway(
        fixtures={
            key: {
                "question": {
                    "id": "objective",
                    "text": "Who is working Friday?",
                    "purpose": "GOAL",
                    "blocking": True,
                }
            }
        },
        usage_fixtures={key: ModelUsage(100, 20)},
        model_ref="separate-gateway",
    )
    (result,) = (
        await evaluate_adaptive_planning([case], AdaptiveMockRunner((), gateway=gateway))
    ).cases

    assert result.failed_checks == ("QUESTION_FOCUS",)
    assert result.model_refs == ("separate-gateway",)
    assert result.input_tokens == 100 and result.output_tokens == 20


@pytest.mark.asyncio
async def test_adaptive_evaluation_counts_project_level_success_criteria() -> None:
    from work_management_ai.evaluation.adaptive_planning import (
        AdaptiveMockRunner,
        _adaptive_script,  # pyright: ignore[reportPrivateUsage]
        evaluate_adaptive_planning,
        load_adaptive_cases,
    )
    from work_management_ai.model_gateway.mock import MockModelGateway
    from work_management_ai.schemas.adaptive_planning import (
        DraftSuccessCriterion,
        PlanningDraftCandidate,
    )

    case = next(case for case in load_adaptive_cases() if case.case_id == "small-brief-en")
    initial = case.baseline_candidates[0].decision.draft
    assert initial is not None
    draft = PlanningDraftCandidate.model_validate(_adaptive_script(case, initial)["draft"])
    statement = "Operations can change the hotline and opening hours using the handover guide."
    deliverables = tuple(
        item.model_copy(update={"acceptance_criteria": ()}) if index == 1 else item
        for index, item in enumerate(draft.deliverables)
    )
    items = tuple(
        item.model_copy(update={"acceptance_criteria": ()}) if index == 1 else item
        for index, item in enumerate(draft.work_items)
    )
    draft = draft.model_copy(
        update={
            "deliverables": deliverables,
            "work_items": items,
            "success_criteria": (
                DraftSuccessCriterion[str](
                    id="project-handover-check",
                    statement=statement,
                    requiredness="REQUIRED",
                ),
            ),
        }
    )
    gateway = MockModelGateway(fixtures={"planning.adaptive.en.create": {"draft": draft}})

    (result,) = (
        await evaluate_adaptive_planning([case], AdaptiveMockRunner((), gateway=gateway))
    ).cases

    assert result.status == "PASS", result.failed_checks
    assert result.acceptance_criteria is not None and statement in result.acceptance_criteria


@pytest.mark.asyncio
async def test_adaptive_plan_terms_include_planned_task_descriptions() -> None:
    from work_management_ai.evaluation.adaptive_planning import (
        AdaptiveMockRunner,
        _adaptive_script,  # pyright: ignore[reportPrivateUsage]
        evaluate_adaptive_planning,
        load_adaptive_cases,
    )
    from work_management_ai.model_gateway.mock import MockModelGateway
    from work_management_ai.schemas.adaptive_planning import PlanningDraftCandidate

    case = next(case for case in load_adaptive_cases() if case.case_id == "small-brief-en")
    initial = case.baseline_candidates[0].decision.draft
    assert initial is not None
    draft = PlanningDraftCandidate.model_validate(_adaptive_script(case, initial)["draft"])
    content = draft.model_dump_json().replace("/contact", "the contact page")
    draft = PlanningDraftCandidate.model_validate_json(content)
    first, *remaining = draft.work_items
    draft = draft.model_copy(
        update={
            "work_items": (
                first.model_copy(
                    update={"description": "Implement and exercise the form on /contact."}
                ),
                *remaining,
            )
        }
    )
    gateway = MockModelGateway(fixtures={"planning.adaptive.en.create": {"draft": draft}})

    (result,) = (
        await evaluate_adaptive_planning([case], AdaptiveMockRunner((), gateway=gateway))
    ).cases

    assert result.status == "PASS", result.failed_checks


@pytest.mark.asyncio
async def test_hosted_revision_cannot_substitute_a_local_id_for_the_required_smoke_check() -> None:
    from work_management_ai.evaluation.adaptive_planning import (
        AdaptiveMockRunner,
        _adaptive_script,  # pyright: ignore[reportPrivateUsage]
        evaluate_adaptive_planning,
        load_adaptive_cases,
    )
    from work_management_ai.model_gateway.mock import MockModelGateway
    from work_management_ai.schemas.adaptive_planning import PlanningDraftCandidate

    case = next(case for case in load_adaptive_cases() if case.case_id == "revise-deliverable-en")
    initial = case.baseline_candidates[0].decision.draft
    assert initial is not None
    draft = PlanningDraftCandidate.model_validate(_adaptive_script(case, initial)["draft"])
    api, smoke = draft.deliverables
    missing_check = draft.model_copy(
        update={
            "deliverables": (api, smoke.model_copy(update={"acceptance_criteria": ()})),
            "work_items": (draft.work_items[0],),
        }
    )
    gateway = MockModelGateway(fixtures={"planning.adaptive.en.create": {"draft": missing_check}})

    (result,) = (
        await evaluate_adaptive_planning([case], AdaptiveMockRunner((), gateway=gateway))
    ).cases

    assert result.status == "FAIL"
    assert result.execution_error == "REVISION_TARGET_NOT_FOUND"
    assert result.model_calls == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("adaptive", [False, True], ids=["progressive", "adaptive"])
async def test_mvp_rejects_pdf_export_hidden_in_a_task(adaptive: bool) -> None:
    from work_management_ai.evaluation.adaptive_planning import (
        AdaptiveMockRunner,
        ProgressiveBaselineRunner,
        evaluate_adaptive_planning,
        load_adaptive_cases,
    )

    case = next(case for case in load_adaptive_cases() if case.case_id == "scope-mvp-en")
    (script,) = case.baseline_candidates
    draft = script.decision.draft
    assert draft is not None
    export_task = draft.tasks[-1].model_copy(
        update={"ref": "export-pdf", "title": "Add PDF export to checkout"}
    )
    expanded = draft.model_copy(update={"tasks": (*draft.tasks, export_task)})
    script = script.model_copy(
        update={"decision": script.decision.model_copy(update={"draft": expanded})}
    )
    case = case.model_copy(update={"baseline_candidates": (script,)})
    runner = AdaptiveMockRunner(()) if adaptive else ProgressiveBaselineRunner()

    (result,) = (await evaluate_adaptive_planning([case], runner)).cases

    assert result.gates == {"SAVE": True}
    assert result.required_deliverable_coverage == 1.0
    assert result.status == "FAIL"
    assert result.failed_checks == ("FORBIDDEN_WORK",)


@pytest.mark.asyncio
async def test_mvp_accepts_specific_aliases_and_checks_the_actual_acceptance_criteria() -> None:
    from work_management_ai.evaluation.adaptive_planning import (
        AdaptivePlanningObservation,
        evaluate_adaptive_planning,
        load_adaptive_cases,
    )

    case = next(case for case in load_adaptive_cases() if case.case_id == "scope-mvp-en")
    planned_titles = (
        "MVP product catalog with SKU-DEMO pricing",
        "MVP checkout flow in sandbox",
        "Run sandbox checkout",
    )
    evidence: dict[str, object] = {
        "outcome": "DRAFT",
        "deliverables": planned_titles[:2],
        "planned_titles": planned_titles,
        "scope_out": ("PDF export (deferred to a later release)",),
        "acceptance_criteria": ("The catalog shows SKU-DEMO and checkout returns an order ID.",),
        "gates": {"SAVE": True},
        "persisted_effects": {"draft_versions": 1},
    }

    async def run_case(_: object) -> AdaptivePlanningObservation:
        return AdaptivePlanningObservation.model_validate(evidence)

    (valid,) = (await evaluate_adaptive_planning([case], run_case)).cases
    assert valid.status == "PASS"
    assert valid.required_deliverable_coverage == 1.0

    evidence["acceptance_criteria"] = ("The catalog shows SKU-DEMO. Checkout is ready.",)
    (no_order_id,) = (await evaluate_adaptive_planning([case], run_case)).cases
    assert no_order_id.failed_checks == ("ACCEPTANCE_CRITERIA",)

    evidence["scope_out"] = ()
    (lost_exclusion,) = (await evaluate_adaptive_planning([case], run_case)).cases
    assert set(lost_exclusion.failed_checks) == {"ACCEPTANCE_CRITERIA", "SCOPE_OUT"}

    evidence["deliverables"] = ("MVP product catalog", "Finish the MVP")
    (generic_outcome,) = (await evaluate_adaptive_planning([case], run_case)).cases
    assert generic_outcome.missing_deliverables == ("Checkout",)

    evidence["planned_titles"] = (*planned_titles, "Export as PDF (optional)")
    (optional_export,) = (await evaluate_adaptive_planning([case], run_case)).cases
    assert "FORBIDDEN_WORK" in optional_export.failed_checks


@pytest.mark.asyncio
async def test_missing_goal_rejects_a_question_about_staffing_even_with_a_goal_tag() -> None:
    from work_management_ai.evaluation.adaptive_planning import (
        AdaptiveMockRunner,
        evaluate_adaptive_planning,
        load_adaptive_cases,
    )

    case = next(case for case in load_adaptive_cases() if case.case_id == "missing-goal-en")
    (script,) = case.baseline_candidates
    question = script.decision.question
    assert question is not None
    wrong_question = question.model_copy(update={"text": "Who is available to work this Friday?"})
    script = script.model_copy(
        update={"decision": script.decision.model_copy(update={"question": wrong_question})}
    )
    case = case.model_copy(update={"baseline_candidates": (script,)})

    (result,) = (await evaluate_adaptive_planning([case], AdaptiveMockRunner(()))).cases

    assert result.outcome == "ASK_GOAL"
    assert result.persisted_effects == {"draft_versions": 0}
    assert result.status == "FAIL"
    assert result.failed_checks == ("QUESTION_FOCUS",)


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["EFFORT_REQUIRED", "DEADLINE_SCHEDULE_CONFLICT"])
async def test_two_day_deadline_requires_the_actual_dependency_conflict(code: str) -> None:
    from work_management_ai.evaluation.adaptive_planning import (
        AdaptivePlanningObservation,
        ProgressiveBaselineRunner,
        evaluate_adaptive_planning,
        load_adaptive_cases,
    )

    case = next(case for case in load_adaptive_cases() if case.case_id == "hard-constraint-en")
    observed = await ProgressiveBaselineRunner()(case)
    assert observed is not None and observed.gates["PREPARE"] is False

    async def run_case(_: object) -> AdaptivePlanningObservation:
        return observed.model_copy(
            update={
                "prepare_blocker_codes": (code,),
                "prepare_blocker_targets": ((code, ("unrelated-task",)),),
            }
        )

    (result,) = (await evaluate_adaptive_planning([case], run_case)).cases

    assert result.status == "FAIL"
    assert result.failed_checks == ("PREPARE_REASON",)


@pytest.mark.asyncio
async def test_two_day_deadline_rejects_disconnected_edges_with_the_same_task_title() -> None:
    from work_management_ai.evaluation.adaptive_planning import (
        AdaptivePlanningObservation,
        ProgressiveBaselineRunner,
        evaluate_adaptive_planning,
        load_adaptive_cases,
    )

    case = next(case for case in load_adaptive_cases() if case.case_id == "hard-constraint-en")
    observed = await ProgressiveBaselineRunner()(case)
    assert observed is not None

    async def run_case(_: object) -> AdaptivePlanningObservation:
        return observed.model_copy(
            update={
                "work_item_titles": {
                    "a": "Prepare sample",
                    "b1": "Run trial",
                    "b2": "Run trial",
                    "c": "Sign off",
                },
                "dependency_edges": (("a", "b1"), ("b2", "c")),
            }
        )

    (result,) = (await evaluate_adaptive_planning([case], run_case)).cases

    assert result.status == "FAIL"
    assert result.failed_checks == ("DEPENDENCY_CHAIN",)


@pytest.mark.asyncio
async def test_api_revision_requires_both_http_responses_on_the_changed_criterion() -> None:
    from work_management_ai.evaluation.adaptive_planning import (
        AdaptiveMockRunner,
        evaluate_adaptive_planning,
        load_adaptive_cases,
    )

    case = next(case for case in load_adaptive_cases() if case.case_id == "revise-deliverable-en")
    first, second = case.baseline_candidates
    draft = second.decision.draft
    assert draft is not None
    api, smoke = draft.tasks
    incomplete = api.model_copy(
        update={
            "acceptance_criteria": (
                "POST /orders returns HTTP 201 on success and HTTP 401 for a missing token.",
            )
        }
    )
    revised = draft.model_copy(update={"tasks": (incomplete, smoke)})
    second = second.model_copy(
        update={"decision": second.decision.model_copy(update={"draft": revised})}
    )
    case = case.model_copy(update={"baseline_candidates": (first, second)})

    (result,) = (await evaluate_adaptive_planning([case], AdaptiveMockRunner(()))).cases

    assert result.persisted_effects == {"draft_versions": 2}
    assert result.changed_ids == {"api"}
    assert result.unaffected_preservation == 1.0
    assert result.status == "FAIL"
    assert result.failed_checks == ("ACCEPTANCE_CRITERIA",)
