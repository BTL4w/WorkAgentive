"""Coverage is a gate: missing boundary evidence and omitted locales cannot pass."""

import json
from pathlib import Path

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
    assert report.mock["baseline"].cases
    candidate = report.mock["candidate"]

    for locale in ("vi", "en"):
        scoped = next(
            case for case in candidate.cases if case.case_id == f"revise-deliverable-{locale}"
        )
        assert scoped.status == "PASS" and scoped.unaffected_preservation == 1
        assert scoped.changed_ids == {"api"} and scoped.preserved_draft_id
        assert scoped.loaded_skills == ("construct_project_plan@1", "maintain_project_plan@1")
        ablation = next(
            case for case in report.mock["without_maintain"].cases if case.case_id == scoped.case_id
        )
        assert ablation.loaded_skills == ("construct_project_plan@1",)
        assert ablation.input_tokens is None
