"""Project authorized tool results into Work Intelligence evidence."""

from collections import deque
from collections.abc import Collection
from datetime import UTC, datetime
from uuid import NAMESPACE_URL, uuid5

from work_management_ai.agents.risk.contracts import RiskExplanationInput
from work_management_ai.agents.work_intelligence.contracts import (
    WORK_EVIDENCE_LIMIT,
    EvidenceItem,
    ReadToolEnvelope,
)
from work_management_ai.runtime.contracts import ActorReference, ContextReference, JsonValue
from work_management_ai.tools.risk.contracts import RiskScoreBatchOutput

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


def select_fallback_records(
    recent: tuple[EvidenceItem, ...],
    projects: set[str] | None = None,
    *,
    limit: int = WORK_EVIDENCE_LIMIT,
    keep_graph_risks: bool = False,
) -> tuple[EvidenceItem, ...]:
    """Keep a relationship with its observed tasks or omit the whole relationship."""
    if not 1 <= limit <= WORK_EVIDENCE_LIMIT:
        raise ValueError("Invalid evidence limit")
    if len(recent) <= limit:
        return recent
    groups = related_tasks(recent, projects or set())
    graph_tasks = {
        task.evidence_id for group in groups.values() if len(group) == 2 for task in group
    }

    # Traverse only verified directed edges. A recent prerequisite outside the
    # impact path must not displace a branch reached from a known blocker.
    successors: dict[str, list[str]] = {}
    distance: dict[str, int] = {}
    for tasks in groups.values():
        source = tasks[0].evidence_id
        if len(tasks) == 2:
            successors.setdefault(source, []).append(tasks[1].evidence_id)
        elif source in graph_tasks:
            distance[source] = 0
    queue = deque(distance)
    while queue:
        source = queue.popleft()
        for target in successors.get(source, ()):
            if target not in distance:
                distance[target] = distance[source] + 1
                queue.append(target)

    if keep_graph_risks:
        # Bundle a checked assessment with its graph endpoint, after blockers.
        # An assessment alone does not establish a new source of downstream impact.
        owners = {
            (task.resource_id, task.resource_version): task
            for task in recent
            if task.evidence_id in graph_tasks and task.resource_version is not None
        }
        for row in recent:
            if row.resource_type == "RISK_CONTEXT" and row.resource_version is not None:
                owner = owners.get((row.resource_id, row.resource_version))
                if owner is not None:
                    groups[row.evidence_id] = (owner,)

    def priority(key: str) -> tuple[int, int]:
        tasks = groups[key]
        owner = tasks[0].evidence_id
        if len(tasks) == 1:
            return (0 if owner in graph_tasks else 2, 0)
        # Stable ties retain read recency, including graphs without blockers.
        return (1, distance.get(owner, len(graph_tasks)))

    keep: set[str] = set()
    for key in sorted(groups, key=priority):
        bundle = {key, *(task.evidence_id for task in groups[key])}
        if len(keep | bundle) <= limit:
            keep.update(bundle)
    for item in recent:
        if len(keep) == limit:
            break
        if item.evidence_id not in groups:
            keep.add(item.evidence_id)
    return tuple(item for item in recent if item.evidence_id in keep)


def score_evidence(output: dict[str, JsonValue]) -> tuple[EvidenceItem, ...]:
    batch = RiskScoreBatchOutput.model_validate(output)
    now = datetime.now(UTC)
    return tuple(
        EvidenceItem(
            evidence_id=f"RISK_CONTEXT:{row.task_id}:{row.fingerprint}",
            resource_type="RISK_CONTEXT",
            resource_id=row.task_id,
            resource_version=row.task_version,
            observed_at=now,
            fields={
                "score": row.score,
                "state": row.state,
                "scope": row.scope,
                "limitations": list(row.limitations),
            },
        )
        for row in batch.scores
    )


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
                    "score": context.score
                    if context.state == "READY" and context.scope == "MANAGER"
                    else None,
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
    # A task version may have both a legacy four-field binding and a newer
    # description/assignment binding. Keep their identities distinct on replay.
    binding = evidence.evidence_id
    if evidence.resource_type == "TASK" and "is_assigned" in evidence.fields:
        binding = f"work.task.v2:{binding}"
    return ContextReference(
        reference_id=uuid5(NAMESPACE_URL, binding),
        organization_id=actor.organization_id,
        resource_type=evidence.resource_type,
        resource_id=evidence.resource_id,
        version=evidence.resource_version,
        fingerprint=fingerprint,
        observed_at=evidence.observed_at,
    )
