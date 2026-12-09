"""Compose the adaptive graph with job fencing and the typed draft application service."""

import asyncio
from typing import cast
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.modules.feedback.adapters.payload_repository import live_payload
from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.planning_runs.adapters.database_models import (
    PlanningDraftModel,
    WorkflowCheckpointModel,
    WorkflowJobModel,
    WorkflowRunModel,
)
from app.modules.planning_runs.adapters.draft_repository import (
    PostgreSQLPlanningDraftRepository,
    build_draft_transaction_factory,
    lock_planning_workflow,
    require_adaptive_job,
)
from app.modules.planning_runs.adapters.progressive_runtime import (
    ProgressiveBudgetGateway,
    TransactionFactory,
)
from app.modules.planning_runs.adapters.project_context import PlanningProjectContextReader
from app.modules.planning_runs.application.draft_ports import ADAPTIVE_WORKFLOW_VERSION
from app.modules.planning_runs.application.draft_service import (
    AdaptiveDraftIntegrityError,
    PlanningDraftService,
)
from app.modules.planning_runs.domain.drafts import AdaptiveEditSelection, AdaptiveExecution
from app.modules.planning_runs.domain.models import (
    PlanningRunForbiddenError,
    PlanningRunNotFoundError,
    ResourceVersionMismatchError,
    WorkflowCheckpoint,
    WorkflowJob,
    WorkflowRun,
    WorkflowRunStateError,
    WorkflowRunStatus,
)
from work_management_ai.agents.planning.contracts import (
    ADAPTIVE_PLANNING_MANIFESTS,
    PlanningProjectBinding,
)
from work_management_ai.runtime.manifests import GoalDirectedAgentManifest, load_yaml_resource
from work_management_ai.runtime.run_budget import BudgetedToolLoopGateway
from work_management_ai.schemas.adaptive_planning import PlanningDraftCandidate, PlanningDraftV2
from work_management_ai.schemas.progressive_planning import DraftBinding, PlanningQuestion
from work_management_ai.workflows.planning.adaptive_graph import (
    AdaptivePlanningRejection,
    AdaptivePlanningResult,
    AdaptivePlanningState,
    PlanningRepairFeedback,
    run_adaptive_planning,
)
from work_management_ai.workflows.planning.adaptive_patch import (
    DraftPatch,
    DraftReferenceError,
    RequestedChangeScope,
    ValidatedDraftScope,
)
from work_management_ai.workflows.planning.context import (
    PermittedPlanningContext,
    PlanningContextRequest,
)
from work_management_ai.workflows.planning.state import PlanningLocale


class AdaptiveContext:
    def __init__(
        self,
        transactions: TransactionFactory,
        actor: AuthenticatedActor,
        run: WorkflowRun,
        execution: AdaptiveExecution,
        project_context: PlanningProjectContextReader | None = None,
        project_binding: PlanningProjectBinding | None = None,
    ) -> None:
        self.transactions, self.actor, self.run, self.execution = (
            transactions,
            actor,
            run,
            execution,
        )
        self.project_context, self.project_binding = project_context, project_binding

    async def load_permitted_context(
        self, request: PlanningContextRequest
    ) -> PermittedPlanningContext:
        if (request.organization_id, request.actor_membership_id, request.run_id) != (
            self.actor.organization_id,
            self.actor.membership_id,
            self.run.id,
        ):
            raise PermissionError("adaptive planning context is unavailable")
        try:
            async with self.transactions(self.actor) as transaction:
                drafts = PostgreSQLPlanningDraftRepository(transaction)
                await drafts.authorize(self.actor, self.run.id)
                await drafts.require_live_context(self.actor, self.run.id)
                row = await transaction.session.get(WorkflowRunModel, self.run.id)
                if row is None:
                    raise PlanningRunNotFoundError
                context = await drafts.validation_context(self.actor, row)
        except (PlanningRunNotFoundError, PlanningRunForbiddenError, ValueError) as error:
            raise PermissionError("adaptive planning context is unavailable") from error
        facts: dict[str, object] = {
            "initial_goal": self.run.input_goal_text,
            "initial_goal_source": f"brief:{self.run.id}",
            "current_message_ref": f"message:{self.execution.job.id}",
        }
        research = context.public_research
        if research is not None:
            facts["public_research"] = {
                "claims": [
                    {
                        "text": claim.text,
                        "source_refs": [
                            research.reference(source) for source in claim.evidence_ids
                        ],
                    }
                    for claim in research.summary.claims
                ],
                "limitations": research.summary.limitations,
                "insufficient_evidence": research.summary.insufficient_evidence,
            }
        elif context.public_research_unavailable:
            facts["public_research_status"] = "REVALIDATION_REQUIRED"
        if self.project_binding is not None:
            current = (
                await self.project_context.read(self.actor, self.project_binding)
                if self.project_context is not None
                else None
            )
            facts["workspace_context"] = (
                current.model_dump(mode="json")
                if current is not None
                else {"status": "UNAVAILABLE"}
            )
        return PermittedPlanningContext(
            reference_ids=tuple(sorted(context.permitted_source_refs)),
            required_questions=(),
            structured_facts=facts,
        )


class AdaptivePersistence:
    def __init__(
        self,
        transactions: TransactionFactory,
        actor: AuthenticatedActor,
        execution: AdaptiveExecution,
        scope: ValidatedDraftScope | None,
    ) -> None:
        self.actor, self.execution, self.scope = actor, execution, scope
        self.transactions = transactions
        self.service = PlanningDraftService(
            transaction_factory=build_draft_transaction_factory(transactions)
        )

    def _args(self) -> dict[str, str]:
        key = f"adaptive:{self.execution.job.id}"
        return {"request_id": key, "idempotency_key": key}

    async def record_repair(
        self,
        codes: tuple[str, ...],
        candidate_digest: str | None,
        *,
        feedback: tuple[PlanningRepairFeedback, ...] = (),
    ) -> None:
        job = self.execution.job
        async with self.transactions(self.actor) as tx:
            session = cast(AsyncSession, tx.session)
            await lock_planning_workflow(session, self.actor.organization_id, job.workflow_run_id)
            await require_adaptive_job(session, self.actor, job.workflow_run_id, self.execution)
            reader = PostgreSQLPlanningDraftRepository(tx)
            await reader.lock_adaptive_actor(self.actor, job.workflow_run_id)
            await reader.require_live_context(self.actor, job.workflow_run_id)
            repository = tx.repository
            latest = await repository.get_latest_checkpoint(
                actor=self.actor, run_id=job.workflow_run_id
            )
            if latest is None or latest.state.get("execution_id") != str(job.id):
                raise WorkflowRunStateError("adaptive repair has no reserved model attempt")
            state = {
                **latest.state,
                "repair_codes": list(codes),
                "repair_feedback": [item.model_dump(mode="json") for item in feedback],
            }
            if candidate_digest is not None:
                state["rejected_candidate_digests"] = [
                    *latest.state.get("rejected_candidate_digests", []),
                    candidate_digest,
                ]
            await repository.save_checkpoint(
                checkpoint=WorkflowCheckpoint(
                    id=uuid4(),
                    organization_id=self.actor.organization_id,
                    workflow_run_id=job.workflow_run_id,
                    node="adaptive_repair",
                    sequence=latest.sequence + 1,
                    state=state,
                )
            )
            await tx.commit()

    async def save_candidate(self, candidate: PlanningDraftCandidate) -> DraftBinding:
        try:
            result = await self.service.save_adaptive_candidate(
                actor=self.actor,
                run_id=self.execution.job.workflow_run_id,
                candidate=candidate,
                execution=self.execution,
                **self._args(),
            )
        except AdaptiveDraftIntegrityError as error:
            raise AdaptivePlanningRejection.from_save_findings(
                error.blockers, error.local_ids
            ) from error
        except DraftReferenceError as error:
            raise AdaptivePlanningRejection.from_reference(error) from error
        except (PlanningRunForbiddenError, PlanningRunNotFoundError) as error:
            raise AdaptivePlanningRejection(
                ("PLANNING_ROLE_FORBIDDEN",), repairable=False
            ) from error
        except ValueError as error:
            raise AdaptivePlanningRejection(("DRAFT_REFERENCES_INVALID",)) from error
        return result.binding

    async def patch_draft(
        self, patch: DraftPatch, requested_scope: RequestedChangeScope
    ) -> DraftBinding:
        if self.scope is None:
            raise AdaptivePlanningRejection(("REVISION_SCOPE_UNAVAILABLE",), repairable=False)
        try:
            result = await self.service.patch_adaptive_draft(
                actor=self.actor,
                run_id=self.execution.job.workflow_run_id,
                patch=patch,
                requested_scope=requested_scope,
                verified_scope=self.scope,
                execution=self.execution,
                **self._args(),
            )
        except AdaptiveDraftIntegrityError as error:
            raise AdaptivePlanningRejection.from_save_findings(
                error.blockers, error.local_ids
            ) from error
        except DraftReferenceError as error:
            raise AdaptivePlanningRejection.from_reference(error) from error
        except (PlanningRunForbiddenError, PlanningRunNotFoundError) as error:
            raise AdaptivePlanningRejection(
                ("PLANNING_ROLE_FORBIDDEN",), repairable=False
            ) from error
        except ValueError as error:
            raise AdaptivePlanningRejection(("PATCH_INVALID_OR_OUTSIDE_SCOPE",)) from error
        return result.binding


async def _finish_without_write(
    transactions: TransactionFactory,
    actor: AuthenticatedActor,
    execution: AdaptiveExecution,
    result: AdaptivePlanningResult,
    clarification_jobs: tuple[UUID, ...],
) -> None:
    job = execution.job
    async with transactions(actor) as tx:
        session = cast(AsyncSession, tx.session)
        await lock_planning_workflow(session, actor.organization_id, job.workflow_run_id)
        await require_adaptive_job(session, actor, job.workflow_run_id, execution)
        reader = PostgreSQLPlanningDraftRepository(tx)
        await reader.lock_adaptive_actor(actor, job.workflow_run_id)
        await reader.require_live_context(actor, job.workflow_run_id)
        repository = tx.repository
        run = await repository.get_workflow_run(actor=actor, run_id=job.workflow_run_id)
        if run is None or run.status is not WorkflowRunStatus.RUNNING:
            raise WorkflowRunStateError("adaptive workflow changed")
        latest = await repository.get_latest_checkpoint(actor=actor, run_id=run.id)
        if latest and latest.state.get("completed_execution_id") == str(job.id):
            return
        if result.question is not None:
            waiting_run = run.mark_needs_input()
            await repository.update_workflow_run(actor=actor, run=waiting_run)
            await repository.save_checkpoint(
                checkpoint=WorkflowCheckpoint(
                    id=uuid4(),
                    organization_id=actor.organization_id,
                    workflow_run_id=run.id,
                    node="await_manager_input",
                    sequence=latest.sequence + 1 if latest else 1,
                    state={
                        "workflow_version": ADAPTIVE_WORKFLOW_VERSION,
                        "schema_version": "planning-draft.v2",
                        "completed_execution_id": str(job.id),
                        "locale": execution.locale,
                        "question": result.question.model_dump(mode="json"),
                        "clarification_jobs": [str(item) for item in (*clarification_jobs, job.id)],
                        "binding": result.binding.model_dump(mode="json")
                        if result.binding
                        else None,
                    },
                )
            )
            await repository.append_event(
                actor=actor,
                run_id=run.id,
                event_type="workflow.needs_input",
                public_payload={
                    "question": result.question.text,
                    "question_id": result.question.id,
                    "workflow_run_version": waiting_run.version,
                    "progressive": True,
                },
            )
        else:
            code = result.safe_error_code or "ADAPTIVE_PLANNING_FAILED"
            if result.binding is None:
                await repository.update_workflow_run(actor=actor, run=run.mark_failed(code))
            else:
                row = await session.get(WorkflowRunModel, run.id)
                if row is None:
                    raise PlanningRunNotFoundError
                await reader.complete_adaptive_draft_job(actor, row, execution, result.binding)
            await repository.append_event(
                actor=actor,
                run_id=run.id,
                event_type="workflow.failed"
                if result.binding is None
                else "proposal.revision_failed",
                public_payload={"safe_error_code": code},
            )
        await tx.commit()


async def _clarification_history(
    session: AsyncSession, run: WorkflowRun, checkpoint: WorkflowCheckpoint | None
) -> list[WorkflowJobModel]:
    values = cast(list[str], checkpoint.state.get("clarification_jobs", [])) if checkpoint else []
    if not values:
        return []
    ids = tuple(UUID(value) for value in values)
    rows = await session.scalars(
        select(WorkflowJobModel).where(
            WorkflowJobModel.organization_id == run.organization_id,
            WorkflowJobModel.workflow_run_id == run.id,
            WorkflowJobModel.id.in_(ids),
            WorkflowJobModel.job_type.in_(("planning.start", "planning.resume")),
            WorkflowJobModel.payload != {},
            live_payload(WorkflowJobModel, "workflow_jobs"),
        )
    )
    by_id = {row.id: row for row in rows}
    if len(by_id) != len(ids):
        raise PlanningRunNotFoundError("adaptive clarification context is unavailable")
    return [by_id[job_id] for job_id in ids]


async def execute_adaptive_job(
    *,
    settings: Settings,
    transactions: TransactionFactory,
    actor: AuthenticatedActor,
    run: WorkflowRun,
    job: WorkflowJob,
    worker_id: str,
    project_context: PlanningProjectContextReader | None = None,
) -> None:
    from app.modules.planning_runs.adapters.ai_runtime import (
        WorkflowRecordingModelGateway,
        build_model_gateway,
    )

    locale: PlanningLocale = "vi" if job.payload.get("locale") == "vi" else "en"
    execution = AdaptiveExecution(job, worker_id, locale)
    binding: DraftBinding | None = None
    draft: PlanningDraftV2 | None = None
    question: PlanningQuestion | None = None
    authorized: RequestedChangeScope | None = None
    verified: ValidatedDraftScope | None = None

    async with transactions(actor) as tx:
        session = cast(AsyncSession, tx.session)
        await lock_planning_workflow(session, actor.organization_id, run.id)
        await require_adaptive_job(session, actor, run.id, execution)
        reader = PostgreSQLPlanningDraftRepository(tx)
        await reader.authorize(actor, run.id)
        await reader.require_live_context(actor, run.id)
        latest = await tx.repository.get_latest_checkpoint(actor=actor, run_id=run.id)
        completed = await session.scalar(
            select(WorkflowCheckpointModel.id)
            .where(
                WorkflowCheckpointModel.organization_id == actor.organization_id,
                WorkflowCheckpointModel.workflow_run_id == run.id,
                WorkflowCheckpointModel.state["completed_execution_id"].astext == str(job.id),
            )
            .limit(1)
        )
        if completed is not None:
            return
        if job.job_type == "planning.resume" and (
            latest is None
            or (
                latest.sequence != job.payload.get("checkpoint_sequence")
                and latest.state.get("execution_id") != str(job.id)
            )
        ):
            raise WorkflowRunStateError("adaptive resume checkpoint changed")
        current = await tx.repository.get_workflow_run(actor=actor, run_id=run.id)
        if current is None:
            raise PlanningRunNotFoundError
        if current.status is WorkflowRunStatus.QUEUED:
            current = await tx.repository.update_workflow_run(
                actor=actor, run=current.mark_running()
            )
        elif current.status is not WorkflowRunStatus.RUNNING:
            return
        run = current
        stored = await session.scalar(
            select(PlanningDraftModel).where(
                PlanningDraftModel.organization_id == actor.organization_id,
                PlanningDraftModel.workflow_run_id == run.id,
            )
        )
        if stored is not None:
            snapshot = await reader.get_snapshot(actor, stored.id, None)
            binding = DraftBinding(
                draft_id=snapshot.draft_id,
                draft_version=snapshot.draft_version,
                fingerprint=snapshot.fingerprint,
            )
            if job.payload.get("expected_draft_version") not in (None, binding.draft_version):
                raise ResourceVersionMismatchError(binding.draft_version)
            draft = PlanningDraftV2.model_validate(snapshot.content.content)
        if latest and latest.state.get("question") is not None:
            question = PlanningQuestion.model_validate(latest.state["question"])
        history = await _clarification_history(session, run, latest)
        messages = [(item.id, item.payload) for item in history] + [(job.id, job.payload)]
        root_payload = messages[0][1]
        brief = str(root_payload.get("manager_message", run.input_goal_text))
        answers = tuple(
            (f"message:{message_id}", str(payload["manager_message"]))
            for message_id, payload in messages[1:]
            if "manager_message" in payload
        )
        selection_source = next(
            (
                (source, payload["adaptive_edit"])
                for source, payload in reversed(messages)
                if payload.get("adaptive_edit") is not None
            ),
            None,
        )
        if selection_source is not None:
            source, edit = selection_source
            selection = AdaptiveEditSelection.model_validate(edit)
            if binding is None or binding != selection.binding:
                raise ResourceVersionMismatchError(binding.draft_version if binding else 0)
            authorized = RequestedChangeScope.model_validate(
                {
                    **selection.scope.model_dump(mode="json"),
                    "evidence_refs": (f"message:{source}",),
                }
            )
            verified = ValidatedDraftScope(
                binding=binding,
                target_ids=frozenset(authorized.target_ids),
                operations=frozenset(authorized.operations),
                source_refs=frozenset(authorized.evidence_refs),
                field_masks=authorized.field_masks,
                node_grants=authorized.node_grants,
                edge_grants=authorized.edge_grants,
            )
        pinned_version: object = job.payload.get("planning_agent_version")
        project_input = next(
            (
                payload["project_context"]
                for _, payload in reversed(messages)
                if payload.get("project_context") is not None
            ),
            None,
        )
        if job.job_type == "planning.resume":
            start_payload = await session.scalar(
                select(WorkflowJobModel.payload).where(
                    WorkflowJobModel.organization_id == run.organization_id,
                    WorkflowJobModel.workflow_run_id == run.id,
                    WorkflowJobModel.job_type == "planning.start",
                    live_payload(WorkflowJobModel, "workflow_jobs"),
                )
            )
            pinned_version = start_payload.get("planning_agent_version") if start_payload else None
            if project_input is None and start_payload is not None:
                project_input = start_payload.get("project_context")
        project_binding = (
            PlanningProjectBinding.model_validate(project_input)
            if project_input is not None
            else None
        )
        skill_refs: tuple[str, ...] = ()
        if pinned_version is not None:
            if (
                not isinstance(pinned_version, str)
                or pinned_version not in ADAPTIVE_PLANNING_MANIFESTS
            ):
                raise WorkflowRunStateError("adaptive planning agent pin unavailable")
            skill_refs = load_yaml_resource(
                "work_management_ai.agents.planning",
                ADAPTIVE_PLANNING_MANIFESTS[pinned_version],
                GoalDirectedAgentManifest,
            ).allowed_skills
        progress = (
            latest.state if latest and latest.state.get("execution_id") == str(job.id) else {}
        )
        await tx.commit()

    state = AdaptivePlanningState(
        run.id,
        run.organization_id,
        actor.membership_id,
        actor.role.value,
        locale,
        brief,
        current_draft=draft,
        current_binding=binding,
        authorized_scope=authorized,
        pending_question=question,
        manager_answers=answers,
        model_calls_used=int(progress.get("model_calls_used", 0)),
        repair_codes=tuple(progress.get("repair_codes", ())),
        repair_feedback=tuple(
            PlanningRepairFeedback.model_validate(item)
            for item in progress.get("repair_feedback", ())
        ),
        rejected_candidate_digests=tuple(progress.get("rejected_candidate_digests", ())),
        skill_refs=skill_refs,
    )
    gateway = ProgressiveBudgetGateway(
        WorkflowRecordingModelGateway(
            gateway=BudgetedToolLoopGateway(build_model_gateway(settings)),
            transaction_factory=transactions,
            organization_id=run.organization_id,
            workflow_run_id=run.id,
        ),
        transactions,
        actor,
        run.id,
        job.id,
        execution=execution,
    )
    async with asyncio.timeout(120):
        result = await run_adaptive_planning(
            state,
            gateway=gateway,
            context_port=AdaptiveContext(
                transactions, actor, run, execution, project_context, project_binding
            ),
            persistence=AdaptivePersistence(transactions, actor, execution, verified),
        )
    if result.safe_error_code in {"PLANNING_ROLE_FORBIDDEN", "PLANNING_CONTEXT_UNAVAILABLE"}:
        raise PlanningRunForbiddenError
    if result.outcome != "DRAFT_AVAILABLE":
        await _finish_without_write(
            transactions, actor, execution, result, tuple(item.id for item in history)
        )
