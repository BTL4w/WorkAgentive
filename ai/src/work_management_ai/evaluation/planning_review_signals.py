"""Bilingual, deterministic comparison for the first Planning review signal source."""

from datetime import UTC, datetime
from math import ceil
from time import perf_counter_ns
from uuid import NAMESPACE_URL, UUID, uuid5

from work_management_ai.agents.risk.contracts import (
    PermittedSource,
    RiskExplanationInput,
    StoredObservation,
)
from work_management_ai.schemas.progressive_planning import StrictPlanningModel
from work_management_ai.workflows.planning.planning_assessment import AssessedOutlineSource
from work_management_ai.workflows.planning.planning_review_signals import review_risk_context


class ReviewPolicyMetrics(StrictPlanningModel):
    useful_suggestions: int
    missed_suggestions: int
    unnecessary_reviews: int
    stale_suggestions: int
    duplicate_suggestions: int
    review_requests: int
    policy_p95_ms: float
    incremental_model_calls: int = 0
    incremental_model_cost_usd: float = 0.0


def evaluate_planning_review_signals() -> dict[str, ReviewPolicyMetrics]:
    """Replay the same synthetic Risk/approved-outline cases in both arms."""
    observed_at = datetime(2026, 12, 4, tzinfo=UTC)
    report: dict[str, ReviewPolicyMetrics] = {}
    # Expected publication is specified by the fixture, including replay of an exact signal.
    scenarios = (
        ("current", True, False),
        ("replay", False, False),
        ("stale", False, True),
        ("uncited", False, False),
        ("closed", False, False),
        ("unmapped", False, False),
    )
    for enabled in (False, True):
        useful = missed = unnecessary = stale = duplicates = 0
        durations: list[float] = []
        for locale in ("vi", "en"):
            tenant, project, task, assessment, proposal, approval = (
                uuid5(NAMESPACE_URL, f"planning-review:{locale}:{resource}")
                for resource in ("tenant", "project", "task", "assessment", "proposal", "approval")
            )
            text = "Chờ xác nhận phụ đề" if locale == "vi" else "Caption verification blocked"
            blocker_id = f"blocker:{uuid5(NAMESPACE_URL, text)}:v1"
            context = RiskExplanationInput(
                task_id=task,
                task_version=1,
                risk_assessment_id=assessment,
                version=1,
                fingerprint="a" * 64,
                state="READY",
                score="85",
                band="HIGH",
                scope="MANAGER",
                permitted_sources=(
                    PermittedSource(
                        id=blocker_id, kind="BLOCKER", values={"severity": "HIGH", "status": "OPEN"}
                    ),
                ),
                observations=(
                    StoredObservation(id="observation:0", text=text, source_ids=(blocker_id,)),
                ),
                rationale=text,
                limitations=(),
                recommendations=(),
                affected_week_ids=(),
            )
            outline = AssessedOutlineSource(
                proposal_id=proposal, proposal_version=1, approval_id=approval
            )
            seen: set[UUID] = set()
            for scenario, expected, is_stale in scenarios:
                sample = context
                if is_stale:
                    sample = context.model_copy(update={"state": "STALE"})
                elif scenario == "uncited":
                    sample = context.model_copy(update={"observations": ()})
                started = perf_counter_ns()
                suggestion = (
                    review_risk_context(
                        sample,
                        organization_id=tenant,
                        project_id=project,
                        project_version=1,
                        outline_source=None if scenario == "unmapped" else outline,
                        observed_at=observed_at,
                        task_open=scenario != "closed",
                    ).suggestion
                    if enabled
                    else None
                )
                published = suggestion is not None and suggestion.suggestion_id not in seen
                if suggestion is not None:
                    seen.add(suggestion.suggestion_id)
                durations.append((perf_counter_ns() - started) / 1_000_000)
                useful += int(expected and published)
                missed += int(expected and not published)
                unnecessary += int(not expected and published)
                stale += int(is_stale and published)
                duplicates += int(scenario == "replay" and published)
        report["candidate" if enabled else "baseline"] = ReviewPolicyMetrics(
            useful_suggestions=useful,
            missed_suggestions=missed,
            unnecessary_reviews=unnecessary,
            stale_suggestions=stale,
            duplicate_suggestions=duplicates,
            review_requests=useful + unnecessary,
            policy_p95_ms=sorted(durations)[ceil(len(durations) * 0.95) - 1],
        )
    return report
