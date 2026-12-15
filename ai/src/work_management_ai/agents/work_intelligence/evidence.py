"""Project authorized tool results into Work Intelligence evidence."""

from collections.abc import Collection
from datetime import UTC, datetime
from uuid import NAMESPACE_URL, uuid5

from work_management_ai.agents.risk.contracts import RiskExplanationInput
from work_management_ai.agents.work_intelligence.contracts import EvidenceItem, ReadToolEnvelope
from work_management_ai.runtime.contracts import ActorReference, ContextReference, JsonValue

_TASK_LINKS = {
    "BLOCKER": ("task_id",),
    "DEPENDENCY": ("predecessor_task_id", "successor_task_id"),
}
_SCALAR_RISK_FIELDS = {
    "BLOCKER": ("text", "status", "severity", "task_id"),
    "DEPENDENCY": _TASK_LINKS["DEPENDENCY"],
}


def related_tasks(
    observations: Collection[EvidenceItem], projects: set[str]
) -> dict[str, tuple[EvidenceItem, ...]]:
    """Index observed owners and directed endpoints within one authorized result."""
    tasks: dict[str, EvidenceItem | None] = {}
    for item in observations:
        if item.resource_type == "TASK":
            key = str(item.resource_id)
            tasks[key] = None if key in tasks else item

    linked: dict[str, tuple[EvidenceItem, ...]] = {}
    for item in observations:
        keys = _TASK_LINKS.get(item.resource_type)
        if keys is None:
            continue
        endpoints: list[EvidenceItem] = []
        for field in keys:
            key = item.fields.get(field)
            task = tasks.get(key) if isinstance(key, str) else None
            if task is None:
                break
            project = task.fields.get("project_id")
            if (
                not isinstance(project, str)
                or not project
                or (projects and project not in projects)
            ):
                break
            if endpoints and endpoints[0].fields["project_id"] != project:
                break
            endpoints.append(task)
        else:
            linked[item.evidence_id] = tuple(endpoints)
    return linked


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
                    **{
                        f"{source.kind.lower()}.{index}.{field}": value
                        for index, source in enumerate(context.permitted_sources)
                        for field in _SCALAR_RISK_FIELDS.get(source.kind, ())
                        if isinstance(value := source.values.get(field), str)
                    },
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
