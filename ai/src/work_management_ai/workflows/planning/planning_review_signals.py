"""Versioned, read-only review suggestions based on current Specialist evidence."""

from datetime import datetime
from hashlib import sha256
from typing import Literal, Self
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import Field, model_validator

from work_management_ai.agents.risk.contracts import RiskExplanationInput
from work_management_ai.runtime.contracts import ContextReference, PublicEvidenceReference
from work_management_ai.schemas.progressive_planning import StrictPlanningModel
from work_management_ai.workflows.planning.planning_assessment import (
    AssessedOutlineSource,
    PlanningEvidenceSource,
)

REVIEW_SIGNAL_RESOURCE = "PLANNING_REVIEW_SIGNAL"


class PlanningReviewSignal(StrictPlanningModel):
    schema_version: Literal["planning-review-signal.v1"] = "planning-review-signal.v1"
    organization_id: UUID
    project_id: UUID
    project_version: int = Field(ge=1)
    outline_source: AssessedOutlineSource
    task_id: UUID
    task_version: int = Field(ge=1)
    evidence: PlanningEvidenceSource
    evidence_fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")
    blocker_source_id: str = Field(min_length=1, max_length=150)
    reason: Literal["HIGH_RISK_OPEN_BLOCKER"] = "HIGH_RISK_OPEN_BLOCKER"


class ReviewSuggestion(StrictPlanningModel):
    suggestion_id: UUID
    signal: PlanningReviewSignal

    @property
    def evidence_fingerprint(self) -> str:
        return sha256(self.signal.model_dump_json().encode()).hexdigest()

    def reference(self) -> ContextReference:
        return ContextReference(
            reference_id=self.suggestion_id,
            organization_id=self.signal.organization_id,
            resource_type=REVIEW_SIGNAL_RESOURCE,
            resource_id=self.signal.task_id,
            version=self.signal.task_version,
            fingerprint=self.evidence_fingerprint,
            observed_at=self.signal.evidence.observed_at,
        )

    def public_reference(self) -> PublicEvidenceReference:
        return PublicEvidenceReference(
            evidence_id=str(self.suggestion_id),
            resource_type=REVIEW_SIGNAL_RESOURCE,
            resource_id=self.signal.task_id,
            version=self.signal.task_version,
        )


class ReviewSignalResult(StrictPlanningModel):
    status: Literal["UNKNOWN", "NO_SUGGESTION", "SUGGESTED"]
    suggestion: ReviewSuggestion | None = None

    @model_validator(mode="after")
    def require_matching_status(self) -> Self:
        if (self.status == "SUGGESTED") != (self.suggestion is not None):
            raise ValueError("review suggestion must match the result status")
        return self


def review_risk_context(
    context: RiskExplanationInput,
    *,
    organization_id: UUID,
    project_id: UUID,
    project_version: int,
    outline_source: AssessedOutlineSource | None,
    observed_at: datetime | None,
    task_open: bool,
) -> ReviewSignalResult:
    """Evaluate a verified Risk snapshot and an authorized Project projection."""
    if (
        context.scope != "MANAGER"
        or context.state != "READY"
        or context.risk_assessment_id is None
        or observed_at is None
    ):
        return ReviewSignalResult(status="UNKNOWN")
    if not task_open or outline_source is None or context.band != "HIGH":
        return ReviewSignalResult(status="NO_SUGGESTION")
    cited = {
        source_id
        for observation in context.observations
        if observation.id.startswith("observation:")
        for source_id in observation.source_ids
    }
    blocker_id = min(
        (
            item.id
            for item in context.permitted_sources
            if item.id in cited
            and item.kind == "BLOCKER"
            and item.values.get("severity") in ("HIGH", "CRITICAL")
            and item.values.get("status") in ("OPEN", "ACKNOWLEDGED")
        ),
        default=None,
    )
    if blocker_id is None:
        return ReviewSignalResult(status="NO_SUGGESTION")
    signal = PlanningReviewSignal(
        organization_id=organization_id,
        project_id=project_id,
        project_version=project_version,
        outline_source=outline_source,
        task_id=context.task_id,
        task_version=context.task_version,
        evidence=PlanningEvidenceSource(
            resource_type="RISK_ASSESSMENT",
            resource_id=context.risk_assessment_id,
            resource_version=context.version,
            observed_at=observed_at,
        ),
        evidence_fingerprint=context.fingerprint,
        blocker_source_id=blocker_id,
    )
    digest = sha256(signal.model_dump_json().encode()).hexdigest()
    return ReviewSignalResult(
        status="SUGGESTED",
        suggestion=ReviewSuggestion(
            suggestion_id=uuid5(NAMESPACE_URL, f"planning-review-signal:{digest}"),
            signal=signal,
        ),
    )
