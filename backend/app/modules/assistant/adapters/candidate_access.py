"""Live authorization and provenance for the candidate tool loop."""

from collections.abc import Awaitable, Callable, Generator
from contextlib import contextmanager
from contextvars import ContextVar
from uuid import UUID

from pydantic import BaseModel

from app.modules.assistant.application.context_service import ContextReadError, ContextReadService
from app.modules.assistant.application.driver_admission import SkillRelease
from app.modules.assistant.application.ports import AssistantTransactionFactory
from app.modules.assistant.application.skill_policy import SkillPolicyPort
from app.modules.assistant.domain.models import AssistantJob
from app.modules.identity.domain.auth import AuthenticatedActor
from work_management_ai.runtime.contracts import ContextReference
from work_management_ai.runtime.evidence_sets import RunEvidenceStore
from work_management_ai.runtime.session_history import HistoryReference, RevalidatedContext
from work_management_ai.runtime.session_log import SessionLogPort
from work_management_ai.runtime.tool_catalog import CatalogAccess
from work_management_ai.runtime.tool_loop_contracts import (
    AdmittedTool,
    BackendToolResult,
    PayloadReference,
    RunScope,
    ToolInvocationContext,
    VersionPin,
)
from work_management_ai.runtime.tool_pipeline import PreparedTool, ToolPolicyError

_branch_sources: ContextVar[dict[ContextReference, None] | None] = ContextVar(
    "work_branch_sources", default=None
)


@contextmanager
def isolated_work_sources() -> Generator[None]:
    """Keep intermediate reads local until the pipeline verifies the returned evidence."""
    token = _branch_sources.set({})
    try:
        yield
    finally:
        _branch_sources.reset(token)


type BatchReferenceCheck = Callable[
    [AuthenticatedActor, tuple[ContextReference, ...]], Awaitable[frozenset[ContextReference]]
]


class CandidateAccess:
    def __init__(
        self,
        *,
        facts: CatalogAccess,
        actor: AuthenticatedActor,
        job: AssistantJob,
        transactions: AssistantTransactionFactory,
        contexts: ContextReadService,
        model_ref: str,
        reference_check: Callable[[AuthenticatedActor, ContextReference], Awaitable[bool]]
        | None = None,
        task_reference_check: BatchReferenceCheck | None = None,
        risk_reference_check: BatchReferenceCheck | None = None,
        specialist_pins: tuple[VersionPin, ...] = (),
        skill_release: SkillRelease | None = None,
        skill_policy: SkillPolicyPort | None = None,
        journal: SessionLogPort | None = None,
    ) -> None:
        self._facts, self.actor, self.job = facts, actor, job
        self._transactions, self.contexts, self._model_ref = transactions, contexts, model_ref
        self.evidence_sets = RunEvidenceStore(facts.scope, journal, self) if journal else None
        self._reference_check = reference_check
        self._task_reference_check = task_reference_check
        self._risk_reference_check = risk_reference_check
        self.specialist_pins = specialist_pins
        self.skill_release = skill_release
        self._skill_policy = skill_policy
        self._sources: dict[ContextReference, None] = {}

    def current(self, scope: RunScope) -> CatalogAccess:
        if scope != self._facts.scope:
            raise ToolPolicyError("CONTEXT_SCOPE_MISMATCH", stop_segment=True)
        return self._facts

    def available(self, scope: RunScope, reference: str, model_ref: str) -> bool:
        return (
            scope == self._facts.scope
            and model_ref == self._model_ref
            and reference in self._facts.active_tools
        )

    async def ensure_authorized(self, scope: RunScope) -> None:
        await self.assert_refs(scope, ())

    async def assert_refs(
        self, scope: RunScope, refs: tuple[ContextReference, ...], *, retain: bool = True
    ) -> None:
        self.current(scope)
        async with self._transactions(self.actor) as transaction:
            if not await transaction.repository.is_current_actor(self.actor):
                raise ToolPolicyError("CONTEXT_DENIED", stop_segment=True)
            await transaction.repository.assert_job_claim(job=self.job)
            await transaction.commit()

        local = _branch_sources.get()
        sources = self._sources if local is None else local
        if self.skill_release is not None:
            await self.skill_release.require_current(self.actor, self._skill_policy)
            # Recheck previously used evidence even when the next action cites no sources.
            if local is not None and not local:
                local.update(self._sources)
            refs = tuple(dict.fromkeys((*sources, *refs)))
        if any(ref.organization_id != scope.organization_id for ref in refs):
            raise ToolPolicyError("CONTEXT_DENIED", stop_segment=True)
        # Batch only within this authorization boundary. Check the original references
        # in order, including different fingerprints or versions for the same resource.
        project_ids = tuple(r.resource_id for r in refs if r.resource_type == "project")
        task_refs = tuple(r for r in refs if r.resource_type.upper() == "TASK")
        risk_refs = tuple(r for r in refs if r.resource_type == "RISK_CONTEXT")
        projects = None
        verified_tasks = None
        verified_risks = None
        for ref in refs:
            if ref.resource_type == "project":
                # Uppercase PROJECT uses the Work evidence projection, including plan state.
                if len(project_ids) == 1:
                    snapshot = await self.contexts.read_project(
                        actor=self.actor, reference=ref.resource_id, sections=("overview",)
                    )
                    project = snapshot.projects[0] if snapshot.projects else None
                else:
                    if projects is None:
                        projects = await self.contexts.read_project_overviews(
                            actor=self.actor, references=project_ids
                        )
                    project = projects.get(ref.resource_id)
                if (
                    project is None
                    or project.id != ref.resource_id
                    or project.version != ref.version
                    or (ref.fingerprint and project.fingerprint != ref.fingerprint)
                ):
                    raise ToolPolicyError("CONTEXT_STALE", stop_segment=True)
            elif (
                ref.resource_type.upper() == "TASK"
                and len(task_refs) > 1
                and self._task_reference_check is not None
            ):
                if verified_tasks is None:
                    verified_tasks = await self._task_reference_check(self.actor, task_refs)
                if ref not in verified_tasks:
                    raise ToolPolicyError("CONTEXT_DENIED", stop_segment=True)
            elif (
                ref.resource_type == "RISK_CONTEXT"
                and 1 < len(risk_refs) <= 20
                and self._risk_reference_check is not None
            ):
                if verified_risks is None:
                    verified_risks = await self._risk_reference_check(self.actor, risk_refs)
                if ref not in verified_risks:
                    raise ToolPolicyError("CONTEXT_DENIED", stop_segment=True)
            elif ref.resource_type.casefold() == "actor":
                actor = await self.contexts.read_actor(actor=self.actor, sections=("identity",))
                if (
                    ref.resource_id != self.actor.membership_id
                    or actor.fingerprint != ref.fingerprint
                ):
                    raise ToolPolicyError("CONTEXT_STALE", stop_segment=True)
            elif self._reference_check is None or not await self._reference_check(self.actor, ref):
                raise ToolPolicyError("CONTEXT_DENIED", stop_segment=True)
        if self.skill_release is not None and retain:
            sources.update(dict.fromkeys(refs))

    async def revalidate(
        self, scope: RunScope, refs: tuple[HistoryReference, ...]
    ) -> RevalidatedContext:
        current = self._facts.scope
        if (scope.organization_id, scope.membership_id, scope.conversation_id) != (
            current.organization_id,
            current.membership_id,
            current.conversation_id,
        ) or any(
            isinstance(ref, PayloadReference) and ref.organization_id != scope.organization_id
            for ref in refs
        ):
            return RevalidatedContext(allowed=False, references=())
        try:
            # The current lease authorizes this model request. The journal separately
            # verifies ownership, scope and liveness of each historical payload.
            await self.assert_refs(
                current, tuple(ref for ref in refs if isinstance(ref, ContextReference))
            )
        except ToolPolicyError as error:
            return RevalidatedContext(
                allowed=error.code == "CONTEXT_STALE",
                references=refs,
                fresh=False,
            )
        except ContextReadError:
            return RevalidatedContext(allowed=False, references=())
        return RevalidatedContext(allowed=True, references=refs)

    async def pre_execute(
        self, scope: RunScope, tool: AdmittedTool, arguments: BaseModel
    ) -> PreparedTool:
        await self.ensure_authorized(scope)
        if tool.reference not in self._facts.allowed_tools:
            raise ToolPolicyError("TOOL_NOT_ALLOWED", stop_segment=True)
        return PreparedTool(arguments=arguments, policy_version=self._facts.permission_revision)

    async def guard(
        self,
        context: ToolInvocationContext,
        tool: AdmittedTool,
        evidence: tuple[ContextReference, ...],
    ) -> None:
        if (
            context.policy_version != self._facts.permission_revision
            or tool.reference not in self._facts.allowed_tools
        ):
            raise ToolPolicyError("TOOL_NOT_ALLOWED", stop_segment=True)
        if context.group_handoff is not None:
            evidence = (*context.group_handoff.context_references, *evidence)
        await self.assert_refs(context.scope, evidence)

    async def post_execute(self, context: ToolInvocationContext, result: BackendToolResult) -> None:
        if result.wait_ref is not None and result.wait_ref.scope != context.scope:
            raise ToolPolicyError("CONTEXT_SCOPE_MISMATCH", stop_segment=True)

    async def rejected(
        self, scope: RunScope, invocation_id: UUID, tool_reference: str | None, safe_code: str
    ) -> None:
        if scope != self._facts.scope:
            return
        async with self._transactions(self.actor) as transaction:
            await transaction.repository.append_rejected_audit(
                actor=self.actor,
                action="assistant.candidate_tool",
                resource_type="tool_invocation",
                resource_id=invocation_id,
                request_id=str(invocation_id),
                reason_code=safe_code,
            )
            await transaction.commit()
