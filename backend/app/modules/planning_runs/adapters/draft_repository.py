"""Tenant/owner-scoped draft persistence using existing transaction infrastructure."""

import hashlib
import json
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import asdict, replace
from datetime import UTC, date, datetime, timedelta
from typing import cast
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.modules.audit.adapters.database_models import AuditEventModel
from app.modules.audit.domain.events import AuditOutcome
from app.modules.feedback.adapters.payload_repository import assert_context_live, live_payload
from app.modules.identity.adapters.active_scope import active_actor_scope
from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.organization.adapters.database_models import MembershipModel
from app.modules.organization.domain.roles import MembershipRole
from app.modules.planning_runs.adapters.database_models import (
    ApprovalModel,
    PlanningDraftModel,
    PlanningDraftVersionModel,
    ProposalModel,
    WorkflowCheckpointModel,
    WorkflowJobModel,
    WorkflowRunModel,
)
from app.modules.planning_runs.application.draft_ports import (
    ADAPTIVE_WORKFLOW_VERSION,
    AdaptiveDraftReceipt,
    BuildAdaptiveDraft,
    PlanningDraftRepository,
)
from app.modules.planning_runs.application.draft_service import DraftTransactionFactory
from app.modules.planning_runs.application.ports import PlanningRuntimePort, PlanningRunTransaction
from app.modules.planning_runs.domain.drafts import (
    AdaptiveExecution,
    AdaptivePreparation,
    DraftContent,
    PlanningDraftSnapshot,
    PreparedPlanningAction,
)
from app.modules.planning_runs.domain.models import (
    IdempotencyKeyReusedError,
    OutboxEvent,
    PlanningRunForbiddenError,
    PlanningRunNotFoundError,
    ResourceVersionMismatchError,
    WorkflowCheckpoint,
    WorkflowEvent,
    WorkflowRunStateError,
    WorkflowRunStatus,
)
from app.modules.retrieval.adapters.repository import PostgreSQLRetrievalRepository
from app.modules.retrieval.adapters.transaction import RetrievalActivationPolicy
from app.modules.retrieval.domain.models import RetrievalPolicyError
from app.modules.work.adapters.database_models import IdempotencyRecordModel, IdempotencyState
from work_management_ai.runtime.specialist_retrieval import PlanningResearchEvidence
from work_management_ai.schemas.adaptive_planning import PlanningDraftV2
from work_management_ai.schemas.progressive_planning import DraftBinding
from work_management_ai.workflows.planning.adaptive_materialization import (
    has_task_with_preparation_fields,
)
from work_management_ai.workflows.planning.adaptive_validation import PlanningValidationContext


def draft_content_fingerprint(draft: DraftContent) -> str:
    return hashlib.sha256(
        json.dumps(asdict(draft), sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    ).hexdigest()


async def lock_planning_workflow(
    session: AsyncSession, organization_id: UUID, run_id: UUID
) -> None:
    key = f"planning-workflow:{organization_id}:{run_id}"
    await session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(key, 0))))


async def require_adaptive_job(
    session: AsyncSession, actor: AuthenticatedActor, run_id: UUID, execution: AdaptiveExecution
) -> None:
    """Fence all durable worker effects to the claim that owns this job."""

    job = execution.job
    locked = await session.scalar(
        select(WorkflowJobModel.id)
        .where(
            WorkflowJobModel.organization_id == actor.organization_id,
            WorkflowJobModel.workflow_run_id == run_id,
            WorkflowJobModel.id == job.id,
            WorkflowJobModel.job_type.in_(("planning.start", "planning.resume")),
            WorkflowJobModel.status == "RUNNING",
            WorkflowJobModel.locked_by_worker_id == execution.worker_id,
            WorkflowJobModel.attempt_count == job.attempt_count,
            WorkflowJobModel.lease_until == job.lease_until,
            WorkflowJobModel.lease_until > func.clock_timestamp(),
            WorkflowJobModel.payload != {},
            live_payload(WorkflowJobModel, "workflow_jobs"),
        )
        .with_for_update()
    )
    if locked is None:
        raise WorkflowRunStateError("PLANNING_JOB_LEASE_LOST")


class PostgreSQLPlanningDraftReader:
    def __init__(self, session: AsyncSession, timezone: str = "Asia/Ho_Chi_Minh") -> None:
        self._session, self._timezone = session, timezone

    async def authorize(self, actor: AuthenticatedActor, run_id: UUID) -> None:
        membership = await self._session.scalar(
            select(MembershipModel)
            .execution_options(populate_existing=True)
            .where(
                MembershipModel.organization_id == actor.organization_id,
                MembershipModel.id == actor.membership_id,
            )
        )
        if (
            membership is None
            or not membership.is_active
            or membership.role not in {MembershipRole.ADMIN, MembershipRole.MANAGER}
            or membership.role != actor.role
        ):
            raise PlanningRunForbiddenError
        run = await self._session.scalar(
            select(WorkflowRunModel).where(
                WorkflowRunModel.organization_id == actor.organization_id,
                WorkflowRunModel.id == run_id,
                WorkflowRunModel.requested_by_membership_id == actor.membership_id,
            )
        )
        if run is None:
            raise PlanningRunNotFoundError

    async def get_snapshot(
        self, actor: AuthenticatedActor, draft_id: UUID, version: int | None
    ) -> PlanningDraftSnapshot:
        draft = await self._session.scalar(
            select(PlanningDraftModel).where(
                PlanningDraftModel.organization_id == actor.organization_id,
                PlanningDraftModel.id == draft_id,
                PlanningDraftModel.created_by_membership_id == actor.membership_id,
            )
        )
        if draft is None:
            raise PlanningRunNotFoundError
        await self.authorize(actor, draft.workflow_run_id)
        item = await self._session.scalar(
            select(PlanningDraftVersionModel).where(
                PlanningDraftVersionModel.organization_id == actor.organization_id,
                PlanningDraftVersionModel.draft_id == draft_id,
                PlanningDraftVersionModel.version_number
                == (version or draft.current_version_number),
            )
        )
        if item is None:
            raise PlanningRunNotFoundError
        raw = item.content
        content = DraftContent(
            content=raw["content"],
            question=raw.get("question"),
            validation=raw.get("validation", {}),
            versions=raw.get("versions", {}),
            change_summary=raw.get("change_summary"),
        )
        run = await self._session.get(WorkflowRunModel, draft.workflow_run_id)
        proposal = await self._session.scalar(
            select(ProposalModel).where(
                ProposalModel.organization_id == actor.organization_id,
                ProposalModel.workflow_run_id == draft.workflow_run_id,
            )
        )
        can_edit = (
            item.version_number == draft.current_version_number
            and run is not None
            and run.status in {"DRAFT_AVAILABLE", "WAITING_FOR_DECISION"}
            and (proposal is None or proposal.status not in {"APPROVED", "REJECTED"})
        )
        can_prepare = (
            can_edit
            and not content.validation.get("errors")
            and not content.validation.get("conflicts")
        )
        adaptive = content.content.get("schema_version") == "planning-draft.v2"
        if can_prepare and adaptive:
            can_prepare = has_task_with_preparation_fields(
                PlanningDraftV2.model_validate(content.content)
            )
        return PlanningDraftSnapshot(
            draft.id,
            draft.workflow_run_id,
            item.version_number,
            draft.current_version_number,
            item.fingerprint,
            content,
            can_prepare,
            datetime.now(ZoneInfo(self._timezone)).date() if can_prepare else None,
            can_edit=can_edit if adaptive else None,
        )

    async def require_live_context(self, actor: AuthenticatedActor, run_id: UUID) -> None:
        await assert_context_live(self._session, actor.organization_id, "workflow_runs", run_id)

    async def validation_context(
        self, actor: AuthenticatedActor, run: WorkflowRunModel
    ) -> PlanningValidationContext:
        run_id = run.id
        jobs = (
            await self._session.execute(
                select(
                    WorkflowJobModel.id, WorkflowJobModel.job_type, WorkflowJobModel.payload
                ).where(
                    WorkflowJobModel.organization_id == actor.organization_id,
                    WorkflowJobModel.workflow_run_id == run_id,
                    WorkflowJobModel.job_type.in_(("planning.start", "planning.resume")),
                    WorkflowJobModel.payload != {},
                    live_payload(WorkflowJobModel, "workflow_jobs"),
                )
            )
        ).all()
        sources = {f"message:{job.id}" for job in jobs}
        if run.input_goal_text.strip():
            sources.add(f"brief:{run_id}")
        raw_research = next(
            (
                job.payload.get("public_research")
                for job in jobs
                if job.job_type == "planning.start"
            ),
            None,
        )
        research = None
        if raw_research is not None:
            try:
                candidate = PlanningResearchEvidence.model_validate(raw_research)
                RetrievalActivationPolicy(get_settings).ensure_enabled()
                repository = PostgreSQLRetrievalRepository(self._session, actor)
                scope = await repository.bind(candidate.run_id, None, allow_terminal=True)
                if scope.specialist_child:
                    snapshots = await repository.load_sources(
                        tuple(source.evidence_id for source in candidate.sources)
                    )
                    if all(
                        snapshot.agent_run_id == candidate.run_id
                        and snapshot.owner_membership_id == actor.membership_id
                        and snapshot.expires_at > scope.now
                        and snapshot.source.fingerprint == binding.fingerprint
                        and hashlib.sha256(snapshot.source.text.encode()).hexdigest()
                        == binding.fingerprint
                        for snapshot, binding in zip(snapshots, candidate.sources, strict=True)
                    ):
                        research = candidate
                        sources.update(research.reference(s.evidence_id) for s in research.sources)
            except (RetrievalPolicyError, ValueError):
                pass
        return PlanningValidationContext(
            permitted_source_refs=frozenset(sources),
            public_research=research,
            public_research_unavailable=raw_research is not None and research is None,
        )


class PostgreSQLPlanningDraftRepository(PostgreSQLPlanningDraftReader):
    def __init__(
        self,
        transaction: PlanningRunTransaction,
        runtime: PlanningRuntimePort | None = None,
        timezone: str = "Asia/Ho_Chi_Minh",
    ) -> None:
        super().__init__(cast(AsyncSession, transaction.session), timezone)
        self._runtime = runtime
        self._transaction = transaction

    async def lock_adaptive_actor(self, actor: AuthenticatedActor, run_id: UUID) -> None:
        active = await self._session.scalar(
            select(func.lock_active_membership(actor.organization_id, actor.membership_id))
        )
        if not active or not await self._session.scalar(
            select(active_actor_scope(actor, manager=True))
        ):
            raise PlanningRunForbiddenError
        await self.authorize(actor, run_id)

    async def publish(
        self,
        actor: AuthenticatedActor,
        run_id: UUID,
        expected_version: int | None,
        draft: DraftContent,
        request_id: str,
        idempotency_key: str,
        fingerprint: str,
    ) -> PlanningDraftSnapshot:
        if draft.content.get("schema_version") in (
            "planning-draft.v2",
            "planning-draft-candidate.v1",
        ):
            raise ValueError("use the adaptive draft service for draft v2")
        replay = await self._lock_and_find_replay(actor, run_id, idempotency_key, fingerprint)
        if replay is not None:
            return await self.get_snapshot(
                actor, UUID(str(replay["draft_id"])), int(str(replay["version"]))
            )
        run, current = await self._publish_state(actor, run_id)
        number = current.current_version_number if current else 0
        if run.workflow_version == ADAPTIVE_WORKFLOW_VERSION:
            raise WorkflowRunStateError("an adaptive draft requires the adaptive draft service")
        if expected_version != (number or None):
            raise ResourceVersionMismatchError(number)
        if current is not None:
            snapshot = await self.get_snapshot(actor, current.id, number)
            if snapshot.content.content.get("schema_version") == "planning-draft.v2":
                raise WorkflowRunStateError("an adaptive draft requires a typed patch")
        binding = await self._persist_version(
            actor, run, current, draft, request_id, idempotency_key
        )
        self._save_replay(
            actor,
            run_id,
            idempotency_key,
            fingerprint,
            {
                "draft_id": str(binding.draft_id),
                "version": binding.draft_version,
            },
        )
        return await self.get_snapshot(actor, binding.draft_id, binding.draft_version)

    async def write_adaptive(
        self,
        *,
        actor: AuthenticatedActor,
        run_id: UUID,
        expected_binding: DraftBinding | None,
        build: BuildAdaptiveDraft,
        request_id: str,
        idempotency_key: str,
        fingerprint: str,
        execution: AdaptiveExecution | None = None,
    ) -> AdaptiveDraftReceipt:
        replay = await self._lock_and_find_replay(actor, run_id, idempotency_key, fingerprint)
        await assert_context_live(self._session, actor.organization_id, "workflow_runs", run_id)
        if execution is not None:
            await require_adaptive_job(self._session, actor, run_id, execution)
            await self.lock_adaptive_actor(actor, run_id)
        if replay is not None:
            return AdaptiveDraftReceipt.model_validate(replay["receipt"])
        run, current = await self._publish_state(actor, run_id)
        number = current.current_version_number if current else 0
        if (expected_binding.draft_version if expected_binding else 0) != number:
            raise ResourceVersionMismatchError(number)
        if (
            run.workflow_name != "project_planning"
            or run.workflow_version != ADAPTIVE_WORKFLOW_VERSION
        ):
            raise WorkflowRunStateError("adaptive drafts require an adaptive planning workflow")
        snapshot = await self.get_snapshot(actor, current.id, number) if current else None
        if expected_binding is not None and (
            snapshot is None
            or snapshot.draft_id != expected_binding.draft_id
            or snapshot.fingerprint != expected_binding.fingerprint
        ):
            raise ResourceVersionMismatchError(number)

        write = build(snapshot, await self.validation_context(actor, run))
        if execution is not None:
            write = replace(
                write,
                content=replace(
                    write.content,
                    versions={
                        "workflow": ADAPTIVE_WORKFLOW_VERSION,
                        "schema": "planning-draft.v2",
                        "prompt": "adaptive-planning.v1",
                        "locale": execution.locale,
                    },
                ),
            )
        if write.no_op:
            if expected_binding is None:
                raise WorkflowRunStateError("missing binding for an unchanged draft")
            binding = expected_binding
        else:
            binding = await self._persist_version(
                actor, run, current, write.content, request_id, idempotency_key
            )
        receipt = AdaptiveDraftReceipt(
            binding=binding,
            id_mapping=write.id_mapping,
            findings=write.findings,
            diff=write.diff,
            no_op=write.no_op,
        )
        self._save_replay(
            actor,
            run_id,
            idempotency_key,
            fingerprint,
            {"receipt": receipt.model_dump(mode="json")},
        )
        if execution is not None:
            await self.complete_adaptive_draft_job(actor, run, execution, binding)
            if write.no_op:
                await self._transaction.repository.append_event(
                    actor=actor,
                    run_id=run_id,
                    event_type="planning.draft.unchanged",
                    public_payload={
                        "draft_id": str(binding.draft_id),
                        "draft_version": binding.draft_version,
                        "fingerprint": binding.fingerprint,
                    },
                )
        return receipt

    async def complete_adaptive_draft_job(
        self,
        actor: AuthenticatedActor,
        run: WorkflowRunModel,
        execution: AdaptiveExecution,
        binding: DraftBinding,
    ) -> None:
        """Finish the job in the same transaction as its draft receipt."""

        repository = self._transaction.repository
        latest = await repository.get_latest_checkpoint(actor=actor, run_id=run.id)
        pending = await self._session.scalar(
            select(ProposalModel.approval_id).where(
                ProposalModel.organization_id == actor.organization_id,
                ProposalModel.workflow_run_id == run.id,
                ProposalModel.status == "READY_FOR_DECISION",
            )
        )
        node = "adaptive_draft_available"
        state: dict[str, object] = {}
        if pending is not None:
            previous = await self._session.scalar(
                select(WorkflowCheckpointModel)
                .where(
                    WorkflowCheckpointModel.organization_id == actor.organization_id,
                    WorkflowCheckpointModel.workflow_run_id == run.id,
                    WorkflowCheckpointModel.node == "await_manager_decision",
                    WorkflowCheckpointModel.state["approval_id"].astext == str(pending),
                )
                .order_by(WorkflowCheckpointModel.sequence.desc())
                .limit(1)
            )
            if previous is None:
                raise WorkflowRunStateError("pending review checkpoint is unavailable")
            node = previous.node
            state = dict(previous.state)
        status = (
            WorkflowRunStatus.WAITING_FOR_DECISION
            if pending is not None
            else WorkflowRunStatus.DRAFT_AVAILABLE
        )
        if run.status != status.value:
            run.status = status.value
            run.version += 1
            run.updated_at = datetime.now(UTC)
        await repository.save_checkpoint(
            checkpoint=WorkflowCheckpoint(
                id=uuid4(),
                organization_id=actor.organization_id,
                workflow_run_id=run.id,
                node=node,
                sequence=latest.sequence + 1 if latest else 1,
                state={
                    **state,
                    "workflow_version": ADAPTIVE_WORKFLOW_VERSION,
                    "schema_version": "planning-draft.v2",
                    "completed_execution_id": str(execution.job.id),
                    "locale": execution.locale,
                    "binding": binding.model_dump(mode="json"),
                },
            )
        )

    async def _lock_and_find_replay(
        self,
        actor: AuthenticatedActor,
        run_id: UUID,
        idempotency_key: str,
        fingerprint: str,
    ) -> dict[str, object] | None:
        await self.authorize(actor, run_id)
        await lock_planning_workflow(self._session, actor.organization_id, run_id)
        await self.authorize(actor, run_id)
        operation = f"planning.draft.publish:{run_id}"
        replay = await self._session.scalar(
            select(IdempotencyRecordModel).where(
                IdempotencyRecordModel.organization_id == actor.organization_id,
                IdempotencyRecordModel.actor_membership_id == actor.membership_id,
                IdempotencyRecordModel.operation == operation,
                IdempotencyRecordModel.idempotency_key == idempotency_key,
            )
        )
        if replay is not None:
            if replay.request_fingerprint != fingerprint or replay.response_body is None:
                raise IdempotencyKeyReusedError
            return cast(dict[str, object], replay.response_body)
        return None

    async def _publish_state(
        self, actor: AuthenticatedActor, run_id: UUID
    ) -> tuple[WorkflowRunModel, PlanningDraftModel | None]:
        run = await self._session.scalar(
            select(WorkflowRunModel)
            .where(
                WorkflowRunModel.organization_id == actor.organization_id,
                WorkflowRunModel.id == run_id,
            )
            .with_for_update()
        )
        if run is None or run.status not in {"RUNNING", "DRAFT_AVAILABLE", "WAITING_FOR_DECISION"}:
            raise WorkflowRunStateError
        current = await self._session.scalar(
            select(PlanningDraftModel)
            .where(
                PlanningDraftModel.organization_id == actor.organization_id,
                PlanningDraftModel.workflow_run_id == run_id,
            )
            .with_for_update()
        )
        decided = await self._session.scalar(
            select(ProposalModel.id).where(
                ProposalModel.organization_id == actor.organization_id,
                ProposalModel.workflow_run_id == run_id,
                ProposalModel.status.in_(["APPROVED", "REJECTED"]),
            )
        )
        if decided is not None:
            raise WorkflowRunStateError("decided plans cannot be changed")
        return run, current

    async def _persist_version(
        self,
        actor: AuthenticatedActor,
        run: WorkflowRunModel,
        current: PlanningDraftModel | None,
        draft: DraftContent,
        request_id: str,
        idempotency_key: str,
    ) -> DraftBinding:
        run_id = run.id
        number = current.current_version_number if current else 0
        if current is None:
            current = PlanningDraftModel(
                id=uuid4(),
                organization_id=actor.organization_id,
                workflow_run_id=run_id,
                created_by_membership_id=actor.membership_id,
                current_version_number=1,
                version=1,
            )
            self._session.add(current)
            await self._session.flush()
        else:
            current.current_version_number = number + 1
            current.version += 1
            current.updated_at = datetime.now(UTC)
        item = PlanningDraftVersionModel(
            id=uuid4(),
            organization_id=actor.organization_id,
            draft_id=current.id,
            version_number=number + 1,
            content=asdict(draft),
            fingerprint=draft_content_fingerprint(draft),
        )
        self._session.add(item)
        pending = await self._session.scalars(
            select(ProposalModel)
            .where(
                ProposalModel.organization_id == actor.organization_id,
                ProposalModel.workflow_run_id == run_id,
                ProposalModel.status.in_(["READY_FOR_DECISION", "DRAFT", "VALIDATING"]),
            )
            .with_for_update()
        )
        for proposal in pending:
            if proposal.approval_id is not None:
                approval = await self._session.scalar(
                    select(ApprovalModel)
                    .where(
                        ApprovalModel.organization_id == actor.organization_id,
                        ApprovalModel.id == proposal.approval_id,
                    )
                    .with_for_update()
                )
                if approval is not None and approval.status == "PENDING":
                    approval.status = "SUPERSEDED"
                    approval.version += 1
                    approval.updated_at = datetime.now(UTC)
                proposal.superseded_approval_id = proposal.approval_id
            proposal.approval_id = None
            proposal.status = "STALE"
            proposal.version += 1
            proposal.updated_at = datetime.now(UTC)
        run.status = "DRAFT_AVAILABLE"
        run.version += 1
        run.updated_at = datetime.now(UTC)
        event_type = "planning.draft.created" if number == 0 else "planning.draft.updated"
        if draft.validation.get("conflicts"):
            event_type = "planning.draft.conflicted"
        payload = {
            "draft_id": str(current.id),
            "draft_version": number + 1,
            "fingerprint": item.fingerprint,
            "state": "CONFLICTED" if draft.validation.get("conflicts") else "DRAFT_AVAILABLE",
            "summary": str(
                cast(
                    dict[str, object],
                    draft.content.get("objective", {})
                    if draft.content.get("schema_version") == "planning-draft.v2"
                    else cast(dict[str, object], draft.content.get("brief", {})).get(
                        "objective", {}
                    ),
                ).get("value", "Planning draft")
            ),
            "conflicts": [
                str(cast(dict[str, object], c).get("code", "PLANNING_CONFLICT"))
                for c in cast(list[object], draft.validation.get("conflicts", []))
            ],
        }
        event = await self._transaction.repository.append_event(
            event=WorkflowEvent(
                id=uuid4(),
                organization_id=actor.organization_id,
                workflow_run_id=run_id,
                sequence=0,
                event_type=event_type,
                public_payload=payload,
            )
        )
        await self._transaction.repository.enqueue_outbox_event(
            organization_id=actor.organization_id,
            event=OutboxEvent(
                id=uuid4(),
                organization_id=actor.organization_id,
                event_id=event.id,
                event_type=event_type,
                aggregate_type="workflow_run",
                aggregate_id=run_id,
                payload={
                    **payload,
                    "event_id": str(event.id),
                    "workflow_run_id": str(run_id),
                    "envelope_version": 1,
                },
            ),
        )
        self._session.add(
            AuditEventModel(
                id=uuid4(),
                organization_id=actor.organization_id,
                actor_membership_id=actor.membership_id,
                action=event_type,
                outcome=AuditOutcome.SUCCEEDED,
                resource_type="PLANNING_DRAFT",
                resource_id=current.id,
                request_id=request_id,
                idempotency_key=idempotency_key,
                before_data={"version": number},
                after_data={"version": number + 1},
                reason_data={},
            )
        )
        if draft.versions.get("execution_id"):
            latest = await self._transaction.repository.get_latest_checkpoint(
                actor=actor, run_id=run_id
            )
            await self._transaction.repository.save_checkpoint(
                checkpoint=WorkflowCheckpoint(
                    id=uuid4(),
                    organization_id=actor.organization_id,
                    workflow_run_id=run_id,
                    node="progressive_draft_available",
                    sequence=latest.sequence + 1 if latest else 1,
                    state={
                        "workflow_version": "3.0.0",
                        "schema_version": "planning-draft.v1",
                        "completed_execution_id": draft.versions["execution_id"],
                        "model_calls_used": int(draft.versions.get("model_calls_used", "0")),
                        "locale": draft.versions.get("locale", "en"),
                        "binding": {
                            "draft_id": str(current.id),
                            "draft_version": number + 1,
                            "fingerprint": item.fingerprint,
                        },
                        "question": draft.question,
                    },
                )
            )
        await self._session.flush()
        return DraftBinding(
            draft_id=current.id, draft_version=number + 1, fingerprint=item.fingerprint
        )

    def _save_replay(
        self,
        actor: AuthenticatedActor,
        run_id: UUID,
        idempotency_key: str,
        fingerprint: str,
        response_body: dict[str, object],
    ) -> None:
        self._session.add(
            IdempotencyRecordModel(
                id=uuid4(),
                organization_id=actor.organization_id,
                actor_membership_id=actor.membership_id,
                operation=f"planning.draft.publish:{run_id}",
                idempotency_key=idempotency_key,
                request_fingerprint=fingerprint,
                state=IdempotencyState.COMPLETED,
                response_status=200,
                response_body=response_body,
                expires_at=datetime.now(UTC) + timedelta(hours=24),
            )
        )

    async def prepare_action(
        self,
        *,
        actor: AuthenticatedActor,
        draft_id: UUID,
        expected_draft_version: int,
        anchor_date: date,
        request_id: str,
        idempotency_key: str,
        adaptive: AdaptivePreparation | None = None,
    ) -> PreparedPlanningAction:
        if self._runtime is None:
            raise ValueError("draft preparation is unavailable")
        from app.modules.planning_runs.adapters.draft_actions import prepare_draft_action

        return await prepare_draft_action(
            transaction=self._transaction,
            runtime=self._runtime,
            timezone=self._timezone,
            actor=actor,
            draft_id=draft_id,
            expected_draft_version=expected_draft_version,
            anchor_date=anchor_date,
            request_id=request_id,
            idempotency_key=idempotency_key,
            adaptive=adaptive,
        )

    async def audit_rejection(self, actor: AuthenticatedActor, request_id: str, code: str) -> None:
        await self._transaction.repository.audit_rejection(
            actor=actor, action="planning.draft.publish", request_id=request_id, reason_code=code
        )


def build_draft_transaction_factory(
    transaction_factory: object,
    *,
    runtime: PlanningRuntimePort | None = None,
    timezone: str = "Asia/Ho_Chi_Minh",
) -> DraftTransactionFactory:
    from collections.abc import Callable

    transactions = cast(Callable[[AuthenticatedActor], PlanningRunTransaction], transaction_factory)

    @asynccontextmanager
    async def transaction(actor: AuthenticatedActor) -> AsyncGenerator[PlanningDraftRepository]:
        async with transactions(actor) as unit:
            yield PostgreSQLPlanningDraftRepository(unit, runtime, timezone)
            await unit.commit()

    return transaction
