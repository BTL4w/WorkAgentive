"""Read and execute adaptive Planning goals with conversation-bound references."""

from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import cast
from uuid import NAMESPACE_URL, UUID, uuid5

from app.modules.assistant.application.ports import AssistantTransactionFactory
from app.modules.assistant.domain.models import AssistantTurn, MessageRole
from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.people_capacity.application.simulation_service import SimulationService
from app.modules.planning_runs.adapters.project_context import PlanningProjectContextReader
from app.modules.planning_runs.application.draft_service import PlanningDraftService
from app.modules.planning_runs.application.proposal_service import ProposalService
from app.modules.planning_runs.application.run_service import PlanningRunService, fingerprint
from app.modules.planning_runs.domain.drafts import AdaptiveEditSelection, PlanningDraftSnapshot
from app.modules.planning_runs.domain.models import (
    PlanningRunDomainError,
    PlanningRunForbiddenError,
    PlanningRunNotFoundError,
    Proposal,
    ProposalVersion,
    ResourceVersionMismatchError,
    WorkflowRun,
    WorkflowRunStatus,
)
from work_management_ai.agents.planning.contracts import (
    ADAPTIVE_PLANNING_AGENT_VERSION,
    ADAPTIVE_PLANNING_MANIFESTS,
    AdaptivePlanningError,
    AdaptivePlanningGoal,
    AdaptivePlanningReceipt,
    PlanningAgentOutput,
    PlanningOperation,
    PlanningProjectBinding,
    PlanningProjectRequest,
)
from work_management_ai.runtime.contracts import AgentHandoffV2, ContextReference
from work_management_ai.schemas.adaptive_planning import PlanningDraftV2
from work_management_ai.schemas.progressive_planning import DraftBinding
from work_management_ai.tools.planning.exploration import ExplorationInput, ExplorationResult
from work_management_ai.tools.planning.simulation import SimulationInput, SimulationResult
from work_management_ai.workflows.planning.adaptive_materialization import (
    PlanningReviewV1,
    SharedPlanOutline,
    shareable_plan_outline,
)
from work_management_ai.workflows.planning.adaptive_patch import validate_chat_edit_scope


def _proposal_digest(version: ProposalVersion) -> str:
    if version.planning_review is not None:
        return version.planning_review.fingerprint
    return fingerprint("planning.proposal.version", version.content)


def _brief_digest(brief: str) -> str:
    return fingerprint("planning.workflow.brief", {"brief": brief})


class PlanningReferences:
    RESOURCE_TYPES = frozenset({"PLANNING_DRAFT", "PLANNING_PROPOSAL", "PLANNING_WORKFLOW_RUN"})

    def __init__(
        self,
        *,
        transactions: AssistantTransactionFactory,
        runs: PlanningRunService,
        drafts: PlanningDraftService,
        proposals: ProposalService,
    ) -> None:
        self.transactions = transactions
        self.runs, self.drafts, self.proposals = runs, drafts, proposals

    async def read(
        self, actor: AuthenticatedActor, turn_id: UUID, ref: ContextReference
    ) -> PlanningDraftSnapshot | tuple[Proposal, ProposalVersion] | WorkflowRun:
        if ref.organization_id != actor.organization_id or ref.version is None:
            raise PlanningRunNotFoundError
        if ref.resource_type == "PLANNING_DRAFT":
            value = await self.drafts.get_snapshot(
                actor=actor, draft_id=ref.resource_id, version=ref.version
            )
            if ref.fingerprint != value.fingerprint:
                raise PlanningRunNotFoundError
            workflow_id = value.workflow_run_id
            resource = value
        elif ref.resource_type == "PLANNING_PROPOSAL":
            proposal, version = await self.proposals.get_proposal_version(
                actor=actor, proposal_id=ref.resource_id, version_number=ref.version
            )
            if ref.fingerprint != _proposal_digest(version):
                raise PlanningRunNotFoundError
            workflow_id = proposal.workflow_run_id
            resource = (proposal, version)
        elif ref.resource_type == "PLANNING_WORKFLOW_RUN":
            run = await self.runs.get_workflow_run(actor=actor, run_id=ref.resource_id)
            if run.version != ref.version or run.requested_by_membership_id != actor.membership_id:
                raise PlanningRunNotFoundError
            if ref.fingerprint is not None and (
                not run.input_goal_text.strip()
                or ref.fingerprint != _brief_digest(run.input_goal_text)
            ):
                raise PlanningRunNotFoundError
            workflow_id = run.id
            resource = run
        else:
            raise PlanningRunNotFoundError
        async with self.transactions(actor) as tx:
            if not await tx.repository.has_planning_conversation_link(
                actor=actor, turn_id=turn_id, workflow_run_id=workflow_id
            ):
                raise PlanningRunNotFoundError
        return resource

    async def verify(self, actor: AuthenticatedActor, turn_id: UUID, ref: ContextReference) -> bool:
        try:
            await self.read(actor, turn_id, ref)
        except (PlanningRunDomainError, ValueError):
            return False
        return True

    async def from_conversation(
        self, actor: AuthenticatedActor, turn: AssistantTurn
    ) -> tuple[ContextReference, ...]:
        async with self.transactions(actor) as tx:
            snapshot = await tx.repository.get_conversation_snapshot(
                actor=actor, conversation_id=turn.conversation_id
            )
        if snapshot is None:
            return ()
        found: dict[tuple[str, UUID, int | None], ContextReference] = {}
        for message in reversed(snapshot.messages[-32:]):
            if message.role is not MessageRole.ASSISTANT:
                continue
            for block in message.content_blocks:
                kind = block.get("kind")
                if kind not in {"planning_draft", "proposal", "planning_run"}:
                    continue
                try:
                    ref = await self._reference_from_block(actor, block, turn, message.created_at)
                    key = (ref.resource_type, ref.resource_id, ref.version)
                    if key not in found and await self.verify(actor, turn.id, ref):
                        found[key] = ref
                except (KeyError, ValueError, TypeError, PlanningRunDomainError):
                    continue
                if len(found) >= 8:
                    return tuple(found.values())
        return tuple(found.values())

    async def _reference_from_block(
        self,
        actor: AuthenticatedActor,
        block: dict[str, object],
        turn: AssistantTurn,
        observed: datetime,
    ) -> ContextReference:
        kind = block["kind"]
        digest = None
        if kind == "planning_draft":
            resource_type = "PLANNING_DRAFT"
            resource_id = UUID(str(block["draft_id"]))
            raw = block["draft_version"]
            if not isinstance(raw, int):
                raise ValueError("invalid draft version")
            version = raw
            draft = await self.drafts.get_snapshot(
                actor=actor, draft_id=resource_id, version=version
            )
            digest = draft.fingerprint
        elif kind == "proposal":
            resource_type = "PLANNING_PROPOSAL"
            resource_id = UUID(str(block["proposal_id"]))
            raw = block["proposal_version"]
            if not isinstance(raw, int):
                raise ValueError("invalid proposal version")
            version = raw
            _, proposal_version = await self.proposals.get_proposal_version(
                actor=actor, proposal_id=resource_id, version_number=version
            )
            digest = _proposal_digest(proposal_version)
        else:
            resource_type = "PLANNING_WORKFLOW_RUN"
            resource_id = UUID(str(block["workflow_run_id"]))
            version = (await self.runs.get_workflow_run(actor=actor, run_id=resource_id)).version
        return ContextReference(
            reference_id=uuid5(turn.id, f"{resource_type}:{resource_id}:{version}"),
            organization_id=actor.organization_id,
            resource_id=resource_id,
            resource_type=resource_type,
            version=version,
            fingerprint=digest,
            observed_at=observed,
        )


@dataclass(frozen=True, slots=True)
class AssistantAdaptivePlanning:
    actor: AuthenticatedActor
    references: PlanningReferences
    adaptive_runs: PlanningRunService
    project_context: PlanningProjectContextReader | None = None

    simulations: SimulationService | None = None

    async def explore(
        self, ref: ContextReference, request: ExplorationInput
    ) -> ExplorationResult | None:
        if self.simulations is None:
            return None
        return await self.simulations.explore(actor=self.actor, ref=ref, request=request)

    def can_simulate(self) -> bool:
        return self.simulations is not None

    async def simulate(
        self, ref: ContextReference, request: SimulationInput
    ) -> SimulationResult | None:
        if self.simulations is None:
            return None
        return await self.simulations.compare(actor=self.actor, ref=ref, request=request)

    def can_read_project_context(self) -> bool:
        return self.project_context is not None

    async def _project_binding(
        self,
        handoff: AgentHandoffV2,
        request: PlanningProjectRequest,
        related_project: UUID | None = None,
    ) -> PlanningProjectBinding | None:
        if self.project_context is None:
            return None
        return await self.project_context.bind(
            self.actor,
            request,
            references=handoff.context_references,
            related_project=related_project,
            timezone=handoff.timezone,
        )

    async def bound_goal(self, handoff: AgentHandoffV2) -> AdaptivePlanningGoal | None:
        # Exact card commands have already been handled at the Assistant job entry.
        return None

    async def explain(
        self, handoff: AgentHandoffV2, goal: AdaptivePlanningGoal
    ) -> AdaptivePlanningReceipt:
        try:
            if goal.target is None:
                raise PlanningRunNotFoundError
            resource = await self.references.read(self.actor, handoff.source_turn_ref, goal.target)
            outline: SharedPlanOutline | None = None
            prepared_review: PlanningReviewV1 | None = None
            remaining: tuple[UUID, ...] = ()
            historical = False
            if isinstance(resource, PlanningDraftSnapshot):
                draft = resource
                brief = cast(dict[str, object], draft.content.content.get("brief", {}))
                objective = cast(
                    dict[str, object],
                    draft.content.content.get("objective", brief.get("objective", {})),
                )
                title = str(objective.get("value", ""))
                if (
                    goal.assess
                    and draft.content.content.get("schema_version") == "planning-draft.v2"
                ):
                    adaptive = PlanningDraftV2.model_validate(draft.content.content)
                    outline = shareable_plan_outline(adaptive, {})
                    remaining = tuple(item.plan_item_id for item in adaptive.work_items)
                summary = (
                    f"Bản nháp v{draft.draft_version}: {title}"
                    if handoff.locale == "vi"
                    else f"Draft v{draft.draft_version}: {title}"
                )
                historical = draft.current_version != draft.draft_version
                if historical:
                    summary += (
                        " (bản lịch sử)" if handoff.locale == "vi" else " (historical version)"
                    )
                output = PlanningAgentOutput(
                    operation=goal.operation,
                    workflow_run_id=draft.workflow_run_id,
                    workflow_status="DRAFT_AVAILABLE",
                    proposal_id=None,
                    approval_id=None,
                    awaiting="NONE",
                    public_summary=summary,
                    draft_id=draft.draft_id,
                    draft_version=draft.draft_version,
                )
            elif isinstance(resource, tuple):
                proposal, version = resource
                review = version.planning_review
                summary = (
                    f"Đề xuất v{version.version_number}"
                    if handoff.locale == "vi"
                    else f"Proposal v{version.version_number}"
                )
                if review is not None:
                    if goal.assess:
                        prepared_review = review
                        outline = review.outline
                        remaining = review.remaining_item_ids
                    summary += f" · {len(review.selected_item_ids)} " + (
                        "công việc đã chọn để duyệt"
                        if handoff.locale == "vi"
                        else "tasks selected for review"
                    )
                historical = version.version_number != proposal.current_version_number
                if historical:
                    summary += (
                        " (bản lịch sử)" if handoff.locale == "vi" else " (historical version)"
                    )
                output = PlanningAgentOutput(
                    operation=goal.operation,
                    workflow_run_id=proposal.workflow_run_id,
                    workflow_status=proposal.status.value,
                    proposal_id=proposal.id,
                    approval_id=None,
                    proposal_version=version.version_number,
                    awaiting="NONE",
                    public_summary=summary,
                )
            else:
                output = PlanningAgentOutput(
                    operation=goal.operation,
                    workflow_run_id=resource.id,
                    workflow_status=resource.status.value,
                    proposal_id=None,
                    approval_id=None,
                    awaiting="NONE",
                    public_summary=resource.input_goal_text,
                )
            original_brief = None
            evidence = (goal.target,)
            project = None
            project_request = goal.project_context
            if goal.assess and outline is not None:
                with suppress(PlanningRunNotFoundError, PlanningRunForbiddenError):
                    run = await self.references.runs.get_workflow_run(
                        actor=self.actor, run_id=output.workflow_run_id
                    )
                    project = run.project_id
                    if (
                        project_request is None
                        and project is not None
                        and self.project_context is not None
                    ):
                        project_request = PlanningProjectRequest(include_team=True)
                    if run.requested_by_membership_id == self.actor.membership_id:
                        # The workflow reader redacts expired raw context.
                        original_brief = run.input_goal_text.strip() or None
                        if original_brief is not None:
                            evidence = (
                                *evidence,
                                ContextReference(
                                    reference_id=uuid5(
                                        handoff.source_turn_ref, f"planning-brief:{run.id}"
                                    ),
                                    organization_id=self.actor.organization_id,
                                    resource_type="PLANNING_WORKFLOW_RUN",
                                    resource_id=run.id,
                                    version=run.version,
                                    fingerprint=_brief_digest(run.input_goal_text),
                                    observed_at=datetime.now(UTC),
                                ),
                            )
            project_facts = None
            if project_request is not None and self.project_context is not None:
                binding = await self._project_binding(handoff, project_request, project)
                if binding is not None:
                    project_facts = await self.project_context.read(self.actor, binding)
            return AdaptivePlanningReceipt(
                output=output,
                evidence=evidence,
                assessment_outline=outline,
                assessment_brief=original_brief,
                project_facts=project_facts,
                project_context_unavailable=project_request is not None and project_facts is None,
                prepared_review=prepared_review,
                historical=historical,
                remaining_item_ids=remaining,
            )
        except (PlanningRunDomainError, ValueError) as error:
            raise AdaptivePlanningError("PLANNING_CONTEXT_UNAVAILABLE") from error

    async def _editable_target(
        self, handoff: AgentHandoffV2, goal: AdaptivePlanningGoal
    ) -> tuple[PlanningDraftSnapshot, tuple[UUID, int] | None]:
        if goal.target is None or goal.target not in handoff.context_references:
            raise PlanningRunNotFoundError
        target = await self.references.read(self.actor, handoff.source_turn_ref, goal.target)
        source = None
        if isinstance(target, tuple):
            proposal, version = target
            if proposal.current_version_number != version.version_number:
                raise ResourceVersionMismatchError(proposal.current_version_number)
            if version.planning_review is None or proposal.status.is_terminal:
                raise AdaptivePlanningError("PLANNING_EDIT_UNAVAILABLE")
            binding = version.planning_review.binding
            source = (proposal.id, version.version_number)
            target = await self.references.drafts.get_snapshot(
                actor=self.actor, draft_id=binding.draft_id, version=binding.draft_version
            )
            if (
                target.workflow_run_id != proposal.workflow_run_id
                or target.fingerprint != binding.fingerprint
            ):
                raise PlanningRunNotFoundError
        if not isinstance(target, PlanningDraftSnapshot):
            raise PlanningRunNotFoundError
        if target.draft_version != target.current_version:
            raise ResourceVersionMismatchError(target.current_version)
        if (
            not target.can_edit
            or target.content.content.get("schema_version") != "planning-draft.v2"
        ):
            raise AdaptivePlanningError("PLANNING_EDIT_UNAVAILABLE")
        return target, source

    @staticmethod
    def _draft_binding(target: PlanningDraftSnapshot) -> DraftBinding:
        return DraftBinding(
            draft_id=target.draft_id,
            draft_version=target.draft_version,
            fingerprint=target.fingerprint,
        )

    async def edit_target(
        self, handoff: AgentHandoffV2, goal: AdaptivePlanningGoal
    ) -> tuple[DraftBinding, PlanningDraftV2]:
        try:
            target, _ = await self._editable_target(handoff, goal)
            return self._draft_binding(target), PlanningDraftV2.model_validate(
                target.content.content
            )
        except ResourceVersionMismatchError as error:
            raise AdaptivePlanningError("RESOURCE_VERSION_MISMATCH") from error
        except PlanningRunDomainError as error:
            raise AdaptivePlanningError("PLANNING_CONTEXT_UNAVAILABLE") from error

    async def execute(
        self, handoff: AgentHandoffV2, goal: AdaptivePlanningGoal
    ) -> AdaptivePlanningReceipt:
        try:
            child_id = uuid5(NAMESPACE_URL, f"agent-run:{handoff.idempotency_key}")
            key = f"assistant:adaptive-goal:{child_id}"
            if goal.operation is PlanningOperation.CREATE:
                if goal.public_research is not None and goal.public_research.run_id != uuid5(
                    NAMESPACE_URL, f"agent-run:specialist-retrieve:{child_id}"
                ):
                    raise AdaptivePlanningError("PLANNING_EVIDENCE_UNAVAILABLE")
                # Web retrieval snapshots have an independent retention lifetime.
                # Only the findings bound to this Planning run may become draft context.
                if any(
                    ref.resource_type == "WEB_SOURCE_SNAPSHOT" for ref in handoff.context_references
                ):
                    raise AdaptivePlanningError("PLANNING_EVIDENCE_UNAVAILABLE")
                project = (
                    await self._project_binding(handoff, goal.project_context)
                    if goal.project_context is not None
                    else None
                )
                if goal.project_context is not None and project is None:
                    return self._project_question(handoff)
                result = await self.adaptive_runs.create_planning_run(
                    actor=self.actor,
                    message=goal.source_text,
                    locale=handoff.locale,
                    request_id=key,
                    idempotency_key=f"assistant:{handoff.source_turn_ref}:planning:create:v2",
                    public_research=goal.public_research,
                    project_context=project,
                    planning_agent_version=(
                        handoff.target_agent_version
                        if handoff.target_agent_version in ADAPTIVE_PLANNING_MANIFESTS
                        and handoff.target_agent_version != ADAPTIVE_PLANNING_AGENT_VERSION
                        else None
                    ),
                )
            elif goal.operation in {PlanningOperation.UPDATE_DRAFT, PlanningOperation.REVISE}:
                if goal.edit_scope is None:
                    raise AdaptivePlanningError("PLANNING_EDIT_SCOPE_REQUIRED")
                target, source = await self._editable_target(handoff, goal)
                binding = self._draft_binding(target)
                draft = PlanningDraftV2.model_validate(target.content.content)
                validate_chat_edit_scope(draft, binding, goal.edit_scope)
                project = None
                if goal.project_context is not None:
                    run = await self.references.runs.get_workflow_run(
                        actor=self.actor, run_id=target.workflow_run_id
                    )
                    project = await self._project_binding(
                        handoff, goal.project_context, run.project_id
                    )
                    if project is None:
                        return self._project_question(handoff)
                result = await self.adaptive_runs.post_manager_message(
                    actor=self.actor,
                    run_id=target.workflow_run_id,
                    message=goal.source_text,
                    request_id=key,
                    idempotency_key=key,
                    adaptive_edit=AdaptiveEditSelection(binding=binding, scope=goal.edit_scope),
                    source_proposal=source,
                    project_context=project,
                )
            else:
                if goal.target is None:
                    raise PlanningRunNotFoundError
                target = await self.references.read(
                    self.actor, handoff.source_turn_ref, goal.target
                )
                if isinstance(target, tuple):
                    raise PlanningRunNotFoundError
                if isinstance(target, PlanningDraftSnapshot):
                    if target.current_version != target.draft_version:
                        raise ResourceVersionMismatchError(target.current_version)
                    run = await self.references.runs.get_workflow_run(
                        actor=self.actor, run_id=target.workflow_run_id
                    )
                else:
                    run = target
                if run.status is not WorkflowRunStatus.NEEDS_INPUT:
                    return AdaptivePlanningReceipt(
                        question="Bản kế hoạch nào đang cần bạn trả lời?"
                        if handoff.locale == "vi"
                        else "Which planning run is waiting for your answer?"
                    )
                project = (
                    await self._project_binding(handoff, goal.project_context, run.project_id)
                    if goal.project_context is not None
                    else None
                )
                if goal.project_context is not None and project is None:
                    return self._project_question(handoff)
                result = await self.references.runs.post_manager_message(
                    actor=self.actor,
                    run_id=run.id,
                    message=goal.source_text,
                    request_id=key,
                    idempotency_key=key,
                    expected_workflow_version=run.version,
                    project_context=project,
                    draft_id=target.draft_id if isinstance(target, PlanningDraftSnapshot) else None,
                    expected_draft_version=target.draft_version
                    if isinstance(target, PlanningDraftSnapshot)
                    else None,
                )
            async with self.references.transactions(self.actor) as tx:
                await tx.repository.link_agent_workflow_run(
                    organization_id=self.actor.organization_id,
                    agent_run_id=child_id,
                    workflow_run_id=result.run.id,
                )
            return AdaptivePlanningReceipt(
                output=PlanningAgentOutput(
                    operation=goal.operation,
                    workflow_run_id=result.run.id,
                    workflow_status=result.run.status.value,
                    proposal_id=None,
                    approval_id=None,
                    awaiting="NONE",
                    public_summary=(
                        "Đang xử lý bản nháp kế hoạch."
                        if handoff.locale == "vi"
                        else "The planning draft is being processed."
                    ),
                )
            )
        except AdaptivePlanningError:
            raise
        except ResourceVersionMismatchError as error:
            raise AdaptivePlanningError("RESOURCE_VERSION_MISMATCH") from error
        except (PlanningRunDomainError, ValueError) as error:
            raise AdaptivePlanningError("PLANNING_CONTEXT_UNAVAILABLE") from error

    @staticmethod
    def _project_question(handoff: AgentHandoffV2) -> AdaptivePlanningReceipt:
        return AdaptivePlanningReceipt(
            question=(
                "Bạn muốn dùng dữ liệu từ dự án nào trong workspace?"
                if handoff.locale == "vi"
                else "Which existing workspace project should I use for this plan?"
            )
        )
