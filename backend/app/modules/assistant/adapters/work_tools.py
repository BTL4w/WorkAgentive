"""Read-only adapters from Agent Tools to Work application services.

This module intentionally contains no SQLAlchemy imports.  It re-resolves the
worker actor and then uses the same application services as the manual product.
"""

import json
from collections.abc import Mapping
from datetime import UTC, datetime
from hashlib import sha256
from typing import Literal, Protocol, cast
from uuid import NAMESPACE_URL, UUID, uuid5

from app.modules.assistant.application.ports import (
    AssistantTransaction,
    AssistantTransactionFactory,
)
from app.modules.assistant.domain.models import (
    AssistantJob,
    AssistantJobClaimLost,
    InvocationStatus,
    ToolInvocation,
)
from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.organization.domain.roles import MembershipRole
from app.modules.planning_runs.domain.live_plan_change import DeliverableProgress
from app.modules.planning_runs.domain.models import (
    PlanningRunForbiddenError,
    PlanningRunNotFoundError,
)
from app.modules.progress.application.blocker_service import BlockerService
from app.modules.progress.domain.blockers import Blocker, BlockerError, BlockerTransition
from app.modules.work.application.project_service import ProjectService
from app.modules.work.application.task_service import TaskService
from app.modules.work.domain.projects import Project, ProjectNotFoundError
from app.modules.work.domain.tasks import Task, TaskNotFoundError, TaskStatus
from app.modules.work.planning.application.manual_service import (
    ManualPlanningService,
    PlanningNotFoundError,
)
from app.modules.work.planning.domain.dependencies import TaskDependency
from work_management_ai.agents.work_intelligence.contracts import EvidenceItem, ReadToolEnvelope
from work_management_ai.runtime.contracts import (
    ActorReference,
    ContextReference,
    JsonValue,
    ToolExecutionRequest,
    ToolExecutionResult,
    ToolExecutorPort,
)
from work_management_ai.runtime.tool_registry import ToolRegistry, ToolRegistryError
from work_management_ai.tools.work.project_scope import allows_project_read
from work_management_ai.tools.work.read_blockers.contracts import ReadBlockersInput
from work_management_ai.tools.work.read_dependency_graph.contracts import ReadDependencyGraphInput
from work_management_ai.tools.work.read_my_tasks.contracts import ReadMyTasksInput
from work_management_ai.tools.work.read_project_blockers.contracts import ReadProjectBlockersInput
from work_management_ai.tools.work.read_project_dependencies.contracts import (
    ReadProjectDependenciesInput,
)
from work_management_ai.tools.work.read_project_tasks.contracts import (
    ReadProjectTasksInput,
    ReadProjectTasksOutput,
)
from work_management_ai.tools.work.read_resource.contracts import ReadResourceInput
from work_management_ai.tools.work.recall_evidence.contracts import RecallEvidenceInput
from work_management_ai.tools.work.search_tasks.contracts import SearchTasksInput
from work_management_ai.tracing import trace_span


def _fingerprint(value: object) -> str:
    payload = json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return sha256(payload.encode()).hexdigest()


class CurrentActorResolverPort(Protocol):
    async def resolve(
        self, *, organization_id: UUID, membership_id: UUID
    ) -> AuthenticatedActor | None: ...


class ProjectProgressReader(Protocol):
    async def read_deliverable_progress(
        self, *, actor: AuthenticatedActor, project_id: UUID
    ) -> DeliverableProgress: ...


class ToolReplayValidator(Protocol):
    async def revalidate_cached(
        self, request: ToolExecutionRequest, result: ToolExecutionResult
    ) -> ToolExecutionResult: ...


class RecordingToolExecutor:
    """Persist a stable Tool-call identity and replay its terminal safe result."""

    def __init__(
        self,
        *,
        transaction_factory: AssistantTransactionFactory,
        tool_registry: ToolRegistry,
        backend: ToolExecutorPort,
        replay_validator: ToolReplayValidator | None = None,
        job_claim: AssistantJob | None = None,
    ) -> None:
        self._transactions = transaction_factory
        self._registry = tool_registry
        self._backend = backend
        self._replay_validator = replay_validator
        self._job_claim = job_claim

    async def _web_claim(
        self, transaction: AssistantTransaction, request: ToolExecutionRequest
    ) -> bool:
        # Repository owns SQL and atomically fences publication in this transaction.
        if (
            self._job_claim is None
            or self._job_claim.organization_id != request.actor.organization_id
            or self._job_claim.requester_membership_id != request.actor.membership_id
        ):
            return False
        repository = transaction.repository
        try:
            await repository.assert_job_claim(job=self._job_claim)
            run = await repository.get_agent_run(
                organization_id=request.actor.organization_id, run_id=request.agent_run_id
            )
            return (
                run is not None and run.orchestration_run_id == self._job_claim.orchestration_run_id
            )
        except (AssistantJobClaimLost, ValueError):
            return False

    async def execute(self, request: ToolExecutionRequest) -> ToolExecutionResult:
        try:
            major = request.tool_version.split(".", maxsplit=1)[0]
            registered = self._registry.resolve(f"{request.tool_id}@{major}")
            tool_id, tool_version = registered.manifest.name, registered.manifest.version
        except ToolRegistryError:
            # Rejected names are untrusted content, not trace-safe identifiers.
            tool_id, tool_version = None, None
        async with trace_span(
            "tool",
            organization_id=request.actor.organization_id,
            agent_run_id=request.agent_run_id,
            tool_id=tool_id,
            tool_version=tool_version,
        ) as span:
            if tool_id is not None:
                span.capture_inputs({"typed_input": request.typed_input})
            result = await self._execute(request)
            span.capture_outputs({"typed_output": result.typed_output})
            span.set_status(result.status)
            return result

    async def _execute(self, request: ToolExecutionRequest) -> ToolExecutionResult:
        major = request.tool_version.split(".", maxsplit=1)[0]
        try:
            registered = self._registry.resolve(f"{request.tool_id}@{major}")
        except ToolRegistryError:
            return ToolExecutionResult(
                status="REJECTED", typed_output={}, safe_error_code="TOOL_NOT_ALLOWED"
            )
        if request.tool_id.startswith("web.") and self._replay_validator is None:
            return ToolExecutionResult(
                status="REJECTED",
                typed_output={},
                safe_error_code="RETRIEVAL_REVALIDATION_REQUIRED",
            )
        async with self._transactions(request.actor.organization_id) as transaction:
            if request.tool_id.startswith("web.") and not await self._web_claim(
                transaction, request
            ):
                return ToolExecutionResult(
                    status="REJECTED", typed_output={}, safe_error_code="RETRIEVAL_JOB_CLAIM_LOST"
                )
            invocation = await transaction.repository.get_tool_invocation(
                organization_id=request.actor.organization_id,
                agent_run_id=request.agent_run_id,
                dedupe_key=request.call_id,
            )
            if invocation is None:
                invocation = ToolInvocation(
                    id=uuid5(
                        NAMESPACE_URL,
                        f"tool:{request.agent_run_id}:{request.call_id}",
                    ),
                    organization_id=request.actor.organization_id,
                    agent_run_id=request.agent_run_id,
                    tool_id=request.tool_id,
                    tool_version=request.tool_version,
                    risk_level=registered.manifest.risk_level.value,
                    typed_input=cast(dict[str, object], request.typed_input),
                    typed_output=None,
                    context_references=(),
                    status=InvocationStatus.RUNNING,
                    idempotency_key=request.idempotency_key,
                    dedupe_key=request.call_id,
                    safe_error_code=None,
                )
                await transaction.repository.append_tool_invocation(invocation=invocation)
            elif not self._same_request(invocation, request):
                await transaction.commit()
                return ToolExecutionResult(
                    status="REJECTED",
                    typed_output={},
                    safe_error_code="TOOL_INVOCATION_IDENTITY_CONFLICT",
                )
            elif invocation.status.is_terminal:
                await transaction.commit()
                if request.tool_id.startswith("web."):
                    if self._replay_validator is None:
                        return ToolExecutionResult(
                            status="REJECTED",
                            typed_output={},
                            safe_error_code="RETRIEVAL_REVALIDATION_REQUIRED",
                        )
                    return await self._replay_validator.revalidate_cached(
                        request,
                        ToolExecutionResult(
                            status=cast(
                                Literal["SUCCEEDED", "REJECTED", "FAILED"], invocation.status.value
                            ),
                            typed_output=cast(dict[str, JsonValue], invocation.typed_output or {}),
                            evidence=tuple(
                                ContextReference.model_validate(value)
                                for value in invocation.context_references
                            ),
                            safe_error_code=invocation.safe_error_code,
                        ),
                    )
                if (
                    request.locked_project is not None
                    or request.tool_id
                    in {
                        "risk.read",
                        "automation.preview",
                        "reporting.read",
                        "reporting.chat",
                        "work.recall_evidence",
                        "work.search_tasks",
                        "work.read_project_dependencies",
                        "work.read_project_blockers",
                        "work.read_dependency_graph",
                        "work.read_blockers",
                        "work.read_project_tasks",
                    }
                    or (
                        request.tool_id == "work.read_resource"
                        and request.typed_input.get("resource_type") == "PROJECT"
                    )
                ):
                    # Read replay is operationally idempotent, never cached authority.
                    return await self._backend.execute(request)
                return ToolExecutionResult(
                    status=cast(str, invocation.status.value),  # type: ignore[arg-type]
                    typed_output=cast(dict[str, JsonValue], invocation.typed_output or {}),
                    evidence=tuple(
                        ContextReference.model_validate(value)
                        for value in invocation.context_references
                    ),
                    safe_error_code=invocation.safe_error_code,
                )
            await transaction.commit()

        try:
            result = await self._backend.execute(request)
        except Exception:
            result = ToolExecutionResult(
                status="FAILED",
                typed_output={},
                safe_error_code="TOOL_EXECUTION_FAILED",
            )
        if (
            request.tool_id.startswith("web.")
            and self._replay_validator is not None
            and result.safe_error_code != "RETRIEVAL_ATTEMPT_IN_PROGRESS"
        ):
            result = await self._replay_validator.revalidate_cached(request, result)
        async with self._transactions(request.actor.organization_id) as transaction:
            if request.tool_id.startswith("web."):
                if result.safe_error_code == "RETRIEVAL_ATTEMPT_IN_PROGRESS":
                    return result
                if not await self._web_claim(transaction, request):
                    return ToolExecutionResult(
                        status="REJECTED",
                        typed_output={},
                        safe_error_code="RETRIEVAL_JOB_CLAIM_LOST",
                    )
            await transaction.repository.finish_tool_invocation(
                organization_id=request.actor.organization_id,
                invocation_id=invocation.id,
                status=result.status,
                typed_output=cast(dict[str, object], result.typed_output),
                context_references=tuple(
                    cast(dict[str, object], item.model_dump(mode="json"))
                    for item in result.evidence
                ),
                safe_error_code=result.safe_error_code,
            )
            await transaction.commit()
        return result

    @staticmethod
    def _same_request(invocation: ToolInvocation, request: ToolExecutionRequest) -> bool:
        return (
            invocation.tool_id == request.tool_id
            and invocation.tool_version == request.tool_version
            and invocation.typed_input == request.typed_input
            and invocation.idempotency_key == request.idempotency_key
        )


def _task_evidence(task: Task) -> EvidenceItem:
    # Keep the same task snapshot across list, graph and revalidation reads.
    description = task.description
    omitted = description is not None and len(description) > 300
    return EvidenceItem(
        evidence_id=f"TASK:{task.id}:{task.version}",
        resource_type="TASK",
        resource_id=task.id,
        resource_version=task.version,
        fields={
            "title": task.title,
            **({"description_omitted": True} if omitted else {"description": description}),
            "is_assigned": task.assignee_membership_id is not None,
            "project_id": str(task.project_id),
            "status": task.status.value,
            "due_date": task.due_date.isoformat() if task.due_date else None,
        },
        observed_at=datetime.now(UTC),
    )


def _edge_evidence(resource: TaskDependency) -> EvidenceItem:
    return EvidenceItem(
        evidence_id=f"DEPENDENCY:{resource.id}:{resource.version}",
        resource_type="DEPENDENCY",
        resource_id=resource.id,
        resource_version=resource.version,
        fields={
            "predecessor_task_id": str(resource.predecessor_task_id),
            "successor_task_id": str(resource.successor_task_id),
        },
        observed_at=datetime.now(UTC),
    )


def _blocker_evidence(blocker: Blocker, history: tuple[BlockerTransition, ...]) -> EvidenceItem:
    fields: dict[str, JsonValue] = {
        "task_id": str(blocker.task_id),
        "status": blocker.status,
        "text": blocker.text,
        "severity": blocker.severity,
        "archived": blocker.archived,
    }
    valid = 0
    expected = blocker.status
    for transition in history:
        if (
            transition.blocker_id != blocker.id
            or transition.version != blocker.version - valid
            or transition.to_status != expected
        ):
            break
        fields[f"change_{valid}"] = transition.action
        fields[f"at_{valid}"] = transition.at.isoformat()
        fields[f"from_{valid}"] = transition.from_status
        fields[f"to_{valid}"] = transition.to_status
        expected = transition.from_status
        valid += 1
    fields["history"] = (
        "COMPLETE" if valid == blocker.version else "PARTIAL" if valid else "MISSING"
    )
    return EvidenceItem(
        evidence_id=f"BLOCKER:{blocker.id}:{blocker.version}",
        resource_type="BLOCKER",
        resource_id=blocker.id,
        resource_version=blocker.version,
        fields=fields,
        observed_at=datetime.now(UTC),
    )


class WorkToolExecutor:
    def __init__(
        self,
        *,
        actor_resolver: CurrentActorResolverPort,
        tool_registry: ToolRegistry,
        task_service: TaskService,
        project_service: ProjectService,
        planning_service: ManualPlanningService,
        blocker_service: BlockerService | None = None,
        project_progress: ProjectProgressReader | None = None,
        evidence_transactions: AssistantTransactionFactory | None = None,
    ) -> None:
        self._actor_resolver = actor_resolver
        self._registry = tool_registry
        self._tasks = task_service
        self._projects = project_service
        self._planning = planning_service
        self._blockers = blocker_service
        self._project_progress = project_progress
        self._evidence_transactions = evidence_transactions

    async def execute(self, request: ToolExecutionRequest) -> ToolExecutionResult:
        if request.locked_task or (request.locked_project and request.tool_version != "1.0.0"):
            return self._rejected("TOOL_NOT_ALLOWED")
        major = request.tool_version.split(".", maxsplit=1)[0]
        reference = f"{request.tool_id}@{major}"
        try:
            registered = self._registry.resolve(reference)
        except ToolRegistryError:
            return self._rejected("TOOL_NOT_ALLOWED")
        actor = await self._resolve(request.actor)
        if actor is None:
            return self._rejected("ACTOR_CONTEXT_UNAVAILABLE")
        if actor.role.value not in registered.manifest.roles:
            return self._rejected("TOOL_NOT_ALLOWED")
        project = request.locked_project
        if project is None:
            return await self._read(actor, request)
        if (
            project.organization_id != actor.organization_id
            or not allows_project_read(project, request.tool_id, request.typed_input)
            or not await self._current_project(actor, project)
        ):
            return self._rejected("TOOL_NOT_ALLOWED")
        result = await self._read(actor, request)
        # A role, membership or the project version can change during a paginated read.
        current = await self._resolve(request.actor)
        if (
            current is None
            or current.role != actor.role
            or not await self._current_project(current, project)
        ):
            return self._rejected("TOOL_NOT_ALLOWED")
        return result

    async def _current_project(self, actor: AuthenticatedActor, ref: ContextReference) -> bool:
        try:
            project = await self._projects.get_project(actor=actor, project_id=ref.resource_id)
        except ProjectNotFoundError:
            return False
        return project.id == ref.resource_id and project.version == ref.version

    async def _read(
        self, actor: AuthenticatedActor, request: ToolExecutionRequest
    ) -> ToolExecutionResult:
        if request.tool_id == "work.recall_evidence":
            return await self._recall(actor, request)
        if request.tool_id == "work.read_my_tasks":
            return await self._read_my_tasks(actor, request)
        if request.tool_id == "work.read_resource":
            return await self._read_resource(actor, request)
        if request.tool_id in {"work.read_project_dependencies", "work.read_project_blockers"}:
            return await self._project_evidence_page(actor, request)
        if request.tool_id == "work.read_dependency_graph":
            return await self._graph(actor, request)
        if request.tool_id == "work.read_blockers":
            return await self._blocker_page(actor, request)
        if request.tool_id in {"work.read_project_tasks", "work.search_tasks"}:
            return await self._read_project_tasks(actor, request)
        return self._rejected("TOOL_NOT_ALLOWED")

    async def _recall(
        self, actor: AuthenticatedActor, request: ToolExecutionRequest
    ) -> ToolExecutionResult:
        if self._evidence_transactions is None:
            return self._rejected("TOOL_NOT_ALLOWED")
        try:
            query = RecallEvidenceInput.model_validate(request.typed_input)
        except ValueError:
            return self._rejected("TOOL_INPUT_INVALID")
        try:
            if query.scope_type == "PROJECT":
                await self._projects.get_project(actor=actor, project_id=query.scope_id)
                project_id = query.scope_id
            else:
                task = await self._tasks.get_task(actor=actor, task_id=query.scope_id)
                project_id = task.project_id
        except (ProjectNotFoundError, TaskNotFoundError):
            return self._not_found(actor.organization_id)
        async with self._evidence_transactions(actor) as tx:
            reads = await tx.repository.recent_work_reads(
                actor=actor, agent_run_id=request.agent_run_id
            )
        # Most recent observation wins. Never trust cached fields independently of
        # the original reference, or refresh their observation time on replay.
        records: dict[tuple[str, UUID], EvidenceItem] = {}
        omitted: set[str] = set()
        for read, returned in reads:
            try:
                page = ReadToolEnvelope.model_validate(read.typed_output)
                refs = tuple(ContextReference.model_validate(r) for r in read.context_references)
            except ValueError:
                continue
            if (
                read.organization_id != actor.organization_id
                or page.resolution != "UNIQUE"
                or refs != self._evidence_refs(actor.organization_id, page.evidence)
            ):
                continue
            for row in page.evidence:
                key = row.resource_type, row.resource_id
                if key not in records and row.resource_version is not None:
                    records[key] = row
                    if row.evidence_id not in returned:
                        omitted.add(row.evidence_id)

        tasks = {
            str(r.resource_id): r
            for r in records.values()
            if r.resource_type == "TASK" and r.fields.get("project_id") == str(project_id)
        }
        bundles: list[tuple[EvidenceItem, ...]] = []
        for row in records.values():
            if row.resource_type != query.resource_type:
                continue
            if row.resource_type == "TASK":
                ids = (str(row.resource_id),)
            elif row.resource_type == "BLOCKER":
                ids = (str(row.fields.get("task_id")),)
            else:
                ids = (
                    str(row.fields.get("predecessor_task_id")),
                    str(row.fields.get("successor_task_id")),
                )
            if query.scope_type == "TASK" and str(query.scope_id) not in ids:
                continue
            if all(key in tasks for key in ids):
                bundles.append(
                    (row,) if row.resource_type == "TASK" else (row, *(tasks[key] for key in ids))
                )
        bundles.sort(key=lambda group: group[0].evidence_id not in omitted)
        # Page before verification to bound domain reads. Reject stale groups as a unit.
        start = (query.page - 1) * 5
        verified: dict[str, bool] = {}
        visible: dict[str, EvidenceItem] = {}
        for group in bundles[start : start + 5]:
            for row, ref in zip(
                group, self._evidence_refs(actor.organization_id, group), strict=True
            ):
                if row.evidence_id not in verified:
                    verified[row.evidence_id] = await self.verify_reference(actor, ref)
            if all(verified[item.evidence_id] for item in group):
                visible.update((item.evidence_id, item) for item in group)
        more = len(bundles) > start + 5
        return self._work_result(
            actor,
            ReadToolEnvelope(
                resolution="UNIQUE" if visible else "NOT_FOUND",
                evidence=tuple(visible.values()),
                next_page=query.page + 1 if more and query.page < 32 else None,
                page_limited=more and query.page == 32,
            ),
        )

    async def _project_evidence_page(
        self, actor: AuthenticatedActor, request: ToolExecutionRequest
    ) -> ToolExecutionResult:
        try:
            query = (
                ReadProjectDependenciesInput.model_validate(request.typed_input)
                if request.tool_id == "work.read_project_dependencies"
                else ReadProjectBlockersInput.model_validate(request.typed_input)
            )
        except ValueError:
            return self._rejected("TOOL_INPUT_INVALID")
        try:
            await self._projects.get_project(actor=actor, project_id=query.project_id)
            records: list[EvidenceItem] = []
            nodes: dict[UUID, None] = {}
            if isinstance(query, ReadProjectDependenciesInput):
                page = await self._planning.list_dependencies(
                    actor=actor,
                    project_id=query.project_id,
                    task_id=None,
                    page=query.page,
                    page_size=12,
                )
                more = page.total > query.page * 12
                for edge in page.items:
                    if not isinstance(edge, TaskDependency):
                        return self._rejected("TOOL_OUTPUT_INVALID")
                    nodes[edge.predecessor_task_id] = nodes[edge.successor_task_id] = None
                    records.append(_edge_evidence(edge))
            else:
                if self._blockers is None:
                    return self._rejected("TOOL_NOT_ALLOWED")
                rows = await self._blockers.investigate(
                    actor, project_id=query.project_id, status=query.status, page=query.page
                )
                more = len(rows) > 3
                for blocker, history in rows[:3]:
                    nodes[blocker.task_id] = None
                    records.append(_blocker_evidence(blocker, history))
            endpoints: list[EvidenceItem] = []
            for node in nodes:
                task = await self._tasks.get_task(actor=actor, task_id=node)
                if task.id != node or task.project_id != query.project_id:
                    return self._not_found(actor.organization_id)
                endpoints.append(_task_evidence(task))
        except (ProjectNotFoundError, PlanningNotFoundError, TaskNotFoundError, BlockerError):
            return self._not_found(actor.organization_id)
        return self._work_result(
            actor,
            ReadToolEnvelope(
                resolution="UNIQUE",
                evidence=(*endpoints, *records),
                next_page=query.page + 1 if more and query.page < 1000 else None,
                page_limited=more and query.page == 1000,
            ),
        )

    async def _graph(
        self, actor: AuthenticatedActor, request: ToolExecutionRequest
    ) -> ToolExecutionResult:
        try:
            query = ReadDependencyGraphInput.model_validate(request.typed_input)
        except ValueError:
            return self._rejected("TOOL_INPUT_INVALID")
        try:
            task = await self._tasks.get_task(actor=actor, task_id=query.task_id)
            if request.locked_project and task.project_id != request.locked_project.resource_id:
                return self._rejected("TOOL_NOT_ALLOWED")
            edges, more, depth_limited = await self._planning.dependency_graph(
                actor=actor, project_id=task.project_id, **query.model_dump()
            )
            tasks = {task.id: task}
            for edge in edges:
                for node in (edge.predecessor_task_id, edge.successor_task_id):
                    if node not in tasks:
                        endpoint = await self._tasks.get_task(actor=actor, task_id=node)
                        if endpoint.project_id != task.project_id:
                            return self._not_found(actor.organization_id)
                        tasks[node] = endpoint
        except (PlanningNotFoundError, TaskNotFoundError):
            return self._not_found(actor.organization_id)
        return self._work_result(
            actor,
            ReadToolEnvelope(
                resolution="UNIQUE",
                evidence=tuple(_task_evidence(t) for t in tasks.values())
                + tuple(_edge_evidence(e) for e in edges),
                next_page=query.page + 1 if more and query.page < 8 else None,
                page_limited=more and query.page == 8,
                depth_limited=depth_limited,
            ),
        )

    async def _blocker_page(
        self, actor: AuthenticatedActor, request: ToolExecutionRequest
    ) -> ToolExecutionResult:
        if self._blockers is None:
            return self._rejected("TOOL_NOT_ALLOWED")
        try:
            query = ReadBlockersInput.model_validate(request.typed_input)
        except ValueError:
            return self._rejected("TOOL_INPUT_INVALID")
        try:
            if request.locked_project:
                task = await self._tasks.get_task(actor=actor, task_id=query.task_id)
                if task.project_id != request.locked_project.resource_id:
                    return self._rejected("TOOL_NOT_ALLOWED")
            rows = await self._blockers.investigate(
                actor, task_id=query.task_id, status=query.status, page=query.page
            )
            if request.locked_project and any(row.task_id != query.task_id for row, _ in rows):
                return self._rejected("TOOL_NOT_ALLOWED")
        except (BlockerError, TaskNotFoundError):
            return self._not_found(actor.organization_id)
        return self._work_result(
            actor,
            ReadToolEnvelope(
                resolution="UNIQUE",
                evidence=tuple(_blocker_evidence(*row) for row in rows[:3]),
                next_page=query.page + 1 if len(rows) > 3 and query.page < 1000 else None,
                page_limited=len(rows) > 3 and query.page == 1000,
            ),
        )

    async def verify_task_references(
        self, actor: AuthenticatedActor, refs: tuple[ContextReference, ...]
    ) -> frozenset[ContextReference]:
        return frozenset(await verified_tasks(self._tasks, actor, refs))

    async def verify_reference(self, actor: AuthenticatedActor, ref: ContextReference) -> bool:
        if ref.organization_id != actor.organization_id:
            return False
        try:
            if ref.resource_type.upper() == "TASK":
                task = await self._tasks.get_task(actor=actor, task_id=ref.resource_id)
                fields = _task_evidence(task).fields
                version = task.version
            elif ref.resource_type == "PROJECT":
                project = await self._projects.get_project(actor=actor, project_id=ref.resource_id)
                fields = await self._project_evidence_fields(
                    actor, project, expected_fingerprint=ref.fingerprint
                )
                version = project.version
            elif ref.resource_type == "BLOCKER" and self._blockers is not None:
                rows = await self._blockers.investigate(actor, blocker_id=ref.resource_id)
                if len(rows) != 1 or rows[0][0].id != ref.resource_id:
                    return False
                fields = _blocker_evidence(*rows[0]).fields
                version = rows[0][0].version
            elif ref.resource_type == "DEPENDENCY":
                row = await self._planning.get_dependency(
                    actor=actor, dependency_id=ref.resource_id
                )
                if actor.role is MembershipRole.EMPLOYEE:
                    for node in (row.predecessor_task_id, row.successor_task_id):
                        await self._tasks.get_task(actor=actor, task_id=node)
                fields = _edge_evidence(row).fields
                version = row.version
            elif ref.resource_type == "ACCEPTANCE_CRITERION":
                rule = await self._planning.get_acceptance_criterion(
                    actor=actor, criterion_id=ref.resource_id
                )
                fields = {
                    "task_id": str(rule.task_id),
                    "text": rule.text,
                    "position": rule.position,
                }
                version = rule.version
            else:
                return False
        except (ProjectNotFoundError, TaskNotFoundError, PlanningNotFoundError, BlockerError):
            return False
        return self.matches_reference(ref, version, fields)

    @staticmethod
    def matches_reference(
        ref: ContextReference, version: int, fields: Mapping[str, JsonValue]
    ) -> bool:
        if version != ref.version:
            return False
        if ref.fingerprint is None or _fingerprint(fields) == ref.fingerprint:
            return True
        if ref.resource_type == "TASK":
            # Before 7a25d88, Work bound exactly these four fields. Verify that
            # projection against the authorized current task, never the cached row.
            legacy = {key: fields[key] for key in ("title", "project_id", "status", "due_date")}
            return _fingerprint(legacy) == ref.fingerprint
        return False

    async def _project_evidence_fields(
        self,
        actor: AuthenticatedActor,
        project: Project,
        *,
        expected_fingerprint: str | None = None,
    ) -> dict[str, JsonValue]:
        fields: dict[str, JsonValue] = {"name": project.name, "description": project.description}
        outline = await self._projects.get_approved_plan_outline(actor=actor, project_id=project.id)
        if outline is None:
            return fields
        context = outline.completion_context()
        fields["approved_plan_remaining_item_count"] = context["remaining_item_count"]
        fields["approved_plan_completion_assessment"] = context["completion_assessment"]
        fields["approved_plan"] = context
        # Revalidate existing references against their original projection.
        if expected_fingerprint is not None and expected_fingerprint == _fingerprint(fields):
            return fields
        reader = self._project_progress
        if reader is None or actor.role not in {MembershipRole.ADMIN, MembershipRole.MANAGER}:
            return fields
        try:
            progress = await reader.read_deliverable_progress(actor=actor, project_id=project.id)
        except (PlanningRunForbiddenError, PlanningRunNotFoundError):
            return fields
        assessment = progress.completion_assessment
        revision = outline.structural_revision or outline
        if (
            assessment is None
            or assessment.outline_source.proposal_id != revision.proposal_id
            or assessment.outline_source.proposal_version != revision.proposal_version
            or assessment.outline_source.approval_id != revision.approval_id
        ):
            return fields
        context["completion_assessment"] = assessment.status
        fields["approved_plan_completion_assessment"] = assessment.status
        # The evidence envelope holds the read time. The fingerprint binds
        # business values and source times so an unchanged read remains valid.
        fields["approved_plan_live_assessment"] = assessment.model_dump(
            mode="json", exclude={"observed_at"}
        )
        if progress.forecast is not None:
            fields["approved_plan_forecast"] = progress.forecast.model_dump(
                mode="json", exclude={"observed_at"}
            )
        return fields

    async def _resolve(self, reference: ActorReference) -> AuthenticatedActor | None:
        actor = await self._actor_resolver.resolve(
            organization_id=reference.organization_id, membership_id=reference.membership_id
        )
        if actor is None:
            return None
        if (
            actor.organization_id != reference.organization_id
            or actor.membership_id != reference.membership_id
        ):
            return None
        return actor

    async def _read_my_tasks(
        self, actor: AuthenticatedActor, request: ToolExecutionRequest
    ) -> ToolExecutionResult:
        try:
            value = ReadMyTasksInput.model_validate(request.typed_input)
        except ValueError:
            return self._rejected("TOOL_INPUT_INVALID")
        status = TaskStatus(value.status) if value.status else None
        page = await self._tasks.my_tasks(
            actor=actor,
            status=status,
            due_from=value.due_from,
            due_to=value.due_to,
            page=1,
            page_size=value.limit,
        )
        evidence = tuple(_task_evidence(task) for task in page.items)
        next_task = await self._tasks.get_next_task(actor=actor)
        return self._success(
            organization_id=actor.organization_id,
            resolution="UNIQUE" if evidence else "NOT_FOUND",
            evidence=evidence,
            next_task_id=str(next_task.id) if next_task else None,
        )

    def _work_result(
        self, actor: AuthenticatedActor, output: ReadToolEnvelope
    ) -> ToolExecutionResult:
        return ToolExecutionResult(
            status="SUCCEEDED",
            typed_output=output.model_dump(mode="json"),
            evidence=self._evidence_refs(actor.organization_id, output.evidence),
        )

    async def _read_project_tasks(
        self, actor: AuthenticatedActor, request: ToolExecutionRequest
    ) -> ToolExecutionResult:
        try:
            value = (
                SearchTasksInput.model_validate(request.typed_input)
                if request.tool_id == "work.search_tasks"
                else ReadProjectTasksInput.model_validate(request.typed_input)
            )
        except ValueError:
            return self._rejected("TOOL_INPUT_INVALID")
        limit = 10 if isinstance(value, SearchTasksInput) else value.limit
        try:
            await self._projects.get_project(actor=actor, project_id=value.project_id)
        except ProjectNotFoundError:
            output = ReadProjectTasksOutput(resolution="NOT_FOUND", evidence=())
        else:
            page = await self._tasks.list_tasks(
                actor=actor,
                project_id=value.project_id,
                assignee_membership_id=actor.membership_id if value.assigned_to_me else None,
                status=None,
                page=value.page,
                page_size=limit,
                title=value.title if isinstance(value, SearchTasksInput) else None,
            )
            if request.locked_project and any(
                task.project_id != value.project_id for task in page.items
            ):
                return self._rejected("TOOL_NOT_ALLOWED")
            if isinstance(value, SearchTasksInput):
                matches = ReadToolEnvelope(
                    resolution="NOT_FOUND"
                    if not page.items
                    else "UNIQUE"
                    if page.total == 1
                    else "AMBIGUOUS",
                    evidence=tuple(_task_evidence(task) for task in page.items),
                    next_page=value.page + 1
                    if value.page < 1000 and value.page * limit < page.total
                    else None,
                )
                return self._work_result(actor, matches)
            output = ReadProjectTasksOutput(
                resolution="UNIQUE",
                evidence=tuple(_task_evidence(task) for task in page.items),
                next_page=value.page + 1
                if value.page < 1000 and value.page * limit < page.total
                else None,
            )
        return ToolExecutionResult(
            status="SUCCEEDED",
            typed_output=output.model_dump(mode="json"),
            evidence=self._evidence_refs(actor.organization_id, output.evidence),
        )

    async def _read_resource(
        self, actor: AuthenticatedActor, request: ToolExecutionRequest
    ) -> ToolExecutionResult:
        try:
            value = ReadResourceInput.model_validate(request.typed_input).root
        except ValueError:
            return self._rejected("TOOL_INPUT_INVALID")
        if value.resource_type == "TASK":
            try:
                task_id = UUID(value.reference)
            except ValueError:
                matches = await self._tasks.find_visible_tasks_by_title(
                    actor=actor, query=value.reference, limit=20
                )
                if len(matches) != 1:
                    return self._success(
                        organization_id=actor.organization_id,
                        resolution="AMBIGUOUS" if matches else "NOT_FOUND",
                        evidence=(),
                        next_task_id=None,
                    )
                return self._success(
                    organization_id=actor.organization_id,
                    resolution="UNIQUE",
                    evidence=(_task_evidence(matches[0]),),
                    next_task_id=None,
                )
            try:
                task = await self._tasks.get_task(actor=actor, task_id=task_id)
                if request.locked_project and task.project_id != request.locked_project.resource_id:
                    return self._rejected("TOOL_NOT_ALLOWED")
            except TaskNotFoundError:
                return self._success(
                    organization_id=actor.organization_id,
                    resolution="NOT_FOUND",
                    evidence=(),
                    next_task_id=None,
                )
            return self._success(
                organization_id=actor.organization_id,
                resolution="UNIQUE",
                evidence=(_task_evidence(task),),
                next_task_id=None,
            )
        if value.resource_type == "PROJECT":
            try:
                project = await self._projects.get_project(
                    actor=actor, project_id=UUID(value.reference)
                )
                fields = await self._project_evidence_fields(actor, project)
            except (ValueError, ProjectNotFoundError):
                return self._success(
                    organization_id=actor.organization_id,
                    resolution="NOT_FOUND",
                    evidence=(),
                    next_task_id=None,
                )
            observed_at = datetime.now(UTC)
            evidence = EvidenceItem(
                evidence_id=f"PROJECT:{project.id}:{project.version}",
                resource_type="PROJECT",
                resource_id=project.id,
                resource_version=project.version,
                fields=fields,
                observed_at=observed_at,
            )
            return self._success(
                organization_id=actor.organization_id,
                resolution="UNIQUE",
                evidence=(evidence,),
                next_task_id=None,
            )
        if value.resource_type == "DEPENDENCY":
            try:
                resource = await self._planning.get_dependency(
                    actor=actor, dependency_id=UUID(value.reference)
                )
                if actor.role is MembershipRole.EMPLOYEE:
                    for node in (resource.predecessor_task_id, resource.successor_task_id):
                        await self._tasks.get_task(actor=actor, task_id=node)
            except (ValueError, PlanningNotFoundError, TaskNotFoundError):
                return self._not_found(actor.organization_id)
            evidence = _edge_evidence(resource)
            return self._success(
                organization_id=actor.organization_id,
                resolution="UNIQUE",
                evidence=(evidence,),
                next_task_id=None,
            )
        if value.resource_type == "ACCEPTANCE_CRITERION":
            try:
                resource = await self._planning.get_acceptance_criterion(
                    actor=actor, criterion_id=UUID(value.reference)
                )
            except (ValueError, PlanningNotFoundError):
                return self._not_found(actor.organization_id)
            evidence = EvidenceItem(
                evidence_id=f"ACCEPTANCE_CRITERION:{resource.id}:{resource.version}",
                resource_type="ACCEPTANCE_CRITERION",
                resource_id=resource.id,
                resource_version=resource.version,
                fields={
                    "task_id": str(resource.task_id),
                    "text": resource.text,
                    "position": resource.position,
                },
                observed_at=datetime.now(UTC),
            )
            return self._success(
                organization_id=actor.organization_id,
                resolution="UNIQUE",
                evidence=(evidence,),
                next_task_id=None,
            )
        return self._not_found(actor.organization_id)

    @classmethod
    def _not_found(cls, organization_id: UUID) -> ToolExecutionResult:
        return cls._success(
            organization_id=organization_id,
            resolution="NOT_FOUND",
            evidence=(),
            next_task_id=None,
        )

    @staticmethod
    def _rejected(code: str) -> ToolExecutionResult:
        return ToolExecutionResult(status="REJECTED", typed_output={}, safe_error_code=code)

    @staticmethod
    def _success(
        *,
        organization_id: UUID,
        resolution: str,
        evidence: tuple[EvidenceItem, ...],
        next_task_id: str | None,
    ) -> ToolExecutionResult:
        return ToolExecutionResult(
            status="SUCCEEDED",
            typed_output={
                "resolution": resolution,
                "evidence": [item.model_dump(mode="json") for item in evidence],
                "next_task_id": next_task_id,
            },
            evidence=WorkToolExecutor._evidence_refs(organization_id, evidence),
        )

    @staticmethod
    def _evidence_refs(
        organization_id: UUID, evidence: tuple[EvidenceItem, ...]
    ) -> tuple[ContextReference, ...]:
        return tuple(
            ContextReference(
                reference_id=item.resource_id,
                organization_id=organization_id,
                resource_type=item.resource_type,
                resource_id=item.resource_id,
                version=item.resource_version,
                fingerprint=_fingerprint(item.fields),
                observed_at=item.observed_at,
            )
            for item in evidence
        )


async def verified_tasks(
    service: TaskService, actor: AuthenticatedActor, refs: tuple[ContextReference, ...]
) -> dict[ContextReference, Task]:
    if not refs or any(
        r.organization_id != actor.organization_id or r.resource_type.upper() != "TASK"
        for r in refs
    ):
        return {}
    tasks = await service.get_tasks(actor=actor, task_ids=tuple(r.resource_id for r in refs))
    return {
        ref: task
        for ref in refs
        if (task := tasks.get(ref.resource_id)) is not None
        and task.organization_id == actor.organization_id
        and WorkToolExecutor.matches_reference(ref, task.version, _task_evidence(task).fields)
    }
