"""Authorized, transactional planning-run commands and snapshots."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from typing import Literal
from uuid import UUID, uuid4

from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.optimization.application.admission import AdmissionError, AIAdmissionService
from app.modules.organization.domain.roles import MembershipRole
from app.modules.planning_runs.application.draft_ports import ADAPTIVE_WORKFLOW_VERSION
from app.modules.planning_runs.application.ports import (
    PlanningRuntimePort,
    PlanningRunTransaction,
    WorkflowRunMutationResult,
    WorkflowRunSnapshot,
)
from app.modules.planning_runs.domain.drafts import AdaptiveEditSelection
from app.modules.planning_runs.domain.models import (
    PlanningRunDomainError,
    PlanningRunForbiddenError,
    PlanningRunNotFoundError,
    ResourceVersionMismatchError,
    WorkflowJob,
    WorkflowJobStatus,
    WorkflowRun,
    WorkflowRunStateError,
    WorkflowRunStatus,
)
from work_management_ai.agents.planning.contracts import (
    ADAPTIVE_PLANNING_MANIFESTS,
    PlanningProjectBinding,
)
from work_management_ai.runtime.specialist_retrieval import PlanningResearchEvidence

_WRITE_ROLES = frozenset({MembershipRole.ADMIN, MembershipRole.MANAGER})


def fingerprint(operation: str, values: dict[str, object]) -> str:
    canonical = json.dumps(
        {"operation": operation, "values": values},
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


class PlanningRunService:
    def __init__(
        self,
        *,
        transaction_factory: Callable[[AuthenticatedActor], PlanningRunTransaction],
        runtime: PlanningRuntimePort,
        admission: AIAdmissionService | None = None,
    ) -> None:
        self._admission = admission
        self._transaction_factory = transaction_factory
        self._runtime = runtime

    async def _require_writer(
        self, *, actor: AuthenticatedActor, action: str, request_id: str
    ) -> None:
        if actor.role in _WRITE_ROLES:
            return
        async with self._transaction_factory(actor) as transaction:
            await transaction.repository.audit_rejection(
                actor=actor,
                action=action,
                request_id=request_id,
                reason_code="FORBIDDEN",
            )
        raise PlanningRunForbiddenError

    async def _audit_mutation_error(
        self,
        *,
        actor: AuthenticatedActor,
        action: str,
        request_id: str,
        idempotency_key: str,
        resource_id: UUID | None,
        error: Exception,
    ) -> None:
        async with self._transaction_factory(actor) as transaction:
            await transaction.repository.audit_rejection(
                actor=actor,
                action=action,
                request_id=request_id,
                reason_code=error.code
                if isinstance(error, AdmissionError)
                else type(error).__name__,
                idempotency_key=idempotency_key,
                resource_id=resource_id,
            )

    async def create_planning_run(
        self,
        *,
        actor: AuthenticatedActor,
        message: str,
        locale: Literal["vi", "en"],
        request_id: str,
        idempotency_key: str,
        planning_agent_version: str | None = None,
        public_research: PlanningResearchEvidence | None = None,
        project_context: PlanningProjectBinding | None = None,
    ) -> WorkflowRunMutationResult:
        await self._require_writer(
            actor=actor, action="planning_run.created", request_id=request_id
        )
        try:
            normalized = message.strip()
            if not normalized or len(normalized) > 8000:
                raise ValueError("planning message is invalid")
            if planning_agent_version is not None and (
                self._runtime.workflow_version != ADAPTIVE_WORKFLOW_VERSION
                or planning_agent_version not in ADAPTIVE_PLANNING_MANIFESTS
            ):
                raise ValueError("invalid adaptive planning agent pin")
            pin_metadata = (
                {"planning_agent_version": planning_agent_version}
                if planning_agent_version is not None
                else {}
            )
            if (
                public_research is not None
                and self._runtime.workflow_version != ADAPTIVE_WORKFLOW_VERSION
            ):
                raise ValueError("public research requires adaptive planning")
            research_metadata = (
                {"public_research": public_research.model_dump(mode="json")}
                if public_research is not None
                else {}
            )
            project_metadata = (
                {"project_context": project_context.model_dump(mode="json")}
                if project_context is not None
                else {}
            )
            if project_metadata and self._runtime.workflow_version != ADAPTIVE_WORKFLOW_VERSION:
                raise ValueError("project context requires adaptive planning")
            run = WorkflowRun.create(
                organization_id=actor.organization_id,
                project_id=None,
                requested_by_membership_id=actor.membership_id,
                workflow_name="project_planning",
                workflow_version=self._runtime.workflow_version,
                verifier_version=self._runtime.verifier_version,
                input_goal_text=normalized,
            )
            job = WorkflowJob(
                id=uuid4(),
                organization_id=actor.organization_id,
                workflow_run_id=run.id,
                job_type="planning.start",
                status=WorkflowJobStatus.QUEUED,
                payload={
                    "instruction": "START",
                    "locale": locale,
                    "actor_role": actor.role.value,
                    **pin_metadata,
                    **research_metadata,
                    **project_metadata,
                },
            )
            request_fingerprint = fingerprint(
                "planning_run.create",
                {
                    "message": normalized,
                    "locale": locale,
                    **pin_metadata,
                    **research_metadata,
                    **project_metadata,
                },
            )
            async with self._transaction_factory(actor) as transaction:
                admission = self._admission
                return await transaction.repository.create_planning_run_mutation(
                    actor=actor,
                    run=run,
                    job=job,
                    request_id=request_id,
                    idempotency_key=idempotency_key,
                    request_fingerprint=request_fingerprint,
                    before_new_work=(lambda: admission.require_new_work(actor))
                    if admission
                    else None,
                )
        except (PlanningRunDomainError, ValueError, AdmissionError) as error:
            await self._audit_mutation_error(
                actor=actor,
                action="planning_run.created",
                request_id=request_id,
                idempotency_key=idempotency_key,
                resource_id=None,
                error=error,
            )
            raise

    async def list_workflow_runs(
        self, *, actor: AuthenticatedActor, limit: int = 20
    ) -> tuple[WorkflowRun, ...]:
        await self._require_writer(actor=actor, action="planning_run.listed", request_id="read")
        async with self._transaction_factory(actor) as transaction:
            return await transaction.repository.list_workflow_runs(
                actor=actor, limit=min(max(limit, 1), 100)
            )

    async def get_workflow_run(self, *, actor: AuthenticatedActor, run_id: UUID) -> WorkflowRun:
        await self._require_writer(actor=actor, action="planning_run.viewed", request_id="read")
        async with self._transaction_factory(actor) as transaction:
            run = await transaction.repository.get_workflow_run(actor=actor, run_id=run_id)
        if run is None:
            raise PlanningRunNotFoundError
        return run

    async def get_workflow_run_snapshot(
        self, *, actor: AuthenticatedActor, run_id: UUID
    ) -> WorkflowRunSnapshot:
        await self._require_writer(actor=actor, action="planning_run.viewed", request_id="read")
        async with self._transaction_factory(actor) as transaction:
            repository = transaction.repository
            run = await repository.get_workflow_run(actor=actor, run_id=run_id)
            if run is None:
                raise PlanningRunNotFoundError
            checkpoint = (
                await repository.get_latest_checkpoint(
                    actor=actor, run_id=run_id, include_state=False
                )
                if run.error_message == "CONTEXT_EXPIRED"
                else await repository.get_latest_checkpoint(actor=actor, run_id=run_id)
            )
            proposal = await repository.get_proposal_by_run_id(actor=actor, run_id=run_id)
            proposal_version = None
            previous_proposal_version = None
            if proposal is not None:
                proposal_version = await repository.get_proposal_version(
                    actor=actor,
                    proposal_id=proposal.id,
                    version_number=proposal.current_version_number,
                )
                if proposal.current_version_number > 1:
                    previous_proposal_version = await repository.get_proposal_version(
                        actor=actor,
                        proposal_id=proposal.id,
                        version_number=proposal.current_version_number - 1,
                    )
            events = await repository.list_events(actor=actor, run_id=run_id)
        return WorkflowRunSnapshot(
            run=run,
            checkpoint=checkpoint,
            proposal=proposal,
            proposal_version=proposal_version,
            events=tuple(events),
            previous_proposal_version=previous_proposal_version,
        )

    async def post_manager_message(
        self,
        *,
        actor: AuthenticatedActor,
        run_id: UUID,
        message: str,
        request_id: str,
        idempotency_key: str,
        draft_id: UUID | None = None,
        expected_draft_version: int | None = None,
        expected_workflow_version: int | None = None,
        adaptive_edit: AdaptiveEditSelection | None = None,
        source_proposal: tuple[UUID, int] | None = None,
        project_context: PlanningProjectBinding | None = None,
    ) -> WorkflowRunMutationResult:
        await self._require_writer(
            actor=actor,
            action="planning_run.message_submitted",
            request_id=request_id,
        )
        try:
            if adaptive_edit is not None:
                if draft_id is not None and (
                    draft_id != adaptive_edit.binding.draft_id
                    or expected_draft_version != adaptive_edit.binding.draft_version
                ):
                    raise ValueError("conflicting draft binding")
                draft_id = adaptive_edit.binding.draft_id
                expected_draft_version = adaptive_edit.binding.draft_version
            normalized = message.strip()
            if not normalized or len(normalized) > 8000:
                raise ValueError("manager message is invalid")
            if source_proposal is not None and adaptive_edit is None:
                raise ValueError("a source proposal requires a bound adaptive draft")
            project_metadata = (
                {"project_context": project_context.model_dump(mode="json")}
                if project_context is not None
                else {}
            )
            request_fingerprint = fingerprint(
                "planning_run.message",
                {
                    "run_id": str(run_id),
                    "message": normalized,
                    **(
                        {"draft_id": str(draft_id), "draft_version": expected_draft_version}
                        if draft_id
                        else {}
                    ),
                    **(
                        {"adaptive_edit": adaptive_edit.canonical_payload()}
                        if adaptive_edit
                        else {}
                    ),
                    **({"source_proposal": source_proposal} if source_proposal else {}),
                    **project_metadata,
                    **(
                        {"workflow_version": expected_workflow_version}
                        if expected_workflow_version is not None
                        else {}
                    ),
                },
            )
            async with self._transaction_factory(actor) as transaction:
                repository = transaction.repository
                replay = await repository.find_workflow_run_mutation_replay(
                    actor=actor,
                    operation=f"planning_run.message:{run_id}",
                    idempotency_key=idempotency_key,
                    request_fingerprint=request_fingerprint,
                )
                if replay is not None:
                    return replay
                if draft_id is not None:
                    if expected_draft_version is None:
                        raise ValueError("draft version is required")
                    await repository.validate_draft_binding(
                        actor=actor,
                        run_id=run_id,
                        draft_id=draft_id,
                        expected_version=expected_draft_version,
                        expected_fingerprint=adaptive_edit.binding.fingerprint
                        if adaptive_edit
                        else None,
                    )
                if source_proposal is not None:
                    assert adaptive_edit is not None
                    proposal_id, version = source_proposal
                    proposal = await repository.get_proposal(actor=actor, proposal_id=proposal_id)
                    if proposal is None or proposal.workflow_run_id != run_id:
                        raise PlanningRunNotFoundError
                    if proposal.current_version_number != version:
                        raise ResourceVersionMismatchError(proposal.current_version_number)
                    source_version = await repository.get_proposal_version(
                        actor=actor, proposal_id=proposal_id, version_number=version
                    )
                    if (
                        source_version is None
                        or source_version.planning_review is None
                        or source_version.planning_review.binding != adaptive_edit.binding
                    ):
                        raise PlanningRunNotFoundError
                run = await repository.get_workflow_run(actor=actor, run_id=run_id)
                if run is None:
                    raise PlanningRunNotFoundError
                if (
                    run.workflow_version == ADAPTIVE_WORKFLOW_VERSION
                    and run.requested_by_membership_id != actor.membership_id
                ):
                    raise PlanningRunNotFoundError
                if (
                    expected_workflow_version is not None
                    and run.version != expected_workflow_version
                ):
                    raise ResourceVersionMismatchError(run.version)
                if adaptive_edit is not None and run.workflow_version != ADAPTIVE_WORKFLOW_VERSION:
                    raise WorkflowRunStateError("typed edit selection requires an adaptive draft")
                if project_metadata and run.workflow_version != ADAPTIVE_WORKFLOW_VERSION:
                    raise WorkflowRunStateError("project context requires adaptive planning")
                progressive_update = (
                    run.workflow_version in {"3.0.0", ADAPTIVE_WORKFLOW_VERSION}
                    and draft_id is not None
                    and run.status
                    in {WorkflowRunStatus.DRAFT_AVAILABLE, WorkflowRunStatus.WAITING_FOR_DECISION}
                )
                if run.status is not WorkflowRunStatus.NEEDS_INPUT and not progressive_update:
                    raise WorkflowRunStateError("run is not awaiting manager input")
                checkpoint = await repository.get_latest_checkpoint(actor=actor, run_id=run_id)
                if checkpoint is None or (
                    not progressive_update and checkpoint.node != "await_manager_input"
                ):
                    raise WorkflowRunStateError("checkpoint is not await_manager_input")
                updated_run = run.mark_running()
                job = WorkflowJob(
                    id=uuid4(),
                    organization_id=actor.organization_id,
                    workflow_run_id=run.id,
                    job_type="planning.resume",
                    status=WorkflowJobStatus.QUEUED,
                    payload={
                        "instruction": "RESUME_MANAGER_INPUT",
                        "checkpoint_sequence": checkpoint.sequence,
                        "workflow_run_version": updated_run.version,
                        "manager_message": normalized,
                        "draft_id": str(draft_id) if draft_id else None,
                        "expected_draft_version": expected_draft_version,
                        **(
                            {"adaptive_edit": adaptive_edit.model_dump(mode="json")}
                            if adaptive_edit
                            else {}
                        ),
                        **(
                            {"source_proposal": [str(source_proposal[0]), source_proposal[1]]}
                            if source_proposal
                            else {}
                        ),
                        **project_metadata,
                        **(
                            {"locale": checkpoint.state.get("locale", "en")}
                            if run.workflow_version == ADAPTIVE_WORKFLOW_VERSION
                            else {}
                        ),
                    },
                )
                admission = self._admission
                return await repository.resume_planning_run_mutation(
                    actor=actor,
                    run=updated_run,
                    job=job,
                    checkpoint=checkpoint,
                    request_id=request_id,
                    idempotency_key=idempotency_key,
                    request_fingerprint=request_fingerprint,
                    before_new_work=(lambda: admission.require_new_work(actor))
                    if admission
                    else None,
                )
        except (PlanningRunDomainError, ValueError, AdmissionError) as error:
            await self._audit_mutation_error(
                actor=actor,
                action="planning_run.message_submitted",
                request_id=request_id,
                idempotency_key=idempotency_key,
                resource_id=run_id,
                error=error,
            )
            raise
