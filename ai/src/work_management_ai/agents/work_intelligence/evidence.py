"""Project authorized tool results into Work Intelligence evidence."""

from datetime import UTC, datetime
from uuid import NAMESPACE_URL, uuid5

from work_management_ai.agents.risk.contracts import RiskExplanationInput
from work_management_ai.agents.work_intelligence.contracts import EvidenceItem, ReadToolEnvelope
from work_management_ai.runtime.contracts import ActorReference, ContextReference, JsonValue


def read_envelope(tool_id: str, output: dict[str, JsonValue]) -> ReadToolEnvelope:
    if tool_id != "risk.read":
        return ReadToolEnvelope.model_validate(output)
    context = RiskExplanationInput.model_validate(output)
    return ReadToolEnvelope(
        resolution="UNIQUE",
        evidence=(
            EvidenceItem(
                evidence_id=f"RISK_CONTEXT:{context.task_id}:{context.fingerprint}",
                resource_type="RISK_CONTEXT",
                resource_id=context.task_id,
                resource_version=context.task_version,
                observed_at=datetime.now(UTC),
                fields={
                    "score": context.score,
                    "state": context.state,
                    "scope": context.scope,
                    "rationale": context.rationale,
                    "limitations": list(context.limitations),
                    "facts": [
                        source.model_dump(mode="json") for source in context.permitted_sources
                    ],
                },
            ),
        ),
    )


def context_reference(
    evidence: EvidenceItem, actor: ActorReference, *, fingerprint: str | None = None
) -> ContextReference:
    return ContextReference(
        reference_id=uuid5(NAMESPACE_URL, evidence.evidence_id),
        organization_id=actor.organization_id,
        resource_type=evidence.resource_type,
        resource_id=evidence.resource_id,
        version=evidence.resource_version,
        fingerprint=fingerprint,
        observed_at=evidence.observed_at,
    )
