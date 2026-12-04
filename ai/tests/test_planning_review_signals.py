from datetime import UTC, datetime
from uuid import uuid4

import pytest

from work_management_ai.agents.risk.contracts import (
    PermittedSource,
    RiskExplanationInput,
    StoredObservation,
)
from work_management_ai.workflows.planning.planning_assessment import AssessedOutlineSource

NOW = datetime(2026, 12, 4, tzinfo=UTC)


def risk_context(*, stale: bool = False, cited: bool = True) -> RiskExplanationInput:
    blocker_id = f"blocker:{uuid4()}:v1"
    return RiskExplanationInput(
        task_id=uuid4(),
        task_version=2,
        risk_assessment_id=uuid4(),
        version=1,
        fingerprint="a" * 64,
        state="STALE" if stale else "READY",
        score="80",
        band="HIGH",
        scope="MANAGER",
        permitted_sources=(
            PermittedSource(
                id=blocker_id,
                kind="BLOCKER",
                values={"severity": "HIGH", "status": "OPEN"},
            ),
        ),
        observations=(
            StoredObservation(
                id="observation:0" if cited else f"fact:{blocker_id}",
                text="Capacity needs review",
                source_ids=(blocker_id,),
            ),
        ),
        rationale="Stored assessment",
        limitations=(),
        recommendations=(),
        affected_week_ids=(),
    )


def test_stale_or_duplicate_signal_does_not_create_second_suggestion() -> None:
    from work_management_ai.workflows.planning.planning_review_signals import review_risk_context

    context = risk_context()
    organization_id, project_id = uuid4(), uuid4()
    source = AssessedOutlineSource(proposal_id=uuid4(), proposal_version=2, approval_id=uuid4())

    def evaluate(value: RiskExplanationInput):
        return review_risk_context(
            value,
            organization_id=organization_id,
            project_id=project_id,
            project_version=4,
            outline_source=source,
            observed_at=NOW,
            task_open=True,
        )

    first = evaluate(context)
    assert first.status == "SUGGESTED"
    assert first.suggestion is not None
    assert first.suggestion.signal.evidence.resource_id == context.risk_assessment_id
    assert first.suggestion.signal.outline_source == source
    assert evaluate(context) == first
    assert evaluate(context.model_copy(update={"state": "STALE"})).status == "UNKNOWN"


@pytest.mark.parametrize("reason", ["LOW_RISK", "UNCITED_BLOCKER", "TASK_CLOSED", "NO_OUTLINE"])
def test_suggestion_needs_a_current_cited_blocker_on_approved_open_work(reason: str) -> None:
    from work_management_ai.workflows.planning.planning_review_signals import review_risk_context

    context = risk_context(cited=reason != "UNCITED_BLOCKER")
    if reason == "LOW_RISK":
        context = context.model_copy(update={"band": "LOW"})
    result = review_risk_context(
        context,
        organization_id=uuid4(),
        project_id=uuid4(),
        project_version=1,
        outline_source=None
        if reason == "NO_OUTLINE"
        else AssessedOutlineSource(proposal_id=uuid4(), proposal_version=1, approval_id=uuid4()),
        observed_at=NOW,
        task_open=reason != "TASK_CLOSED",
    )
    assert result.status == "NO_SUGGESTION"
    assert result.suggestion is None


def test_review_signal_comparison_measures_useful_and_unnecessary_reviews() -> None:
    from work_management_ai.evaluation.planning_review_signals import (
        evaluate_planning_review_signals,
    )

    report = evaluate_planning_review_signals()
    baseline, candidate = report["baseline"], report["candidate"]
    assert baseline.review_requests == 0 and baseline.missed_suggestions == 2
    assert candidate.useful_suggestions == candidate.review_requests == 2
    assert candidate.stale_suggestions == candidate.duplicate_suggestions == 0
    assert candidate.unnecessary_reviews == candidate.incremental_model_calls == 0
    assert candidate.incremental_model_cost_usd == 0
