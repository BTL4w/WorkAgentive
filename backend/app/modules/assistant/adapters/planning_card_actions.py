"""Resolve accepted Planning card commands and run them under the Assistant job claim."""

from dataclasses import dataclass
from datetime import date
from typing import Literal
from uuid import UUID, uuid5

from pydantic import BaseModel, ValidationError

from app.modules.assistant.adapters.session_continuations import PostgreSQLContinuations
from app.modules.assistant.application.ports import AssistantTransactionFactory
from app.modules.assistant.domain.models import (
    AgentRun,
    AgentRunStatus,
    AssistantJob,
    AssistantTurn,
    OrchestrationRunStatus,
)
from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.organization.domain.roles import MembershipRole
from app.modules.planning_runs.adapters.transaction import planning_card_claim
from app.modules.planning_runs.application.draft_ports import ADAPTIVE_WORKFLOW_VERSION
from app.modules.planning_runs.application.draft_service import PlanningDraftService
from app.modules.planning_runs.application.proposal_service import ProposalService
from app.modules.planning_runs.application.run_service import PlanningRunService
from app.modules.planning_runs.domain.drafts import AdaptiveEditSelection, AdaptivePreparation
from app.modules.planning_runs.domain.models import (
    PlanningRunDomainError,
    PlanningRunForbiddenError,
    PlanningRunNotFoundError,
    ProposalValidationError,
    ResourceVersionMismatchError,
    WorkflowRunStatus,
)
from work_management_ai.runtime.manifests import (
    canonical_manifest_fingerprint,
    load_agent_manifest_resource,
)
from work_management_ai.schemas.progressive_planning import DraftBinding
from work_management_ai.workflows.planning.adaptive_materialization import MaterializationScope
from work_management_ai.workflows.planning.adaptive_patch import DraftScopeSelection


class _AcceptedPlanningCard(BaseModel):
    kind: Literal[
        "PLANNING_DRAFT_UPDATE", "PLANNING_DRAFT_PREPARE", "PLANNING_REVISE", "PLANNING_INPUT"
    ]
    workflow_run_id: UUID
    schema_version: Literal["1.0", "2.0"] | None = None
    draft_id: UUID | None = None
    draft_version: int | None = None
    draft_fingerprint: str | None = None
    expected_version: int | None = None
    proposal_id: UUID | None = None
    anchor_date: date | None = None
    adaptive_edit: DraftScopeSelection | None = None
    adaptive_scope: MaterializationScope | None = None


@dataclass(frozen=True, slots=True)
class BoundPlanningCardAction:
    workflow_run_id: UUID
    workflow_version: str
    operation: Literal["PREPARE_ACTION", "UPDATE_DRAFT", "RESUME_INPUT"]
    event_cursor: int
    binding: DraftBinding | None = None
    anchor_date: date | None = None
    preparation: AdaptivePreparation | None = None
    edit: AdaptiveEditSelection | None = None
    source_proposal: tuple[UUID, int] | None = None
    expected_workflow_version: int | None = None


class PlanningCardActionHandler:
    def __init__(
        self,
        *,
        transactions: AssistantTransactionFactory,
        runs: PlanningRunService,
        drafts: PlanningDraftService,
        proposals: ProposalService,
    ) -> None:
        self.transactions, self.runs, self.drafts, self.proposals = (
            transactions,
            runs,
            drafts,
            proposals,
        )

    async def resolve(
        self, *, actor: AuthenticatedActor, turn: AssistantTurn, job: AssistantJob
    ) -> BoundPlanningCardAction | None:
        if job.job_type != "assistant.turn.execute":
            return None
        if (turn.id, turn.conversation_id, turn.organization_id, turn.actor_membership_id) != (
            job.turn_id,
            job.conversation_id,
            actor.organization_id,
            actor.membership_id,
        ):
            raise PlanningRunNotFoundError
        async with self.transactions(actor) as tx:
            await tx.repository.assert_job_claim(job=job)
            raw = await tx.repository.get_accepted_planning_action(
                organization_id=actor.organization_id, turn_id=turn.id
            )
            if raw is None or raw.get("kind") not in {
                "PLANNING_DRAFT_UPDATE",
                "PLANNING_DRAFT_PREPARE",
                "PLANNING_REVISE",
                "PLANNING_INPUT",
            }:
                return None
            card = _AcceptedPlanningCard.model_validate(raw)
            # Keep the older proposal and input contracts on their prior handler.
            if card.kind == "PLANNING_REVISE" and card.schema_version != "2.0":
                return None
            linked = await tx.repository.has_planning_conversation_link(
                actor=actor, turn_id=turn.id, workflow_run_id=card.workflow_run_id
            )
        if actor.role not in {MembershipRole.ADMIN, MembershipRole.MANAGER}:
            raise PlanningRunForbiddenError
        if not linked:
            raise PlanningRunNotFoundError
        workflow = await self.runs.get_workflow_run_snapshot(
            actor=actor, run_id=card.workflow_run_id
        )
        run = workflow.run
        if run.requested_by_membership_id != actor.membership_id:
            raise PlanningRunNotFoundError
        cursor = max((event.sequence for event in workflow.events), default=0)
        adaptive = run.workflow_version == ADAPTIVE_WORKFLOW_VERSION
        if card.kind == "PLANNING_INPUT":
            if not adaptive and card.schema_version != "2.0":
                return None
            if not adaptive or card.schema_version != "2.0" or card.expected_version is None:
                raise ValueError("missing adaptive question binding")
            return BoundPlanningCardAction(
                run.id,
                run.workflow_version,
                "RESUME_INPUT",
                cursor,
                expected_workflow_version=card.expected_version,
            )
        if adaptive != (card.schema_version == "2.0"):
            raise ValueError("card does not match workflow contract")
        source_proposal = None
        if card.kind == "PLANNING_REVISE":
            if card.proposal_id is None or card.expected_version is None:
                raise ValueError("missing proposal binding")
            proposal, version = await self.proposals.get_proposal_version(
                actor=actor, proposal_id=card.proposal_id, version_number=card.expected_version
            )
            if proposal.workflow_run_id != run.id or version.planning_review is None:
                raise PlanningRunNotFoundError
            binding = version.planning_review.binding
            source_proposal = (proposal.id, version.version_number)
        else:
            if (
                card.draft_id is None
                or card.draft_version is None
                or card.expected_version != card.draft_version
            ):
                raise ValueError("missing draft binding")
            snapshot = await self.drafts.get_snapshot(
                actor=actor, draft_id=card.draft_id, version=card.draft_version
            )
            if snapshot.workflow_run_id != run.id:
                raise PlanningRunNotFoundError
            if adaptive and card.draft_fingerprint != snapshot.fingerprint:
                raise ResourceVersionMismatchError(snapshot.current_version)
            binding = DraftBinding(
                draft_id=snapshot.draft_id,
                draft_version=snapshot.draft_version,
                fingerprint=snapshot.fingerprint,
            )
        if card.kind == "PLANNING_DRAFT_PREPARE":
            if card.anchor_date is None or (adaptive and card.adaptive_scope is None):
                raise ValueError("missing prepare scope")
            return BoundPlanningCardAction(
                run.id,
                run.workflow_version,
                "PREPARE_ACTION",
                cursor,
                binding,
                card.anchor_date,
                preparation=AdaptivePreparation(binding=binding, scope=card.adaptive_scope)
                if card.adaptive_scope is not None
                else None,
            )
        if adaptive and card.adaptive_edit is None:
            raise ValueError("missing edit scope")
        return BoundPlanningCardAction(
            run.id,
            run.workflow_version,
            "UPDATE_DRAFT",
            cursor,
            binding,
            edit=AdaptiveEditSelection(binding=binding, scope=card.adaptive_edit)
            if card.adaptive_edit is not None
            else None,
            source_proposal=source_proposal,
        )

    async def execute_job(
        self, *, actor: AuthenticatedActor, turn: AssistantTurn, job: AssistantJob
    ) -> bool:
        child: AgentRun | None = None
        bound: BoundPlanningCardAction | None = None
        try:
            bound = await self.resolve(actor=actor, turn=turn, job=job)
            if bound is None:
                return False
            child = await self._start(actor, job, bound)
            if child is None:
                return True
            block, result = await self._perform(actor, turn, job, bound)
            error_code = None
        except (PlanningRunDomainError, ValidationError, ValueError) as error:
            error_code = _card_error(error)
            block = {
                "kind": "safe_error",
                "code": error_code,
                "message_key": "assistant.draft.unavailable",
                "manual_fallback": "PROJECT_TASK_EDITOR",
            }
            result = {}
        async with self.transactions(actor) as tx:
            await tx.repository.assert_job_claim(job=job)
            run = await tx.repository.begin_orchestration(job=job)
            if run.status is OrchestrationRunStatus.RUNNING:
                if child is not None and bound is not None:
                    if error_code is None:
                        if bound.expected_workflow_version is not None:
                            await PostgreSQLContinuations(tx.session).complete_planning_question(
                                actor, job, bound.workflow_run_id, bound.expected_workflow_version
                            )
                        await tx.repository.link_agent_workflow_run(
                            organization_id=actor.organization_id,
                            agent_run_id=child.id,
                            workflow_run_id=bound.workflow_run_id,
                        )
                    if child.status is AgentRunStatus.RUNNING:
                        await tx.repository.finish_agent_run(
                            run=child.mark_failed(error_code)
                            if error_code
                            else child.mark_awaiting(
                                status=AgentRunStatus.AWAITING_HUMAN,
                                typed_output=result,
                                stop_reason="PLANNING_CARD_ACCEPTED",
                            )
                        )
                await tx.repository.append_assistant_blocks(
                    job=job, blocks=(block,), dedupe_key=f"planning-card:{turn.id}"
                )
                await tx.repository.finish_orchestration(
                    job=job,
                    status="FAILED" if error_code else "AWAITING_HUMAN",
                    stop_reason=error_code or "PLANNING_CARD_ACCEPTED",
                    safe_error_code=error_code,
                )
        return True

    async def _start(
        self, actor: AuthenticatedActor, job: AssistantJob, bound: BoundPlanningCardAction
    ) -> AgentRun | None:
        manifest = load_agent_manifest_resource(
            "work_management_ai.agents.planning",
            "agent.adaptive.yaml"
            if bound.workflow_version == ADAPTIVE_WORKFLOW_VERSION
            else "agent.yaml",
        )
        async with self.transactions(actor) as tx:
            await tx.repository.assert_job_claim(job=job)
            run = await tx.repository.begin_orchestration(job=job)
            if run.status is not OrchestrationRunStatus.RUNNING:
                return None
            child_id = uuid5(run.id, "planning-card")
            prior = await tx.repository.get_agent_run(
                organization_id=actor.organization_id, run_id=child_id
            )
            if prior is not None:
                return prior
            return await tx.repository.append_agent_run(
                run=AgentRun.create(
                    id=child_id,
                    organization_id=actor.organization_id,
                    orchestration_run_id=run.id,
                    agent_id="planning",
                    agent_version=manifest.agent.version,
                    manifest_fingerprint=canonical_manifest_fingerprint(manifest),
                    capability="planning.resume",
                    typed_input={"operation": bound.operation},
                    budget=manifest.runtime.model_dump(mode="json"),
                    projected_workflow_sequence=bound.event_cursor,
                ).mark_running()
            )

    async def _perform(
        self,
        actor: AuthenticatedActor,
        turn: AssistantTurn,
        job: AssistantJob,
        bound: BoundPlanningCardAction,
    ) -> tuple[dict[str, object], dict[str, object]]:
        key = f"assistant:planning-card:{turn.id}"
        with planning_card_claim(actor, job):
            if bound.operation == "PREPARE_ACTION":
                assert bound.binding is not None and bound.anchor_date is not None
                receipt = await self.drafts.prepare_action(
                    actor=actor,
                    draft_id=bound.binding.draft_id,
                    expected_draft_version=bound.binding.draft_version,
                    anchor_date=bound.anchor_date,
                    request_id=key,
                    idempotency_key=key,
                    adaptive=bound.preparation,
                )
                status = WorkflowRunStatus.WAITING_FOR_DECISION.value
                result: dict[str, object] = {
                    "proposal_id": str(receipt.proposal_id),
                    "proposal_version": receipt.proposal_version,
                    "approval_id": str(receipt.approval_id),
                }
            else:
                resumed = await self.runs.post_manager_message(
                    actor=actor,
                    run_id=bound.workflow_run_id,
                    message=turn.objective,
                    request_id=key,
                    idempotency_key=key,
                    draft_id=bound.binding.draft_id if bound.binding else None,
                    expected_draft_version=bound.binding.draft_version if bound.binding else None,
                    expected_workflow_version=bound.expected_workflow_version,
                    adaptive_edit=bound.edit,
                    source_proposal=bound.source_proposal,
                )
                status = resumed.run.status.value
                result = {}
        return (
            {
                "kind": "planning_run",
                "workflow_run_id": str(bound.workflow_run_id),
                "status": status,
            },
            {"workflow_run_id": str(bound.workflow_run_id), "workflow_status": status, **result},
        )


def _card_error(error: Exception) -> str:
    if isinstance(error, ResourceVersionMismatchError):
        return "RESOURCE_VERSION_MISMATCH"
    if isinstance(error, PlanningRunForbiddenError):
        return "FORBIDDEN"
    if isinstance(error, PlanningRunNotFoundError):
        return "PLANNING_RUN_NOT_FOUND"
    if isinstance(error, ProposalValidationError):
        return "PLANNING_REVIEW_BLOCKED"
    return "PLANNING_CARD_ACTION_UNAVAILABLE"
