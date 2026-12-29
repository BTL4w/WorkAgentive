"""Isolated Orchid reads. No production registration, storage or network."""

import json
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from uuid import UUID

from pydantic import ValidationError

from work_management_ai.agents.work_intelligence.contracts import EvidenceItem, ReadToolEnvelope
from work_management_ai.agents.work_intelligence.evidence import (
    context_reference,
    read_envelope,
    score_evidence,
)
from work_management_ai.agents.work_intelligence.tests.test_harness import (
    _evidence,  # pyright: ignore[reportPrivateUsage]
)
from work_management_ai.runtime.contracts import (
    ActorReference,
    AgentHandoffV2,
    ContextReference,
    ToolExecutionRequest,
    ToolExecutionResult,
)
from work_management_ai.tools.risk.contracts import (
    RiskReadInput,
    RiskScore,
    RiskScoreBatchInput,
    RiskScoreBatchOutput,
    RiskToolOutput,
)
from work_management_ai.tools.work.read_blockers.contracts import ReadBlockersInput
from work_management_ai.tools.work.read_dependency_graph.contracts import ReadDependencyGraphInput
from work_management_ai.tools.work.read_my_tasks.contracts import ReadMyTasksInput
from work_management_ai.tools.work.read_project_tasks.contracts import ReadProjectTasksInput
from work_management_ai.tools.work.read_resource.contracts import ReadResourceInput
from work_management_ai.tools.work.search_tasks.contracts import SearchTasksInput

_IDS = [
    UUID(item.split(":")[1])
    for item in json.loads(Path(__file__).with_name("orchid-ids.json").read_text())
]
PROJECT = _evidence(
    "PROJECT", resource_id=UUID("e85731a7-e11c-4cb4-85ab-2af11ac9967b"), fields={"name": "Orchid"}
)
TASKS = tuple(
    _evidence(
        "TASK",
        resource_id=key,
        fields={
            "project_id": str(PROJECT.resource_id),
            "title": f"Package {i}" if i else "Milestone",
            "status": "TO_DO",
        },
    )
    for i, key in enumerate(_IDS[:8])
)
LINKS = ((1, 0), (2, 1), (3, 2), (5, 4), (6, 5), (7, 6), (4, 0))
EDGES = tuple(
    _evidence(
        "DEPENDENCY",
        resource_id=key,
        fields={
            "predecessor_task_id": str(TASKS[a].resource_id),
            "successor_task_id": str(TASKS[b].resource_id),
        },
    )
    for key, (a, b) in zip(_IDS[8:], LINKS, strict=True)
)


@dataclass(frozen=True)
class ProjectRecords:
    project: EvidenceItem
    tasks: tuple[EvidenceItem, ...]
    edges: tuple[EvidenceItem, ...]
    blockers: tuple[EvidenceItem, ...] = ()


def _ok(output: ReadToolEnvelope | RiskToolOutput | RiskScoreBatchOutput) -> ToolExecutionResult:
    return ToolExecutionResult(status="SUCCEEDED", typed_output=output.model_dump(mode="json"))


def _reject(code: str) -> ToolExecutionResult:
    return ToolExecutionResult(status="REJECTED", typed_output={}, safe_error_code=code)


def _graph(
    query: ReadDependencyGraphInput,
    edges: tuple[EvidenceItem, ...],
    tasks: dict[UUID, EvidenceItem],
) -> ReadToolEnvelope:
    endpoints = {
        e.resource_id: (
            UUID(str(e.fields["predecessor_task_id"])),
            UUID(str(e.fields["successor_task_id"])),
        )
        for e in edges
    }
    # Mirror ManualPlanningService.dependency_graph and repository order by edge UUID.
    stop = query.page * query.limit
    frontier = {query.task_id}
    visited = frontier.copy()
    found: dict[UUID, EvidenceItem] = {}
    limited = False
    for depth in range(query.max_depth + 1):
        layer: list[EvidenceItem] = []
        for edge in sorted(edges, key=lambda e: e.resource_id):
            if edge.resource_id in found:
                continue
            pred, succ = endpoints[edge.resource_id]
            if (query.direction != "DOWNSTREAM" and succ in frontier) or (
                query.direction != "UPSTREAM" and pred in frontier
            ):
                layer.append(edge)
        if depth == query.max_depth:
            limited = bool(layer)
            break
        if not layer:
            break
        found.update((e.resource_id, e) for e in layer)
        if len(found) > stop:
            break
        frontier = {v for e in layer for v in endpoints[e.resource_id]} - visited
        visited.update(frontier)
    page = list(found.values())[stop - query.limit : stop]
    nodes = {query.task_id: tasks[query.task_id]}
    for edge in page:
        for key in endpoints[edge.resource_id]:
            nodes[key] = tasks[key]
    more = len(found) > stop
    return ReadToolEnvelope(
        resolution="UNIQUE",
        evidence=(*nodes.values(), *page),
        next_page=query.page + 1 if more and query.page < 8 else None,
        depth_limited=limited,
        page_limited=more and query.page == 8,
    )


_ORCHID = ProjectRecords(PROJECT, TASKS, EDGES)


def _risk_snapshot(task: EvidenceItem) -> RiskToolOutput:
    assert task.resource_version is not None
    return RiskToolOutput(
        task_id=task.resource_id,
        task_version=task.resource_version,
        risk_assessment_id=None,
        version=1,
        fingerprint=sha256(task.evidence_id.encode()).hexdigest(),
        state="UNAVAILABLE",
        score=None,
        band=None,
        scope="MANAGER",
        permitted_sources=(),
        observations=(),
        rationale="",
        limitations=("No stored assessment.",),
        recommendations=(),
        affected_week_ids=(),
    )


class OrchidReads:
    def __init__(
        self,
        actor: ActorReference,
        records: ProjectRecords = _ORCHID,
        *,
        prior_reads: tuple[ContextReference, ...] = (),
        task_fingerprints: bool = False,
    ):
        self.task_fingerprints = task_fingerprints
        self.records = records
        self.tasks = {t.resource_id: t for t in records.tasks}
        self.actor = actor
        self.project_ref = context_reference(records.project, actor)
        self._observed = {self.project_ref.reference_id: self.project_ref}
        self._observed.update((ref.reference_id, ref) for ref in prior_reads)
        self.requests: list[ToolExecutionRequest] = []
        self.delivered: dict[str, EvidenceItem] = {}
        self.scope_ok = True
        self.graph_queries: list[ReadDependencyGraphInput] = []

    async def verify(self, handoff: AgentHandoffV2) -> None:
        if handoff.actor != self.actor or not handoff.context_references:
            raise ValueError("WORK_CONTEXT_CHANGED")
        for ref in handoff.context_references:
            observed = self._observed.get(ref.reference_id)
            if observed is None or not observed.same_observation(ref):
                raise ValueError("WORK_CONTEXT_CHANGED")

    def _outside(self) -> ToolExecutionResult:
        self.scope_ok = False
        return _ok(ReadToolEnvelope(resolution="NOT_FOUND", evidence=()))

    async def execute(self, request: ToolExecutionRequest) -> ToolExecutionResult:
        self.requests.append(request)
        if request.actor != self.actor or request.tool_version != "1.0.0":
            self.scope_ok = False
            return _reject("TOOL_NOT_ALLOWED")
        try:
            result = self._read(request)
        except ValidationError:
            return _reject("TOOL_INPUT_INVALID")
        if result.status == "SUCCEEDED":
            items = (
                score_evidence(result.typed_output)
                if request.tool_id == "risk.read" and "task_ids" in request.typed_input
                else read_envelope(request.tool_id, result.typed_output).evidence
            )
            refs: list[ContextReference] = []
            for item in items:
                fingerprint = None
                if request.tool_id == "risk.read":
                    fingerprint = item.evidence_id.rsplit(":", 1)[1]
                else:
                    self.delivered[item.evidence_id] = item
                    if self.task_fingerprints and item.resource_type == "TASK":
                        payload = json.dumps(
                            item.fields, ensure_ascii=False, separators=(",", ":"), sort_keys=True
                        )
                        fingerprint = sha256(payload.encode()).hexdigest()
                ref = context_reference(item, self.actor, fingerprint=fingerprint)
                self._observed[ref.reference_id] = ref
                if self.task_fingerprints and item.resource_type == "TASK":
                    refs.append(ref.model_copy(update={"reference_id": item.resource_id}))
            if refs:
                result = result.model_copy(update={"evidence": tuple(refs)})
        return result

    def _read(self, request: ToolExecutionRequest) -> ToolExecutionResult:
        args = request.typed_input
        tool = request.tool_id
        if tool == "risk.read":
            risk = RiskReadInput.model_validate(args).root
            if isinstance(risk, RiskScoreBatchInput):
                if not self.tasks.keys() >= set(risk.task_ids):
                    self.scope_ok = False
                    return _reject("RISK_CONTEXT_CHANGED")
                return _ok(
                    RiskScoreBatchOutput(
                        scores=tuple(
                            RiskScore.model_validate(
                                _risk_snapshot(self.tasks[key]), from_attributes=True
                            )
                            for key in risk.task_ids
                        )
                    )
                )
            task = next(
                (t for t in self.records.tasks if str(t.resource_id) == risk.task_reference), None
            )
            if task is None:
                self.scope_ok = False
                return _reject("RISK_CONTEXT_CHANGED")
            snapshot = _risk_snapshot(task)
            if risk.expected_fingerprint not in (None, snapshot.fingerprint):
                return _reject("RISK_CONTEXT_CHANGED")
            return _ok(snapshot)
        if tool == "work.read_resource":
            ref = ReadResourceInput.model_validate(args).root
            for item in (self.records.project, *self.records.tasks, *self.records.edges):
                if ref.resource_type == item.resource_type and (
                    ref.reference == str(item.resource_id)
                    or (item.resource_type == "TASK" and ref.reference == item.fields["title"])
                ):
                    return _ok(ReadToolEnvelope(resolution="UNIQUE", evidence=(item,)))
            return self._outside()
        if tool in {"work.read_project_dependencies", "work.read_project_blockers"}:
            if args.get("project_id") != str(self.records.project.resource_id):
                return self._outside()
            page = int(str(args.get("page", 1)))
            if tool == "work.read_project_dependencies":
                rows, size = self.records.edges, 12
            else:
                rows = tuple(
                    row
                    for row in self.records.blockers
                    if args.get("status", "ALL") in ("ALL", row.fields["status"])
                )
                size = 3
            selected = rows[(page - 1) * size : page * size]
            ids = {
                value
                for row in selected
                for field in ("task_id", "predecessor_task_id", "successor_task_id")
                if isinstance(value := row.fields.get(field), str)
            }
            endpoints = tuple(t for t in self.records.tasks if str(t.resource_id) in ids)
            return _ok(
                ReadToolEnvelope(
                    resolution="UNIQUE",
                    evidence=(*endpoints, *selected),
                    next_page=page + 1 if page * size < len(rows) else None,
                )
            )
        if tool == "work.read_dependency_graph":
            graph = ReadDependencyGraphInput.model_validate(args)
            if graph.task_id not in self.tasks:
                return self._outside()
            self.graph_queries.append(graph)
            return _ok(_graph(graph, self.records.edges, self.tasks))
        if tool in {"work.read_project_tasks", "work.search_tasks"}:
            query = (
                SearchTasksInput.model_validate(args)
                if tool == "work.search_tasks"
                else ReadProjectTasksInput.model_validate(args)
            )
            if query.project_id != self.records.project.resource_id:
                return self._outside()
            tasks = () if query.assigned_to_me else self.records.tasks
            if isinstance(query, SearchTasksInput):
                title = query.title.casefold()
                tasks = tuple(t for t in tasks if title in str(t.fields["title"]).casefold())
                limit = 10
            else:
                limit = query.limit
            stop = query.page * limit
            items = tasks[stop - limit : stop]
            envelope = ReadToolEnvelope(
                resolution="UNIQUE",
                evidence=items,
                next_page=query.page + 1 if stop < len(tasks) else None,
            )
            if isinstance(query, SearchTasksInput) and len(items) != 1:
                return _ok(
                    ReadToolEnvelope(
                        resolution="AMBIGUOUS" if items else "NOT_FOUND", evidence=items
                    )
                )
            return _ok(envelope)
        if tool == "work.read_blockers":
            filters = ReadBlockersInput.model_validate(args)
            if filters.task_id not in self.tasks:
                return self._outside()
            matches = tuple(
                item
                for item in self.records.blockers
                if item.fields.get("task_id") == str(filters.task_id)
                and not item.fields.get("archived")
                and filters.status in ("ALL", item.fields.get("status"))
            )
            end = filters.page * 3
            return _ok(
                ReadToolEnvelope(
                    resolution="UNIQUE",
                    evidence=matches[end - 3 : end],
                    next_page=filters.page + 1 if end < len(matches) else None,
                )
            )
        elif tool == "work.read_my_tasks":
            ReadMyTasksInput.model_validate(args)
        else:
            return _reject("TOOL_NOT_ALLOWED")
        return _ok(ReadToolEnvelope(resolution="UNIQUE", evidence=()))
