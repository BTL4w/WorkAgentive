"""Native model-driven Orchestrator tool loop with durable recovery and verified finals."""

import asyncio
import hashlib
import json
import logging
from collections.abc import Callable, Iterable
from contextlib import nullcontext
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from functools import partial
from typing import Protocol
from uuid import UUID, uuid4, uuid5

from work_management_ai.agents.orchestrator.contracts import (
    OrchestratorInput,
    OrchestratorStatus,
)
from work_management_ai.agents.orchestrator.evaluators.tool_loop import (
    FinalVerificationError,
    verify_final_candidate,
)
from work_management_ai.agents.orchestrator.prompts.conversation_v1 import (
    FOCUSED_PROMPT_VERSIONS,
    INVESTIGATION_VERSIONS,
    PAIR_VERSIONS,
    PROMPT_VERSION,
    REVIEW_PROMPT_VERSIONS,
    SCORE_PROMPT_VERSIONS,
    WORK_PROJECTION_VERSIONS,
    build_conversation_prompt,
    specialist_overview,
)
from work_management_ai.agents.orchestrator.retrieval_projection import project_retrieval_answer
from work_management_ai.agents.orchestrator.tool_loop_contracts import (
    MarkdownLimitError,
    ModelFinalBlock,
    ModelFinalResponse,
    ObservedArtifactState,
    OrchestratorExecutionResult,
    OrchestratorOutputV2,
    PublishedResponse,
    SuspendedWorkflow,
    validate_publication_limits,
)
from work_management_ai.agents.orchestrator.work_projection import WorkEvidenceProjection
from work_management_ai.agents.orchestrator.work_review import (
    CompletionCoverageConflict,
    ReviewEditError,
    WorkAnswerReview,
    WorkReview,
)
from work_management_ai.agents.orchestrator.workflows.tool_loop_graph import (
    ToolLoopGraph,
    ToolLoopGraphState,
)
from work_management_ai.agents.orchestrator.workload_notes import (
    assignment_notes,
    planning_notes,
    simulation_answer,
)
from work_management_ai.agents.retrieve.contracts import RetrieveOutput
from work_management_ai.model_gateway.answer_preview import (
    AnswerPreviewSink,
    answer_preview_scope,
)
from work_management_ai.model_gateway.contracts import ModelUsage
from work_management_ai.model_gateway.errors import (
    ModelContextOverflowError,
    ModelInvalidOutputError,
    ModelRateLimitError,
    ModelRequestRejectedError,
    ModelTimeoutError,
    ModelUnavailableError,
)
from work_management_ai.model_gateway.tool_contracts import (
    ModelInvalidToolCallsError,
    NativeToolGateway,
    ToolCall,
    ToolItem,
    ToolModelRequest,
    ToolModelResponse,
    ToolSchema,
    validate_response_calls,
    validate_tool_calls,
)
from work_management_ai.runtime.context_exploration import ExplorationProjector
from work_management_ai.runtime.contracts import (
    ActivityResponseBlock,
    AgentId,
    AgentRunStatus,
    ContextReference,
    DailySummaryResponseBlock,
    InteractionOutcome,
    JsonValue,
    QuestionResponseBlock,
    ResponseBlock,
    RetrievalAnswerResponseBlock,
    RiskLevel,
    SafeErrorResponseBlock,
    TextResponseBlock,
    WorkEvidenceResponseBlock,
)
from work_management_ai.runtime.delegation import (
    DelegationError,
    can_offer_specialist,
    filtered_delegate_v2_tool_schema,
)
from work_management_ai.runtime.delegation_budget import (
    DelegationPair,
    GroupBudgetPort,
    offer_pairs,
    pair_kind,
)
from work_management_ai.runtime.request_budget import (
    MeasurementUnavailable,
    RequestBudget,
    RequestCapacity,
)
from work_management_ai.runtime.run_budget import (
    BudgetedToolLoopGateway,
    BudgetError,
    BudgetReceipt,
    CandidateBudget,
    RemainingBudget,
    RunBudgetPort,
    UsageReservation,
    candidate_budget,
    current_candidate_budget,
)
from work_management_ai.runtime.session_history import (
    ContextAccessPort,
    ContextPayload,
    HistoryDiagnostics,
    HistoryLimits,
    MessagePayload,
    PriorTurn,
    RevalidatedContext,
    SessionHistory,
    ToolArgumentsPayload,
    ToolBatchPosition,
    ToolResultPayload,
    model_history_bytes,
)
from work_management_ai.runtime.session_log import (
    EventDraft,
    InvalidJournal,
    SegmentJournal,
    SessionLogPort,
    SessionRecord,
)
from work_management_ai.runtime.skill_loading import SkillLoader, SkillLoadingError
from work_management_ai.runtime.tool_catalog import PreparedToolSet, ToolCatalog, ToolCatalogError
from work_management_ai.runtime.tool_loop_contracts import (
    CompletedToolResult,
    DeferredToolResult,
    RejectedToolResult,
    RunLease,
    RunScope,
    ToolLoopCheckpoint,
    ToolLoopLimits,
    ToolOutcome,
    WaitReference,
)
from work_management_ai.runtime.tool_pipeline import (
    PendingDelegationGroup,
    ToolPipeline,
    ToolPolicyError,
)
from work_management_ai.tools.context.contracts import ContextReadObservation
from work_management_ai.tools.delegation.contracts import DelegateAgentOutputV2
from work_management_ai.workflows.planning.planning_review_signals import (
    REVIEW_SIGNAL_RESOURCE,
    ReviewSignalResult,
)

_CONTEXT_READ_TOOLS = frozenset(
    {"explore_projects@1", "read_project_context@1", "read_actor_context@1"}
)


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()


def _strip_ephemeral(value: JsonValue) -> JsonValue:
    """Strip per-call timestamps/invocation IDs so identical repeated reads hash identically."""

    if isinstance(value, dict):
        return {
            k: _strip_ephemeral(v)
            for k, v in value.items()
            if k not in {"invocation_id", "observed_at", "child_agent_run_id"}
        }
    if isinstance(value, list):
        return [_strip_ephemeral(item) for item in value]
    return value


def _verified_context_summary(
    value: OrchestratorInput, references: tuple[ContextReference, ...]
) -> dict[str, JsonValue] | None:
    """Bounded summary of already-verified active context (never dumps all Projects/profiles)."""

    ctx = value.active_context
    summary: dict[str, JsonValue] = {}
    if references:
        summary["verified_context_references"] = [
            {
                "reference_id": str(ref.reference_id),
                "resource_type": ref.resource_type,
                "resource_id": str(ref.resource_id),
                "version": ref.version,
            }
            for ref in references
        ]
    if ctx.active_planning is not None:
        summary["active_planning"] = {
            "workflow_run_id": str(ctx.active_planning.workflow_run_id),
            "workflow_status": ctx.active_planning.workflow_status,
            "draft_id": str(ctx.active_planning.draft_id)
            if ctx.active_planning.draft_id is not None
            else None,
            "draft_version": ctx.active_planning.draft_version,
            "proposal_id": str(ctx.active_planning.proposal_id)
            if ctx.active_planning.proposal_id is not None
            else None,
            "proposal_version": ctx.active_planning.proposal_version,
        }
    if ctx.active_team is not None:
        summary["active_team"] = {
            "project_id": str(ctx.active_team.project_id),
            "recommendation_id": str(ctx.active_team.recommendation_id)
            if ctx.active_team.recommendation_id is not None
            else None,
            "recommendation_version": ctx.active_team.recommendation_version,
        }
    if ctx.exact_assignment is not None:
        summary["exact_assignment"] = {
            "project_id": str(ctx.exact_assignment.project_id),
            "task_id": str(ctx.exact_assignment.task_id),
            "task_version": ctx.exact_assignment.task_version,
        }
    return summary or None


def _empty_str_list() -> list[str]:
    return []


def _empty_evidence_list() -> list[ContextReference]:
    return []


def _empty_block_list() -> list[ResponseBlock]:
    return []


# T14 handoffs took up to 15s just to open a child interval. Stop admitting
# new work before the child cutoff and leave time for final source checks.
_REQUEST_FRAMING_BYTES = 512
_HANDOFF_HEADROOM = 20.0
_SYNTHESIS_SECONDS = 35.0
_PUBLICATION_SECONDS = 5.0


@dataclass(frozen=True)
class _OverflowRetry:
    parent: UUID
    prompt_bytes: int
    history_limit: int


@dataclass
class _SegmentRun:
    value: OrchestratorInput
    scope: RunScope
    lease: RunLease
    interval_id: UUID
    checkpoint: ToolLoopCheckpoint
    journal: SegmentJournal
    investigation_deadline: float | None = None
    prior_turns: tuple[PriorTurn, ...] = ()
    admitted: PreparedToolSet | None = None
    step_items: tuple[ToolItem, ...] = ()
    request_bytes: int | None = None
    overflow_retry: _OverflowRetry | None = None
    diagnostics: HistoryDiagnostics | None = None
    step_tools: tuple[ToolSchema, ...] = ()
    first_output_error: str | None = None
    tool_repair_items: tuple[ToolItem, ...] = ()
    compacted_call_ids: tuple[str, ...] = ()
    parallel_reads: tuple[str, ...] = ()
    delegation_pairs: frozenset[DelegationPair] = frozenset()
    single_decision_repair: bool = False
    text_only_repair: bool = False
    synthesis_only: bool = False
    model_refs: list[str] = field(default_factory=_empty_str_list)
    observed_evidence: list[ContextReference] = field(default_factory=_empty_evidence_list)
    history_evidence: tuple[ContextReference, ...] = ()
    prior_evidence: tuple[ContextReference, ...] = ()
    investigation_refs: list[ContextReference] = field(default_factory=_empty_evidence_list)
    observed_call_ids: list[str] = field(default_factory=_empty_str_list)
    draft_available: bool = False
    proposal_pending: bool = False
    week_move_without_review: bool = False
    assignment_ready: bool = False
    current_workload_totals: dict[str, int] | None = None
    delegation_count: int = 0
    pending_option: int | None = None
    simulation_result: DelegateAgentOutputV2 | None = None
    workload_notes: list[str] = field(default_factory=_empty_str_list)
    team_deadline_blocked: bool = False
    applied_write: bool = False
    verified_blocks: list[ResponseBlock] = field(default_factory=_empty_block_list)
    last_progress_signature: tuple[str, str, str, str] | None = None
    last_invocation_id: UUID | None = None
    recovery_error: str | None = None
    group_pending: bool = False
    resume_wait: WaitReference | None = None
    preview: AnswerPreviewSink | None = None
    review: WorkReview | None = None
    review_repair_of: UUID | None = None
    review_edit_repair: bool = False

    def synthesis_due(self) -> bool:
        return (
            self.investigation_deadline is not None
            and asyncio.get_running_loop().time() + _HANDOFF_HEADROOM >= self.investigation_deadline
        )

    async def abort_preview(self) -> None:
        preview, self.preview = self.preview, None
        if preview is not None:
            await preview.abort()

    def close_admitted(self) -> None:
        if self.admitted is not None:
            self.admitted.close()
            self.admitted = None


class RetrievalAnswerProjection(Protocol):
    async def load_result(
        self, result: DelegateAgentOutputV2, invocation_id: UUID, /
    ) -> RetrieveOutput | None: ...

    async def prepare_for_storage(
        self, block: RetrievalAnswerResponseBlock, /
    ) -> dict[str, JsonValue]: ...


def workload_deadline_blocked(output: dict[str, JsonValue]) -> bool:
    """Team comparisons and three-method plans expose different deadline evidence."""
    view = output.get("transfer")
    return isinstance(view, dict) and (
        bool(view.get("deadline_conflict"))
        or (
            view.get("combined_plan") is True
            and view.get("blocker") == "ALL_TASKS_DUE_BEFORE_TARGET_WEEK"
        )
    )


def workload_ready(output: dict[str, JsonValue]) -> bool:
    """Only consume the validated, public projection of a completed workload read."""
    if "current_workload" in output:
        from work_management_ai.agents.assignment.reassignment import CurrentWorkload

        if set(output) != {"current_workload"}:
            return False
        try:
            CurrentWorkload.model_validate(output["current_workload"])
        except ValueError:
            return False
        return True
    if "previous_option" in output:
        return output.get("reassignment_pending") is True and output.get("applied") is False
    view = output.get("transfer")
    if not isinstance(view, dict) or output.get("applied") is not False:
        return False
    if output.get("reassignment_pending") is True:
        return True
    if view.get("combined_plan") is True:
        # All three methods are mandatory. A blocker is conclusive for this scope.
        return bool(view.get("blocker")) or (
            bool(view.get("changes")) and isinstance(view.get("split"), dict)
        )
    if view.get("decomposition") is True:
        ranked = view.get("ranked_strategies")
        return (
            isinstance(view.get("bundle"), dict)
            or isinstance(view.get("option"), dict)
            or (isinstance(ranked, list) and bool(ranked))
        )
    options = view.get("options")
    return (
        view.get("team_balance") is True
        and isinstance(options, list)
        and bool(options)
        and isinstance(options[0], dict)
        and options[0].get("overload_after") == 0
    )


def _unknown_workload_project(call: ToolCall, evidence: list[ContextReference]) -> bool:
    if call.name != "delegate_agent" or not (
        call.arguments.get("current_workload_week") is not None
        or call.arguments.get("simulation_only") is True
        or call.arguments.get("reassignment_review_requested") is True
    ):
        return False
    refs = call.arguments.get("context_ref_ids")
    if not isinstance(refs, list) or len(refs) != 1:
        return False
    projects = {str(ref.reference_id) for ref in evidence if ref.resource_type.upper() == "PROJECT"}
    return bool(projects) and isinstance(refs[0], str) and refs[0] not in projects


def _simulation_decision(run: _SegmentRun, items: tuple[ToolItem, ...]) -> dict[str, object] | None:
    """Preserve a specialist clarification or verified standalone simulation on replay too."""
    result = run.simulation_result
    if (
        result is None
        or run.delegation_count != 1
        or run.verified_blocks
        or result.requested_handoff
        or result.proposed_actions
        or (result.artifact_refs and result.artifact_refs != result.evidence)
        or run.applied_write
        or run.proposal_pending
        or run.draft_available
    ):
        return None
    calls = [item.call for item in items if item.call and item.call.name == "delegate_agent"]
    if (
        len(calls) != 1
        or calls[0].call_id not in run.observed_call_ids
        or calls[0].arguments.get("simulation_only") is not True
        or calls[0].arguments.get("agent_id") != result.agent_id
    ):
        return None

    unavailable: dict[str, object] = {
        "fallback_code": "CONTEXT_UNAVAILABLE",
        "fallback_stop_reason": "CONTEXT_UNAVAILABLE",
        "route": "fallback",
    }
    if result.interaction_outcome is InteractionOutcome.NEEDS_INPUT:
        question = result.typed_output.get("question")
        if not isinstance(question, str) or not question.strip() or len(question) > 4000:
            return unavailable
        return {
            "candidate_final": ModelFinalResponse(
                outcome="NEEDS_INPUT",
                summary=question,
                blocks=(ModelFinalBlock(kind="question", text=question),),
                artifact_state="NONE",
                stop_reason="AWAITING_INPUT",
            ),
            "route": "verify_final",
        }
    if (
        result.status is not AgentRunStatus.COMPLETED
        or result.interaction_outcome is not InteractionOutcome.RESULT_READY
    ):
        return None
    expected = (
        ("exploration", "simulation") if result.agent_id is AgentId.PLANNING else ("transfer",)
    )
    if not result.evidence or not any(
        isinstance(item, dict) and item
        for item in (result.typed_output.get(key) for key in expected)
    ):
        return unavailable
    if not (run.assignment_ready or run.week_move_without_review):
        return None
    rendered = simulation_answer(result.typed_output, run.value.locale)
    if not rendered:
        return None
    try:
        candidate = ModelFinalResponse.from_markdown(rendered)
    except MarkdownLimitError:
        return None
    return {"candidate_final": candidate, "route": "verify_final"}


async def _collect_delegation_evidence(
    run: _SegmentRun,
    result: DelegateAgentOutputV2,
    invocation_id: UUID,
    retrieval_projection: RetrievalAnswerProjection | None,
) -> None:
    run.delegation_count += 1
    if result.agent_id in (AgentId.PLANNING, AgentId.ASSIGNMENT):
        run.simulation_result = result
    run.observed_evidence.extend(ref for ref in result.evidence if ref not in run.observed_evidence)
    if result.agent_id in (AgentId.WORK_INTELLIGENCE, AgentId.RISK):
        run.investigation_refs.extend(result.evidence)
    if (
        retrieval_projection is not None
        and result.agent_id is AgentId.RETRIEVE
        and result.status is AgentRunStatus.COMPLETED
        and not any(
            isinstance(block, RetrievalAnswerResponseBlock)
            and block.context_run_id == result.child_agent_run_id
            for block in run.verified_blocks
        )
    ):
        retrieval = await retrieval_projection.load_result(result, invocation_id)
        if retrieval is not None and retrieval.question is None:
            run.verified_blocks.append(
                project_retrieval_answer(retrieval, context_run_id=result.child_agent_run_id)
            )
    if (
        result.agent_id is AgentId.PLANNING
        and result.resolved_action == "planning.explain"
        and result.status is AgentRunStatus.COMPLETED
        and ("simulation" in result.typed_output or "exploration" in result.typed_output)
    ):
        run.week_move_without_review = not result.typed_output.get("week_move_review")
        if result.evidence and result.interaction_outcome is InteractionOutcome.RESULT_READY:
            run.workload_notes.extend(planning_notes(result.typed_output, run.value.locale))
    if result.agent_id is AgentId.ASSIGNMENT and result.status is AgentRunStatus.COMPLETED:
        if (
            result.resolved_action == "assignment.analyze_workload"
            and result.interaction_outcome is InteractionOutcome.RESULT_READY
            and result.evidence
            and not result.requested_handoff
            and workload_ready(result.typed_output)
        ):
            run.assignment_ready = True
            if "current_workload" in result.typed_output:
                from work_management_ai.agents.assignment.reassignment import CurrentWorkload

                snapshot = CurrentWorkload.model_validate(result.typed_output["current_workload"])
                run.current_workload_totals = snapshot.capacity_totals()
            number = result.typed_output.get("previous_option")
            if type(number) is int and 1 <= number <= 10:
                run.pending_option = number
            run.workload_notes.extend(assignment_notes(result.typed_output, run.value.locale))
        run.team_deadline_blocked = workload_deadline_blocked(result.typed_output)
    review = result.typed_output.get("planning_review")
    if result.agent_id is AgentId.RISK and result.resolved_action == "risk.explain" and review:
        suggestion = ReviewSignalResult.model_validate(review).suggestion
        if suggestion is not None and suggestion.reference() in result.evidence:
            block = WorkEvidenceResponseBlock(
                summary=(
                    "Nên rà soát kế hoạch đã duyệt vì công việc có rủi ro cao "
                    "và còn blocker nghiêm trọng."
                    if run.value.locale == "vi"
                    else "Review the approved plan. A high-risk Task has a serious open blocker."
                ),
                evidence=(suggestion.public_reference(),),
            )
            if block not in run.verified_blocks:
                run.verified_blocks.append(block)
    if result.interaction_outcome is InteractionOutcome.DRAFT_READY or (
        result.draft_id is not None and result.draft_version is not None
    ):
        run.draft_available = True
    if result.proposal_id is not None and result.proposal_version is not None:
        run.proposal_pending = True


def _collect_context_evidence(run: _SegmentRun, obs: ContextReadObservation) -> None:
    for ref in obs.context_refs:
        run.observed_evidence.append(
            ContextReference(
                reference_id=ref.ref_id,
                organization_id=ref.scope.organization_id,
                resource_type=ref.resource_type,
                resource_id=ref.resource_id,
                version=ref.version,
                fingerprint=ref.fingerprint,
                observed_at=ref.observed_at,
            )
        )


def _fallback_response(
    *,
    code: str,
    stop_reason: str,
    model_refs: tuple[str, ...],
    call_ids: tuple[str, ...],
) -> PublishedResponse:
    return PublishedResponse(
        output=OrchestratorOutputV2(
            status=OrchestratorStatus.FAILED,
            blocks=(
                SafeErrorResponseBlock(
                    code=code,
                    message_key=f"assistant.errors.{code.lower()}",
                    manual_fallback="WORK_VIEW",
                ),
            ),
            stop_reason=stop_reason,
            model_refs=model_refs,
            evidence_call_ids=call_ids,
        )
    )


def _wait_result(
    *,
    wait_ref: WaitReference,
    log_cursor: int,
    model_refs: tuple[str, ...],
    call_ids: tuple[str, ...],
    locale: str,
    progress_note: TextResponseBlock | None = None,
) -> OrchestratorExecutionResult:
    if wait_ref.kind == "WORKFLOW_RESULT":
        return SuspendedWorkflow(
            wait_ref=wait_ref,
            public_activity=(
                ActivityResponseBlock(
                    label_key="assistant.activity.workflowRunning",
                    status="RUNNING",
                ),
            ),
            log_cursor=log_cursor,
            progress_note=progress_note,
        )
    if wait_ref.kind == "HUMAN_DECISION":
        text = (
            "Đề xuất đã sẵn sàng và đang chờ phê duyệt của Manager."
            if locale == "vi"
            else "A proposal is ready and awaiting Manager approval."
        )
        return PublishedResponse(
            output=OrchestratorOutputV2(
                status=OrchestratorStatus.AWAITING_HUMAN,
                blocks=(TextResponseBlock(text=text),),
                stop_reason="AWAITING_HUMAN_DECISION",
                model_refs=model_refs,
                evidence_call_ids=call_ids,
            ),
            wait_ref=wait_ref,
        )
    question = (
        "Cần thêm thông tin từ bạn để tiếp tục."
        if locale == "vi"
        else "More information is needed from you to continue."
    )
    return PublishedResponse(
        output=OrchestratorOutputV2(
            status=OrchestratorStatus.AWAITING_INPUT,
            blocks=(QuestionResponseBlock(question=question, response_context={}),),
            stop_reason="AWAITING_USER_INPUT",
            model_refs=model_refs,
            evidence_call_ids=call_ids,
        ),
        wait_ref=wait_ref,
    )


class OrchestratorRunner:
    """Observation-driven native tool loop bound by registry, pipeline, history and budget."""

    def __init__(
        self,
        *,
        gateway: NativeToolGateway,
        request_budget: RequestBudget[ModelFinalResponse] | None = None,
        overflow_prompt_size: Callable[[ToolModelRequest[ModelFinalResponse]], int] | None = None,
        catalog: ToolCatalog,
        pipeline: ToolPipeline,
        store: SessionLogPort,
        history: SessionHistory,
        access: ContextAccessPort,
        budget: RunBudgetPort,
        model_ref: str,
        skill_loader: SkillLoader | None = None,
        projector: ExplorationProjector | None = None,
        observation_sink: dict[UUID, ContextReadObservation] | None = None,
        driver_version: str = "tool_loop.v2",
        prompt_version: str = PROMPT_VERSION,
        history_limits: HistoryLimits | None = None,
        history_sink: Callable[[RunScope, HistoryDiagnostics], None] | None = None,
        clock: Callable[[], datetime] | None = None,
        delegate_specialists: Callable[[RunScope], Iterable[tuple[AgentId, str]]] | None = None,
        evidence_sink: Callable[[tuple[ContextReference, ...]], None] | None = None,
        allow_task_layout: bool = False,
        allow_evidence_sets: bool = False,
        prior_read_sink: Callable[[RunScope, tuple[ContextReference, ...]], None] | None = None,
        preview_factory: Callable[[], AnswerPreviewSink] | None = None,
        retrieval_projection: RetrievalAnswerProjection | None = None,
    ) -> None:
        self.gateway = gateway
        self.request_budget = request_budget
        self.overflow_prompt_size = overflow_prompt_size
        self.catalog = catalog
        self.pipeline = pipeline
        self.store = store
        self.history = history
        self.access = access
        self.budget = budget
        self.model_ref = model_ref
        self.skill_loader = skill_loader
        self.projector = projector
        self.observation_sink = observation_sink
        self.driver_version = driver_version
        self.prompt_version = prompt_version
        self.history_sink = history_sink
        self.history_limits = history_limits or HistoryLimits()
        self.clock = clock or (lambda: datetime.now(UTC))
        self.delegate_specialists = delegate_specialists
        self.evidence_sink = evidence_sink
        # Structured task replies cannot replace a mandatory Markdown review or use
        # a budget profile that only counts plain-text replies.
        self.allow_task_layout = (
            allow_task_layout
            and prompt_version in WORK_PROJECTION_VERSIONS
            and prompt_version not in REVIEW_PROMPT_VERSIONS
            and not (request_budget and request_budget.enabled_for(model_ref))
        )
        self.allow_evidence_sets = (
            allow_evidence_sets and prompt_version in WORK_PROJECTION_VERSIONS
        )
        self.prior_read_sink = prior_read_sink
        self.preview_factory = preview_factory
        self.retrieval_projection = retrieval_projection
        self.limits: ToolLoopLimits = catalog.agent.manifest.runtime.limits

    async def run_segment(
        self,
        value: OrchestratorInput,
        *,
        scope: RunScope,
        checkpoint: ToolLoopCheckpoint | None,
        lease: RunLease,
        verified_context_refs: tuple[ContextReference, ...] = (),
        prior_turns: tuple[PriorTurn, ...] = (),
        resume_wait: WaitReference | None = None,
        interval_id: UUID | None = None,
        settle_failure_on_publication: Callable[[BudgetReceipt], None] | None = None,
    ) -> OrchestratorExecutionResult:
        """Execute a segment with optional turn-scoped references bound by the caller."""

        if (
            lease.scope != scope
            or value.conversation_id != scope.conversation_id
            or value.turn_id != scope.turn_id
            or value.actor.organization_id != scope.organization_id
            or value.actor.membership_id != scope.membership_id
            or (
                value.orchestration_run_id is not None
                and value.orchestration_run_id != scope.orchestration_run_id
            )
        ):
            raise ValueError("ORCHESTRATOR_SCOPE_MISMATCH")

        if (
            len(verified_context_refs) > 16
            or len({ref.reference_id for ref in verified_context_refs})
            != len(verified_context_refs)
            or any(ref.organization_id != scope.organization_id for ref in verified_context_refs)
        ):
            return _fallback_response(
                code="CONTEXT_DENIED", stop_reason="CONTEXT_DENIED", model_refs=(), call_ids=()
            )

        if resume_wait is not None and resume_wait.scope != scope:
            raise ValueError("ORCHESTRATOR_SCOPE_MISMATCH")

        interval_id = interval_id or uuid4()
        started = asyncio.get_running_loop().time()
        try:
            interval_receipt = await self.budget.reserve(
                scope,
                UsageReservation(operation_id=interval_id, kind="INTERVAL"),
                lease=lease,
            )
        except BudgetError:
            return _fallback_response(
                code="BUDGET_EXHAUSTED",
                stop_reason="BUDGET_EXHAUSTED",
                model_refs=(),
                call_ids=(),
            )

        deadline = None
        if self.prompt_version in WORK_PROJECTION_VERSIONS:
            deadline = started + interval_receipt.seconds_remaining - _SYNTHESIS_SECONDS
        binding = CandidateBudget(
            investigation_deadline=deadline,
            resumed_interval=interval_receipt.replayed,
            scope=scope,
            lease=lease,
            store=self.budget,
            interval_id=interval_id,
            reserve_final_request=self.prompt_version in WORK_PROJECTION_VERSIONS,
        )
        settle_here = True
        try:
            with candidate_budget(binding):
                run = await self._initialize_or_recover(
                    value=value,
                    scope=scope,
                    checkpoint=checkpoint,
                    lease=lease,
                    interval_id=interval_id,
                    verified_context_refs=verified_context_refs,
                )
                run.investigation_deadline = deadline
                run.prior_turns = prior_turns
                run.resume_wait = resume_wait
                try:
                    graph = ToolLoopGraph(_GraphHandlers(self, run))
                    result = await graph.run(
                        ToolLoopGraphState(
                            step=0,
                            repair_attempts=0,
                            transient_retries=0,
                            repair_hint=None,
                            pending_calls=(),
                            recovered_batch=None,
                            last_outcomes=(),
                            candidate_final=None,
                            fallback_code=None,
                            fallback_stop_reason=None,
                            result=None,
                            route="prepare",
                        ),
                        recursion_limit=max(32, self.limits.root_model_requests * 6 + 16),
                    )
                    if run.group_pending:
                        # Revalidation or projection blocked a recovered pair before dispatch.
                        settle_here = False
                        return result
                    if self.history_sink is not None and run.diagnostics is not None:
                        self.history_sink(scope, run.diagnostics)
                    # A fallback has no turn.completed journal receipt. Closing its interval
                    # before publication would make a reclaimed job fail budget admission.
                    if (
                        settle_failure_on_publication is not None
                        and isinstance(result, PublishedResponse)
                        and result.output.status == OrchestratorStatus.FAILED
                        and run.diagnostics is not None
                        and (
                            run.diagnostics.status not in ("READY", "WAITING", "RECONCILE")
                            or run.diagnostics.stage == "dispatch"
                        )
                    ):
                        settle_failure_on_publication(interval_receipt)
                        settle_here = False
                    return result
                finally:
                    run.close_admitted()
                    await run.abort_preview()
        except PendingDelegationGroup as exc:
            settle_here = False
            return _fallback_response(
                code=exc.code, stop_reason=exc.code, model_refs=(), call_ids=()
            )
        except InvalidJournal:
            return _fallback_response(
                code="HISTORY_INVALID", stop_reason="HISTORY_INVALID", model_refs=(), call_ids=()
            )
        except asyncio.CancelledError:
            # The next job claim recovers the original interval and any started handoff.
            settle_here = False
            raise
        finally:
            if settle_here:
                await self.budget.settle(scope, interval_receipt, None)

    async def _recovery_records(
        self, run: _SegmentRun, records: tuple[SessionRecord, ...]
    ) -> list[SessionRecord]:
        """Replay complete pairs in request order. Dispatch reconciles incomplete pairs."""
        groups: dict[UUID, dict[UUID, int]] = {}
        terminal: set[UUID] = set()
        for row in records:
            desc = row.invocation
            if desc is None or desc.tool_reference != "delegate_agent@2":
                continue
            if row.kind == "tool.requested" and row.correlation_id:
                groups.setdefault(row.correlation_id, {})[desc.invocation_id] = row.sequence
            if row.settlement and row.settlement.wait_ref is None:
                terminal.add(desc.invocation_id)

        order: dict[UUID, int] = {}
        deferred: set[UUID] = set()
        for group_id, members in groups.items():
            if len(members) != 2 or not isinstance(self.budget, GroupBudgetPort):
                raise InvalidJournal("HISTORY_INVALID")
            pending = await self.budget.reconcile_group(run.scope, group_id, lease=run.lease)
            if set(pending) != members.keys() - terminal:
                # A result alone cannot settle an uncertain usage operation.
                raise PendingDelegationGroup("TOOL_RECONCILIATION_REQUIRED", stop_segment=True)
            if pending:
                deferred.update(members)
            else:
                order.update(members)
        run.group_pending = bool(deferred)
        return sorted(
            (
                row
                for row in records
                if row.invocation and row.invocation.invocation_id not in deferred
            ),
            key=lambda row: (
                order.get(row.invocation.invocation_id, row.sequence)
                if row.invocation
                else row.sequence
            ),
        )

    async def _initialize_or_recover(
        self,
        *,
        value: OrchestratorInput,
        scope: RunScope,
        checkpoint: ToolLoopCheckpoint | None,
        lease: RunLease,
        interval_id: UUID,
        verified_context_refs: tuple[ContextReference, ...],
    ) -> _SegmentRun:
        existing = checkpoint or await self.store.load_checkpoint(scope)
        if existing is None:
            admitted = self.catalog.prepare(scope, model_ref=self.model_ref)
            try:
                catalog_fp = admitted.fingerprint
            finally:
                admitted.close()
            objective_ref = await self.store.put_payload(
                scope,
                MessagePayload(role="user", text=value.message).model_dump(mode="json"),
                classification="RAW_CONTEXT",
                kind="OBJECTIVE",
                lease=lease,
            )
            initial_state = ToolLoopCheckpoint(
                scope=scope,
                driver_version=self.driver_version,
                prompt_version=self.prompt_version,
                catalog_fingerprint=catalog_fp,
                agent_version=self.catalog.agent.manifest.agent.version,
                manifest_fingerprint=self.catalog.agent.fingerprint,
                model_ref=self.model_ref,
                tool_versions=self.catalog.agent.tool_pins,
                skill_versions=(),
                sequence=0,
                segment_id=interval_id,
                objective_ref=objective_ref,
                payload_refs=(objective_ref,),
                limits=self.limits,
            )
            await self.store.initialize(scope, initial_state)
            rec = await self.store.append(
                scope,
                EventDraft(
                    event_id=uuid5(scope.orchestration_run_id, f"turn.started:{scope.turn_id}"),
                    kind="turn.started",
                    payload_ref=objective_ref,
                ),
                expected_sequence=0,
                lease=lease,
            )
            seq = rec.sequence
            verified_ctx = _verified_context_summary(value, verified_context_refs)
            if verified_ctx is not None:
                ctx_ref = await self.store.put_payload(
                    scope,
                    ContextPayload(
                        category="CONTEXT", content=verified_ctx, references=verified_context_refs
                    ).model_dump(mode="json"),
                    classification="RAW_CONTEXT",
                    kind="CONTEXT",
                    lease=lease,
                )
                ctx_rec = await self.store.append(
                    scope,
                    EventDraft(
                        event_id=uuid5(scope.orchestration_run_id, f"context.selected:{seq}"),
                        kind="context.selected",
                        payload_ref=ctx_ref,
                    ),
                    expected_sequence=seq,
                    lease=lease,
                )
                seq = ctx_rec.sequence
                initial_state = initial_state.model_copy(
                    update={"sequence": seq, "payload_refs": (*initial_state.payload_refs, ctx_ref)}
                )
            else:
                initial_state = initial_state.model_copy(update={"sequence": seq})
            await self.store.checkpoint(scope, initial_state, lease=lease)
            return _SegmentRun(
                value=value,
                scope=scope,
                lease=lease,
                interval_id=interval_id,
                checkpoint=initial_state,
                journal=SegmentJournal(self.store, scope),
            )

        # Recover existing run: replay canonical completed observations (including overflow reads).
        state = existing.model_copy(update={"segment_id": interval_id})
        run = _SegmentRun(
            value=value,
            scope=scope,
            lease=lease,
            interval_id=interval_id,
            checkpoint=state,
            journal=SegmentJournal(self.store, scope),
        )
        if (
            existing.scope != scope
            or existing.driver_version != self.driver_version
            or existing.prompt_version != self.prompt_version
            or existing.model_ref != self.model_ref
            or existing.agent_version != self.catalog.agent.manifest.agent.version
            or existing.manifest_fingerprint != self.catalog.agent.fingerprint
            or existing.tool_versions != self.catalog.agent.tool_pins
        ):
            run.recovery_error = "CHECKPOINT_VERSION_MISMATCH"
            return run

        records = await run.journal.refresh()
        if len(records) < existing.sequence:
            run.recovery_error = "HISTORY_INVALID"
            return run
        replay = await self._recovery_records(run, records)
        # Revalidate and check expiry BEFORE reading any historical payload during recovery.
        completed_refs = tuple(
            record.settlement.payload_ref
            for record in records
            if record.kind == "tool.completed"
            and record.settlement is not None
            and record.settlement.payload_ref is not None
        )
        if completed_refs:
            try:
                verdict = await self.access.revalidate(scope, completed_refs)
            except Exception:
                run.recovery_error = "CONTEXT_UNAVAILABLE"
                return run
            if not verdict.allowed:
                run.recovery_error = "CONTEXT_REVOKED"
                return run
            if not verdict.fresh:
                run.recovery_error = "CONTEXT_STALE"
                return run
            now = self.clock()
            if any(ref.expires_at <= now for ref in completed_refs):
                run.recovery_error = "CONTEXT_EXPIRED"
                return run

        report = self.projector.empty() if self.projector is not None else None
        for record in replay:
            if (
                record.kind == "tool.completed"
                and record.invocation is not None
                and record.settlement is not None
                and record.settlement.status == "COMPLETED"
            ):
                if record.invocation.call_id not in run.observed_call_ids:
                    run.observed_call_ids.append(record.invocation.call_id)
                if record.settlement.payload_ref is not None:
                    try:
                        raw = await self.store.get_payload(scope, record.settlement.payload_ref)
                    except ValueError as exc:
                        run.recovery_error = (
                            "CONTEXT_EXPIRED"
                            if str(exc) == "CONTEXT_EXPIRED"
                            else "HISTORY_INVALID"
                        )
                        return run
                    except Exception:
                        run.recovery_error = "CONTEXT_UNAVAILABLE"
                        return run
                    payload = ToolResultPayload.model_validate(raw)
                    run.observed_evidence.extend(payload.references)
                    if record.invocation.tool_reference in _CONTEXT_READ_TOOLS:
                        obs = ContextReadObservation.model_validate(payload.output)
                        if self.observation_sink is not None:
                            self.observation_sink[obs.invocation_id] = obs
                        if self.projector is not None and report is not None:
                            report = self.projector.apply(report, obs)
                        _collect_context_evidence(run, obs)
                    elif record.invocation.tool_reference == "delegate_agent@2":
                        delegation = DelegateAgentOutputV2.model_validate(payload.output)
                        await _collect_delegation_evidence(
                            run,
                            delegation,
                            record.invocation.invocation_id,
                            self.retrieval_projection,
                        )
                        if self.evidence_sink is not None:
                            self.evidence_sink((*delegation.evidence, *delegation.artifact_refs))
                    elif record.invocation.tool_reference == "automation.preview@1":
                        run.verified_blocks.append(
                            DailySummaryResponseBlock.model_validate(payload.output)
                        )
                        run.proposal_pending = True
        return run


def _repeated_delegation_overflow(records: tuple[SessionRecord, ...]) -> bool:
    """Compare the two latest distinct settlements, ignoring diagnostics and replay."""
    latest = None
    for record in reversed(records):
        settlement = record.settlement
        if settlement is None:
            continue
        call = record.invocation
        if (
            call is None
            or call.tool_reference != "delegate_agent@2"
            or settlement.status != "FAILED"
            or settlement.safe_code != "TOOL_OUTPUT_LIMIT"
        ):
            return False
        if latest is None:
            latest = call
        elif call.invocation_id != latest.invocation_id:
            return (
                call.tool_version == latest.tool_version
                and call.arguments_fingerprint == latest.arguments_fingerprint
            )
    return False


class _RejectedReviewEdit(ModelInvalidOutputError):
    """Only application-validated span errors can request an edit repair."""

    def __init__(self, error: ReviewEditError, usage: ModelUsage | None) -> None:
        super().__init__("WORK_REVIEW_INVALID_EDIT", usage=usage)
        self.edit_reason = error.reason
        self.hint = error.repair_hint


class _GraphHandlers:
    def __init__(self, orchestrator: OrchestratorRunner, run: _SegmentRun) -> None:
        self._orch = orchestrator
        self._run = run

    def _task_citations(self, items: tuple[ToolItem, ...]) -> bool:
        """Keep native Markdown for ordinary replies, repair and Markdown-only counters."""
        run = self._run
        if (
            not self._orch.allow_task_layout
            or run.delegation_count not in (1, 2)
            or run.first_output_error
            or run.tool_repair_items
            or not any(ref.resource_type == "TASK" for ref in run.investigation_refs)
        ):
            return False
        calls = [item.call for item in items if item.call and item.call.name == "delegate_agent"]
        if len(calls) != run.delegation_count or any(
            call.call_id not in run.observed_call_ids for call in calls
        ):
            return False
        if len(calls) == 2:
            # A separate completed weekly read supplies its own panel and never task rows.
            if not (
                run.assignment_ready
                and run.current_workload_totals is not None
                and calls[1].arguments.get("agent_id") == AgentId.ASSIGNMENT
                and calls[1].arguments.get("current_workload_week") is not None
            ):
                return False
        return (
            calls[0].arguments.get("agent_id") == AgentId.WORK_INTELLIGENCE
            and calls[0].arguments.get("task_layout") is not None
        )

    def _model_request(
        self, items: tuple[ToolItem, ...], rem: RemainingBudget
    ) -> ToolModelRequest[ModelFinalResponse]:
        structured = self._task_citations(items)
        if structured:
            items = (
                *items,
                ToolItem(
                    kind="message",
                    role="system",
                    content=(
                        "Use a structured final for this list. Give one work_evidence block with a "
                        "concise summary and source limitations. Cite only requested TASK rows in "
                        "order (max 16). Copy reference_id as evidence_id, resource_id and "
                        "resource_version as version. Never invent IDs. If unavailable or "
                        "insufficient, use a text block. Do not repeat a table."
                    ),
                ),
            )
        return ToolModelRequest[ModelFinalResponse](
            invocation_key=f"orchestrator.tool_loop:{self._run.scope.orchestration_run_id}",
            items=items,
            tools=self._run.step_tools,
            single_decision_repair=self._run.single_decision_repair and bool(self._run.step_tools),
            parallel_tool_calls=not self._run.single_decision_repair
            and bool(self._run.parallel_reads or self._run.delegation_pairs)
            and rem.available.total_tool_calls > 1,
            response_schema=ModelFinalResponse,
            text_to_final=None if structured else ModelFinalResponse.from_markdown,
            timeout_seconds=min(60.0, float(self._orch.limits.segment_seconds)),
            max_output_tokens=None,
            model_policy=self._orch.catalog.agent.manifest.runtime.model_policy
            if self._run.step_tools
            or (self._run.observed_call_ids and not self._run.text_only_repair)
            else None,
        )

    async def prepare_step(self, state: ToolLoopGraphState) -> dict[str, object]:
        self._run.close_admitted()
        if self._run.recovery_error is not None:
            return {
                "fallback_code": self._run.recovery_error,
                "fallback_stop_reason": self._run.recovery_error,
                "route": "fallback",
            }
        try:
            admitted = self._orch.catalog.prepare(self._run.scope, model_ref=self._orch.model_ref)
        except ToolCatalogError as exc:
            return {
                "fallback_code": exc.code,
                "fallback_stop_reason": exc.code,
                "route": "fallback",
            }
        self._run.admitted = admitted

        selector = self._orch.delegate_specialists
        try:
            specialists = specialist_overview(
                tuple(selector(self._run.scope)) if selector is not None else (),
                self._orch.prompt_version,
            )
        except DelegationError as exc:
            return {
                "fallback_code": exc.code,
                "fallback_stop_reason": exc.code,
                "route": "fallback",
            }

        remaining = await self._orch.budget.remaining(self._run.scope)
        available = remaining.available
        adaptive = self._orch.prompt_version in WORK_PROJECTION_VERSIONS
        all_specialists = specialists
        if adaptive:
            specialists = tuple(
                entry
                for entry in all_specialists
                if can_offer_specialist(
                    entry[0],
                    available,
                    self._orch.limits.segment_seconds,
                    self._run.observed_evidence,
                )
            )

        # Keep the authorized schema for reconciliation even if a pending
        # operation already spent the last slot. Only narrow new decisions.
        admitted_schemas: list[ToolSchema] = []
        schemas: list[ToolSchema] = []
        for schema in admitted.schemas:
            if schema.reference == "delegate_agent@1":
                continue
            if schema.reference == "explore_projects@1" and not any(
                pin.reference == schema.reference and pin.version == "1.0.3"
                for pin in self._orch.catalog.agent.tool_pins
            ):
                continue
            if schema.reference == "delegate_agent@2":
                if not all_specialists:
                    continue
                allow_request = self._orch.prompt_version in SCORE_PROMPT_VERSIONS
                try:
                    full = filtered_delegate_v2_tool_schema(
                        schema,
                        allowed_specialists=all_specialists,
                        allow_evidence_sets=self._orch.allow_evidence_sets,
                        allow_work_request=allow_request,
                        allow_simulation=adaptive,
                        allow_task_layout=self._orch.allow_task_layout,
                    )
                    admitted_schemas.append(full)
                    if not specialists:
                        continue
                    schema = (
                        full
                        if specialists == all_specialists
                        else filtered_delegate_v2_tool_schema(
                            schema,
                            allowed_specialists=specialists,
                            allow_evidence_sets=self._orch.allow_evidence_sets,
                            allow_work_request=allow_request,
                            allow_simulation=adaptive,
                            allow_task_layout=self._orch.allow_task_layout,
                        )
                    )
                except DelegationError as exc:
                    return {
                        "fallback_code": exc.code,
                        "fallback_stop_reason": exc.code,
                        "route": "fallback",
                    }
            else:
                admitted_schemas.append(schema)
            schemas.append(schema)
        if adaptive or (
            self._orch.prompt_version in INVESTIGATION_VERSIONS and self._run.investigation_refs
        ):
            # With Work/Risk evidence, leave room to repair a rejected synthesis.
            # Keep the first read available on small budgets without evidence.
            final_requests = 1
            if adaptive and self._run.investigation_refs:
                final_requests += self._orch.limits.repair_per_response
            if (
                min(available.root_model_requests, available.total_model_requests) <= final_requests
                or not available.total_tool_calls
                or self._run.synthesis_due()
                or self._run.synthesis_only
            ):
                schemas.clear()
                if adaptive:
                    specialists = ()
            elif not available.handoffs:
                schemas = [schema for schema in schemas if schema.reference != "delegate_agent@2"]
        if self._run.assignment_ready:
            schemas.clear()
            specialists = ()
        self._run.step_tools = tuple(schemas)
        admitted_tools = [admitted.resolve(schema.wire_name) for schema in schemas]
        # v16 requests one tool at a time. Some transports omit the parallel
        # hint, so use the same set for instructions and response validation.
        self._run.parallel_reads = tuple(
            tool.schema.wire_name
            for tool in admitted_tools
            if not adaptive and self._orch.pipeline.permits_parallel(tool)
        )

        # Canonical Skill metadata comes strictly from pinned descriptors (0 body reads).
        skill_catalog = ()
        if self._orch.skill_loader is not None:
            try:
                skill_catalog = self._orch.skill_loader.catalog(self._run.scope)
            except SkillLoadingError as exc:
                return {
                    "fallback_code": exc.code,
                    "fallback_stop_reason": exc.code,
                    "route": "fallback",
                }

        records = await self._run.journal.refresh()
        seq = records[-1].sequence if records else 0
        self._run.checkpoint = self._run.checkpoint.model_copy(
            update={"sequence": seq, "catalog_fingerprint": admitted.fingerprint}
        )
        self._run.delegation_pairs = frozenset()
        if (
            not state["repair_hint"]
            and any(t.reference == "delegate_agent@2" for t in schemas)
            and not any(
                row.kind == "tool.requested"
                and row.correlation_id
                and row.invocation
                and row.invocation.tool_reference == "delegate_agent@2"
                for row in records
            )
        ):
            self._run.delegation_pairs = offer_pairs(
                self._orch.pipeline.parallel_pairs.intersection(
                    PAIR_VERSIONS.get(self._orch.prompt_version, frozenset())
                ),
                {agent for agent, _ in specialists},
                self._run.observed_evidence,
                available,
                self._orch.limits.segment_seconds,
            )
        repair_hint = state["repair_hint"]
        if (
            not schemas
            and self._run.tool_repair_items
            and self._run.investigation_refs
            and self._orch.prompt_version in SCORE_PROMPT_VERSIONS
        ):
            # A rejected call can consume the last investigation slot. The next
            # request has no tools, so retrying its arguments is no longer possible.
            self._run.tool_repair_items = ()
            self._run.text_only_repair = self._orch.request_budget is None
            repair_hint = (
                "The rejected calls did not run. Answer in Markdown using only verified "
                "observations. Identify any gaps. Do not request another tool."
            )
        prompt = partial(
            build_conversation_prompt,
            allow_task_layout=self._orch.allow_task_layout,
            delegation_pairs=self._run.delegation_pairs,
            week_move_without_review=self._run.week_move_without_review,
            assignment_ready=self._run.assignment_ready,
            investigating_work=bool(self._run.investigation_refs)
            and self._run.simulation_result is None,
            routing_only=adaptive
            and any(agent is AgentId.ASSIGNMENT for agent, _ in specialists)
            and bool(schemas)
            and not self._run.delegation_count
            and all(ref.resource_type.upper() == "PROJECT" for ref in self._run.observed_evidence),
            current_workload_totals=self._run.current_workload_totals,
            workload_only=self._run.assignment_ready and self._run.delegation_count == 1,
            team_deadline_blocked=self._run.team_deadline_blocked,
            has_workload=any(
                ref.resource_type == "WORKLOAD" for ref in self._run.observed_evidence
            ),
            has_dependencies=any(
                ref.resource_type == "DEPENDENCY" for ref in self._run.investigation_refs
            ),
            skills=skill_catalog,
            specialist_agents=specialists,
            tools_available=bool(schemas),
            parallel_read_tools=self._run.parallel_reads,
            repair_hint=repair_hint,
            prompt_version=self._orch.prompt_version,
            remaining=available,
        )
        limits = self._orch.history_limits
        if retry := self._run.overflow_retry:
            limits = limits.model_copy(
                update={"max_bytes": min(limits.max_bytes, retry.history_limit)}
            )
        project = partial(
            self._orch.history.project,
            self._run.scope,
            records,
            access=self._orch.access,
            limits=limits,
            checkpoint=self._run.checkpoint,
            prior_turns=self._run.prior_turns,
            offer_prior_reads=adaptive and self._orch.prior_read_sink is not None,
            skill_access=self._orch.skill_loader,
            compactable_tools=frozenset(
                tool.reference
                for tool in admitted_tools
                if tool.risk is RiskLevel.READ_ONLY
                and tool.output_contract is ContextReadObservation
            ),
        )
        policy = self._orch.request_budget
        use_counter = policy is not None and policy.enabled_for(self._orch.model_ref)
        schema_bytes = sum(
            len(schema.model_dump_json(exclude_none=True).encode()) for schema in schemas
        )
        repair_bytes = model_history_bytes(self._run.tool_repair_items)
        prompt_bytes = None
        input_limit = None

        def fits(items: tuple[ToolItem, ...], compacted: bool, omitted: bool) -> RequestCapacity:
            nonlocal prompt_bytes
            assert policy is not None
            system = prompt(has_compacted_observations=compacted, has_omitted_prior_turns=omitted)
            request = self._model_request((system, *items, *self._run.tool_repair_items), remaining)
            count = policy.measure(request)
            prompt_bytes = model_history_bytes((system,))
            return policy.capacity(count, remaining, self._orch.limits.input_tokens)

        def work_view() -> WorkEvidenceProjection | None:
            return (
                WorkEvidenceProjection.for_prompt(self._orch.prompt_version)
                if self._orch.prompt_version in WORK_PROJECTION_VERSIONS
                else None
            )

        projected = None
        view = None
        if use_counter:
            try:
                view = work_view()
                projected = await project(
                    request_fits=fits,
                    delegation_view=view.project if view else None,
                    reduce_delegations=view.reduce if view else None,
                )
            except MeasurementUnavailable:
                use_counter = False
        if projected is None:
            # A UTF-8 byte bound keeps this provider-independent. Reserve the tool
            # schemas, system prompt, repair items, and native request framing.
            prompt_bytes = model_history_bytes(
                (prompt(has_compacted_observations=True, has_omitted_prior_turns=True),)
            )
            input_overhead = prompt_bytes + repair_bytes + schema_bytes + _REQUEST_FRAMING_BYTES
            input_limit = (
                min(remaining.available.input_tokens, self._orch.limits.input_tokens)
                if remaining.input_tokens_limited
                else self._orch.limits.input_tokens
            )
            view = work_view()
            projected = await project(
                available_input_bytes=input_limit - input_overhead,
                delegation_view=view.project if view else None,
                reduce_delegations=view.reduce if view else None,
            )
        report = projected.diagnostics
        if (
            projected.status == "HISTORY_LIMIT"
            and schemas
            and self._orch.prompt_version in SCORE_PROMPT_VERSIONS
            and view is not None
            and view.has_work_and_risk
            and report.current is not None
            and report.current.reasons in (("input_bytes",), ("request_tokens",))
            and retry is None
            and not state["repair_hint"]
        ):
            # Both specialists returned evidence. Rebuild once without tool schemas
            # before giving up. Keep the same history, access and dispatch limits.
            self._run.synthesis_only = True
            return {"route": "prepare"}
        self._run.diagnostics = report
        report.overflow_prompt_bytes = retry.prompt_bytes if retry else None
        if policy is not None:
            report.counter_disabled = policy.disabled_reason
            report.counter_profile = policy.profile.version if policy.profile else None
        report.schema_bytes = schema_bytes
        report.repair_bytes = repair_bytes
        report.prompt_bytes = prompt_bytes
        if use_counter:
            assert policy is not None
            report.method = "token_counter"
            report.reserved_output_tokens = policy.reserved_output
            report.margin_tokens = policy.margin
        else:
            report.framing_bytes = _REQUEST_FRAMING_BYTES
            report.budget_bytes = input_limit
        if self._orch.prior_read_sink is not None:
            self._orch.prior_read_sink(self._run.scope, projected.prior_read_refs)
        capacity = report.current.capacity if report.current else None
        if capacity and capacity.run_exhausted and projected.status == "HISTORY_LIMIT":
            report.status = "BUDGET_EXHAUSTED"
            return {
                "fallback_code": "BUDGET_EXHAUSTED",
                "fallback_stop_reason": "BUDGET_EXHAUSTED",
                "route": "fallback",
            }
        resumed = (
            self._run.resume_wait is not None
            and projected.status == "WAITING"
            and projected.pending_wait == self._run.resume_wait
        )
        if projected.status == "WAITING" and projected.pending_wait is not None and not resumed:
            wait = projected.pending_wait
            if (
                wait.kind == "WORKFLOW_RESULT"
                and self._run.checkpoint.pending_wait != wait
                and projected.pending_call is not None
            ):
                budget_receipt = await self._orch.budget.recover_tool(
                    self._run.scope,
                    wait.source_invocation_id,
                    lease=self._run.lease,
                    interval_id=self._run.interval_id,
                    allocation_id=None,
                )
                await self._orch.budget.settle(self._run.scope, budget_receipt, None)
                updated = self._run.checkpoint.model_copy(
                    update={"sequence": seq, "pending_wait": wait}
                )
                await self._orch.store.checkpoint(self._run.scope, updated, lease=self._run.lease)
                self._run.checkpoint = updated
            return {
                "result": _wait_result(
                    wait_ref=wait,
                    log_cursor=seq,
                    model_refs=tuple(self._run.model_refs),
                    call_ids=tuple(self._run.observed_call_ids),
                    locale=self._run.value.locale,
                ),
                "route": "done",
            }
        if (projected.status == "RECONCILE" or resumed) and projected.pending_call is not None:
            receipt = await self._orch.store.get_invocation(
                self._run.scope, projected.pending_call.invocation_id
            )
            if receipt is None:
                return {
                    "fallback_code": "TOOL_RECONCILIATION_REQUIRED",
                    "fallback_stop_reason": "TOOL_RECONCILIATION_REQUIRED",
                    "route": "fallback",
                }
            if receipt.arguments_ref.expires_at <= self._orch.clock():
                return {
                    "fallback_code": "CONTEXT_EXPIRED",
                    "fallback_stop_reason": "CONTEXT_EXPIRED",
                    "route": "fallback",
                }
            try:
                raw_args = await self._orch.store.get_payload(
                    self._run.scope, receipt.arguments_ref
                )
                args_payload = ToolArgumentsPayload.model_validate(raw_args)
            except ValueError as exc:
                code = (
                    "CONTEXT_EXPIRED"
                    if str(exc) == "CONTEXT_EXPIRED"
                    else "TOOL_RECONCILIATION_REQUIRED"
                )
                return {
                    "fallback_code": code,
                    "fallback_stop_reason": code,
                    "route": "fallback",
                }
            except Exception:
                return {
                    "fallback_code": "TOOL_RECONCILIATION_REQUIRED",
                    "fallback_stop_reason": "TOOL_RECONCILIATION_REQUIRED",
                    "route": "fallback",
                }
            wire_name = projected.pending_call.tool_reference.rsplit("@", 1)[0].replace(".", "__")
            calls = (
                ToolCall(
                    call_id=projected.pending_call.call_id,
                    name=wire_name,
                    arguments=args_payload.arguments,
                ),
            )
            if projected.pending_group:
                if not self._orch.pipeline.recovery_pairs or resumed:
                    raise PendingDelegationGroup("TOOL_RECONCILIATION_REQUIRED", stop_segment=True)
                calls = projected.pending_group
            try:
                validate_tool_calls(tuple(admitted_schemas), calls)
            except ModelInvalidToolCallsError as error:
                # A pending invocation belongs to reconciliation, not model repair.
                return {
                    "fallback_code": error.code,
                    "fallback_stop_reason": error.code,
                    "route": "fallback",
                }
            return {
                "pending_calls": calls,
                "recovered_batch": args_payload.batch,
                "route": "execute_tool",
            }
        if projected.status != "READY":
            return {
                "fallback_code": projected.status,
                "fallback_stop_reason": projected.status,
                "route": "fallback",
            }

        # Check durable outcomes before the next model request, including after a restart
        # between committing a failure and observing it in the graph.
        if _repeated_delegation_overflow(records):
            return {
                "fallback_code": "TOOL_OUTPUT_LIMIT",
                "fallback_stop_reason": "NO_PROGRESS_LIMIT",
                "route": "fallback",
            }

        # A resumed turn may have a new role or activation. Recheck discovery observations
        # before including them in the next model request.
        # Capacity limits new handoffs. Only the freshly authorized catalog
        # determines whether previously observed capability details are still visible.
        eligible_ids = tuple(agent_id.value for agent_id, _ in all_specialists)
        discovery_calls = {
            item.call.call_id
            for item in projected.items
            if item.call is not None and item.call.name == "get_agent_capabilities"
        }
        if any(
            result.kind == "tool_result"
            and result.call_id in discovery_calls
            and isinstance(result.content, dict)
            and bool(result.content.get("capabilities"))
            and result.content.get("agent_id") not in eligible_ids
            for result in projected.items
        ):
            return {
                "fallback_code": "CAPABILITY_DETAILS_STALE",
                "fallback_stop_reason": "CAPABILITY_DETAILS_STALE",
                "route": "fallback",
            }

        self._run.resume_wait = None
        self._run.history_evidence = projected.evidence
        # Later compaction may drop a turn the model already used.
        self._run.prior_evidence = tuple(
            dict.fromkeys((*self._run.prior_evidence, *projected.prior_evidence))
        )
        # Use the recorded call for both live runs and replay. A compacted or mixed
        # request still needs synthesis. Publication always revalidates access.
        if not state["repair_hint"]:
            decision = _simulation_decision(self._run, projected.items)
            if decision is not None:
                return decision
        number = self._run.pending_option
        if (
            number is not None
            and self._run.delegation_count == 1
            and not self._run.verified_blocks
            and not state["repair_hint"]
        ):
            answer = (
                f"Phương án {number} đang chờ duyệt ở bảng mô phỏng ngay phía trên. "
                "Xem lại nội dung trên thẻ trước khi duyệt. Chưa áp dụng thay đổi nào."
                if self._run.value.locale == "vi"
                else f"Option {number} is pending approval on the preceding simulation. "
                "Review the changes on its card before approving. No changes have been applied."
            )
            return {
                "candidate_final": ModelFinalResponse.from_markdown(answer),
                "route": "verify_final",
            }
        self._run.compacted_call_ids = projected.compacted_call_ids
        self._run.step_items = (
            prompt(
                has_compacted_observations=bool(projected.compacted_call_ids),
                has_omitted_prior_turns=bool(projected.omitted_prior_turns),
            ),
            *projected.items,
            *self._run.tool_repair_items,
        )
        # Keep enforcement independent of the optional diagnostics report.
        self._run.request_bytes = (
            None
            if use_counter
            else model_history_bytes(self._run.step_items) + schema_bytes + _REQUEST_FRAMING_BYTES
        )
        return {"route": "model"}

    async def _can_repair(self, state: ToolLoopGraphState, cause: str) -> bool:
        if self._run.first_output_error is None:
            self._run.first_output_error = cause
        if (
            self._run.review is not None
            or state["repair_attempts"] >= self._orch.limits.repair_per_response
        ):
            return False
        # Check the shared budget after settlement, including any child usage.
        available = (await self._orch.budget.remaining(self._run.scope)).available
        return min(available.root_model_requests, available.total_model_requests) > 0

    def _prompt_size(self, request: ToolModelRequest[ModelFinalResponse]) -> int | None:
        measure = self._orch.overflow_prompt_size
        if measure is None:
            return None
        try:
            size = measure(request)
        except Exception:
            return None
        return size if type(size) is int and size > 0 else None

    def _dispatch_review(self, review: WorkReview, updates: dict[str, object]) -> dict[str, object]:
        # The Markdown counter profile does not cover native structured output.
        schema_bytes = len(json.dumps(review.schema.model_json_schema()).encode())
        size = model_history_bytes(self._run.step_items)
        self._run.request_bytes = size + schema_bytes + _REQUEST_FRAMING_BYTES
        if (
            size > self._orch.history_limits.max_bytes
            or len(self._run.step_items) > self._orch.history_limits.max_items
        ):
            return {
                "fallback_code": "HISTORY_LIMIT",
                "fallback_stop_reason": "HISTORY_LIMIT",
                "route": "fallback",
            }
        return {**updates, "candidate_final": None, "route": "model"}

    async def _review_answer(
        self, review: WorkReview, request: ToolModelRequest[ModelFinalResponse]
    ) -> ToolModelResponse[ModelFinalResponse]:
        check = ToolModelRequest[WorkAnswerReview](
            invocation_key=request.invocation_key,
            items=request.items,
            tools=(),
            response_schema=review.schema,
            timeout_seconds=request.timeout_seconds,
            max_output_tokens=request.max_output_tokens,
            # Review needs output space for a structured decision, even when
            # the preceding investigation opted into reasoning for tool calls.
            model_policy="work_answer_review",
        )
        result = await self._orch.gateway.generate_step(check)
        if result.tool_calls or result.final is None:
            raise ModelInvalidOutputError("WORK_REVIEW_INVALID_DECISION", usage=result.usage)
        try:
            decision = review.schema.model_validate(result.final)
            final = review.apply(decision)
            if self._run.review_edit_repair and final.blocks == review.draft.blocks:
                raise ModelInvalidOutputError("WORK_REVIEW_UNCHANGED")
        except (ValueError, ModelInvalidOutputError) as error:
            logging.getLogger(__name__).info(
                "Work review rejected run_id=%s reason=%s",
                self._run.scope.orchestration_run_id,
                error.reason if isinstance(error, ReviewEditError) else "invalid_output",
            )
            if isinstance(error, ReviewEditError):
                raise _RejectedReviewEdit(error, result.usage) from None
            raise ModelInvalidOutputError("WORK_REVIEW_INVALID_EDIT", usage=result.usage) from None
        logging.getLogger(__name__).info(
            "Work answer review run_id=%s issues=%s",
            self._run.scope.orchestration_run_id,
            tuple(edit.issue for edit in decision.corrections),
        )
        return ToolModelResponse[ModelFinalResponse](
            final=final,
            model_ref=result.model_ref,
            usage=result.usage,
            model_changed=result.model_changed,
        )

    async def call_model(self, state: ToolLoopGraphState) -> dict[str, object]:
        rem = await self._orch.budget.remaining(self._run.scope)
        if rem.available.root_model_requests <= 0 or rem.available.total_model_requests <= 0:
            return {
                "fallback_code": "BUDGET_EXHAUSTED",
                "fallback_stop_reason": "BUDGET_EXHAUSTED",
                "route": "fallback",
            }
        step = state["step"] + 1
        req = self._model_request(self._run.step_items, rem)
        if self._run.investigation_deadline is not None:
            end = self._run.investigation_deadline + _SYNTHESIS_SECONDS
            seconds = end - asyncio.get_running_loop().time() - _PUBLICATION_SECONDS
            if seconds <= 0:
                return {
                    "fallback_code": "BUDGET_EXHAUSTED",
                    "fallback_stop_reason": "BUDGET_EXHAUSTED",
                    "route": "fallback",
                }
            req = req.model_copy(update={"timeout_seconds": min(req.timeout_seconds, seconds)})
        policy = self._orch.request_budget
        measured = None
        if self._run.request_bytes is None:
            if policy is None or not policy.enabled_for(self._orch.model_ref):
                return {"route": "prepare"}
            try:
                measured = policy.measure(req)
            except MeasurementUnavailable:
                # No reservation yet. Rebuild once under the conservative projection.
                return {"route": "prepare"}
            capacity = policy.capacity(measured, rem, self._orch.limits.input_tokens)
            report = self._run.diagnostics
            if report is not None:
                report.dispatch = capacity
                report.prompt_bytes = model_history_bytes(req.items[:1])
                if not capacity.fits:
                    report.stage = "dispatch"
                    report.status = (
                        "BUDGET_EXHAUSTED" if capacity.run_exhausted else "HISTORY_LIMIT"
                    )
            if not capacity.fits:
                code = "BUDGET_EXHAUSTED" if capacity.run_exhausted else "HISTORY_LIMIT"
                return {"fallback_code": code, "fallback_stop_reason": code, "route": "fallback"}
        else:
            # Recheck the assembled request against the latest ledger before reserving.
            required = self._run.request_bytes
            over_request = required > self._orch.limits.input_tokens
            if over_request or (rem.input_tokens_limited and required > rem.available.input_tokens):
                code = "HISTORY_LIMIT" if over_request else "BUDGET_EXHAUSTED"
                if self._run.diagnostics is not None:
                    self._run.diagnostics.stage = "dispatch"
                    self._run.diagnostics.status = code
                return {"fallback_code": code, "fallback_stop_reason": code, "route": "fallback"}
        # A shorter journal projection can still grow the wire prompt (e.g.
        # omission notices). Reject it before reserving or starting a preview.
        retry = self._run.overflow_retry
        if retry is not None:
            retry_size = self._prompt_size(req)
            if retry_size is None or retry_size >= retry.prompt_bytes:
                if self._run.diagnostics is not None:
                    self._run.diagnostics.stage = "dispatch"
                    self._run.diagnostics.status = "HISTORY_LIMIT"
                return {
                    "fallback_code": "HISTORY_LIMIT",
                    "fallback_stop_reason": "HISTORY_LIMIT",
                    "route": "fallback",
                }
            if self._run.diagnostics is not None:
                self._run.diagnostics.retry_prompt_bytes = retry_size
        operation_id = uuid4()
        retry_of = retry.parent if retry else None
        manual_receipt = None
        binding = None
        if isinstance(self._orch.gateway, BudgetedToolLoopGateway):
            binding = current_candidate_budget()
            assert binding is not None
            binding = replace(
                binding,
                operation_id=operation_id,
                retry_of=retry_of,
                repair_of=self._run.review_repair_of,
            )
        else:
            try:
                manual_receipt = await self._orch.budget.reserve(
                    self._run.scope,
                    UsageReservation(
                        kind="MODEL",
                        operation_id=operation_id,
                        retry_of=retry_of,
                        repair_of=self._run.review_repair_of,
                        interval_id=self._run.interval_id,
                    ),
                    lease=self._run.lease,
                )
            except BudgetError:
                return {
                    "fallback_code": "BUDGET_EXHAUSTED",
                    "fallback_stop_reason": "BUDGET_EXHAUSTED",
                    "route": "fallback",
                }
        if (
            self._orch.preview_factory is not None
            and not self._run.investigation_refs
            and not self._run.prior_evidence
            and not self._run.workload_notes
        ):
            self._run.preview = self._orch.preview_factory()
        preview = self._run.preview
        self._run.overflow_retry = None
        try:
            with (
                candidate_budget(binding) if binding is not None else nullcontext(),
                answer_preview_scope(preview, ModelFinalResponse) if preview else nullcontext(),
            ):
                if self._run.review is not None:
                    response = await self._review_answer(self._run.review, req)
                else:
                    response = await self._orch.gateway.generate_step(req)
            if policy is not None and measured is not None:
                policy.observe(
                    measured,
                    response.usage,
                    model_ref=response.model_ref,
                    model_changed=response.model_changed,
                )
                if self._run.diagnostics is not None:
                    self._run.diagnostics.counter_disabled = policy.disabled_reason
            # Recheck the current filtered catalog even for gateways that skip validation.
            validate_response_calls(
                req,
                response.tool_calls,
                usage=response.usage,
                reserved_call_ids=self._run.compacted_call_ids,
            )
        except ModelInvalidOutputError as error:
            if self._run.diagnostics is not None:
                self._run.diagnostics.provider_failure = "invalid_output"
            if policy is not None and measured is not None:
                policy.observe(measured, error.usage, model_changed=error.model_changed)
                if self._run.diagnostics is not None:
                    self._run.diagnostics.counter_disabled = policy.disabled_reason
            await self._run.abort_preview()
            if manual_receipt is not None:
                await self._orch.budget.settle(self._run.scope, manual_receipt, error.usage)
            code = "MODEL_INVALID_OUTPUT"
            hint = (
                "Return valid permitted tool calls according to the tool instructions, "
                "or answer the user directly in Markdown."
            )
            self._run.single_decision_repair = (
                error.content_error == "tool_markup"
                and bool(req.tools)
                and self._orch.prompt_version in WORK_PROJECTION_VERSIONS
            )
            empty_answer = error.schema_issues == (("text", "empty_visible_answer"),)
            if not req.tools and empty_answer:
                # Spend the existing repair on visible text only. Keep calibrated
                # requests on their measured policy.
                self._run.text_only_repair = self._orch.request_budget is None
                hint = (
                    "The last response had no visible answer. Write a short Markdown answer "
                    "using only verified observations. State what remains unknown."
                )
            elif error.content_error == "tool_markup":
                hint = (
                    "Tool markup in visible text was rejected. No call from that response ran. "
                    "If you still need an available tool, use a native function call with "
                    "empty message content. Otherwise answer in plain Markdown using verified "
                    "results and state any remaining gaps. Never write tool markup in text."
                    if req.tools
                    else "Tool markup in visible text was rejected. Return plain Markdown "
                    "using verified results. Do not embed tool calls in the answer."
                )
            elif error.content_error == "content_shape":
                hint = "Return the answer as a single Markdown text string."
            if isinstance(error, MarkdownLimitError):
                hint = error.repair_hint
            if isinstance(error, ModelInvalidToolCallsError) and self._run.review is None:
                code = error.code
                hint = (
                    "The previous tool calls were rejected before execution. Use the feedback "
                    "to correct the calls with new call IDs, or answer directly in Markdown."
                )
                self._run.tool_repair_items = error.items
            else:
                self._run.tool_repair_items = ()
            cause = error.reason or error.content_error or code
            if empty_answer:
                cause = "empty_visible_answer"
            elif isinstance(error, MarkdownLimitError):
                cause = "answer_size_limit"
            repair = await self._can_repair(state, cause)
            review_hint = None
            schema_failure = error.reason in ("final_arguments", "final_schema", "invalid_json")
            if error.reason == "missing_final_call":
                review_hint = "Submit the review decision via the final function only."
            elif schema_failure and error.schema_issues:
                # The gateway provides schema paths and rules only. Never replay
                # rejected arguments, call IDs or tool feedback into a review.
                review_hint = (
                    "Correct the review against the original draft and observations. "
                    "Return a single valid decision matching the supplied schema. "
                    "Invalid fields and rules follow. " + json.dumps(error.schema_issues)
                )
            elif (
                isinstance(error, _RejectedReviewEdit)
                and self._orch.prompt_version in SCORE_PROMPT_VERSIONS
            ):
                review_hint = error.hint
            if (
                self._run.review is not None
                and review_hint is not None
                and self._run.review_repair_of is None
                # A reclaimed interval has no durable per-response repair counter.
                and (active := current_candidate_budget()) is not None
                and not active.resumed_interval
                and state["repair_attempts"] < self._orch.limits.repair_per_response
            ):
                # Preserve the exact review, including its schema and evidence. Never
                # return to prepare_step, which would reopen normal tool selection.
                if denied := await self._publication_access_error():
                    return {
                        "fallback_code": denied,
                        "fallback_stop_reason": denied,
                        "route": "fallback",
                    }
                self._run.review_repair_of = operation_id
                self._run.review_edit_repair = (
                    isinstance(error, _RejectedReviewEdit) or schema_failure
                )
                self._run.step_items += (
                    ToolItem(
                        kind="message",
                        role="developer",
                        content=review_hint,
                    ),
                )
                logging.getLogger(__name__).info(
                    "Review repair run_id=%s step=%d reason=%s",
                    self._run.scope.orchestration_run_id,
                    step,
                    error.edit_reason if isinstance(error, _RejectedReviewEdit) else error.reason,
                )
                return self._dispatch_review(
                    self._run.review,
                    {
                        "step": step,
                        "repair_attempts": state["repair_attempts"] + 1,
                    },
                )
            logging.getLogger(__name__).info(
                "Orchestrator output rejected run_id=%s step=%d final_only=%s cause=%s repair=%s",
                self._run.scope.orchestration_run_id,
                step,
                not req.tools,
                cause,
                repair,
            )
            if repair:
                return {
                    "step": step,
                    "repair_attempts": state["repair_attempts"] + 1,
                    "repair_hint": hint,
                    "route": "prepare",
                }
            return {
                "step": step,
                "fallback_code": code,
                "fallback_stop_reason": code,
                "route": "fallback",
            }
        except (ModelTimeoutError, ModelUnavailableError, ModelRateLimitError) as exc:
            await self._run.abort_preview()
            if self._run.diagnostics is not None:
                self._run.diagnostics.provider_failure = (
                    "timeout"
                    if isinstance(exc, ModelTimeoutError)
                    else "rate_limit"
                    if isinstance(exc, ModelRateLimitError)
                    else "unavailable"
                )
            reported_usage = exc.usage if isinstance(exc, ModelUnavailableError) else None
            if policy is not None and measured is not None:
                policy.observe(measured, reported_usage)
                if self._run.diagnostics is not None:
                    self._run.diagnostics.counter_disabled = policy.disabled_reason
            if manual_receipt is not None:
                await self._orch.budget.settle(self._run.scope, manual_receipt, reported_usage)
            if self._run.review is not None:
                # Never restart synthesis or retry a failed review with a narrower view.
                code = (
                    "HISTORY_LIMIT"
                    if isinstance(exc, ModelContextOverflowError)
                    else "MODEL_UNAVAILABLE"
                )
                return {
                    "step": step,
                    "fallback_code": code,
                    "fallback_stop_reason": code,
                    "route": "fallback",
                }
            if isinstance(exc, ModelContextOverflowError):
                size = self._prompt_size(req)
                # Only shrink the history, never the objective or repair contract.
                history_limit = (
                    model_history_bytes(req.items[1:])
                    - model_history_bytes(self._run.tool_repair_items)
                    - 1
                )
                if self._run.diagnostics is not None:
                    self._run.diagnostics.provider_failure = "context_overflow"
                    self._run.diagnostics.status = "HISTORY_LIMIT"
                    self._run.diagnostics.stage = "dispatch"
                if (
                    size is not None
                    and history_limit > 0
                    and state["transient_retries"]
                    < self._run.checkpoint.limits.retry_per_invocation
                ):
                    balance = (await self._orch.budget.remaining(self._run.scope)).available
                    if min(balance.root_model_requests, balance.total_model_requests) <= 0:
                        if self._run.diagnostics is not None:
                            self._run.diagnostics.status = "BUDGET_EXHAUSTED"
                        return {
                            "step": step,
                            "fallback_code": "BUDGET_EXHAUSTED",
                            "fallback_stop_reason": "BUDGET_EXHAUSTED",
                            "route": "fallback",
                        }
                    self._run.overflow_retry = _OverflowRetry(operation_id, size, history_limit)
                    return {
                        "step": step,
                        "transient_retries": state["transient_retries"] + 1,
                        "route": "prepare",
                    }
                return {
                    "step": step,
                    "fallback_code": "HISTORY_LIMIT",
                    "fallback_stop_reason": "HISTORY_LIMIT",
                    "route": "fallback",
                }
            if isinstance(exc, ModelRequestRejectedError):
                if self._run.diagnostics is not None:
                    self._run.diagnostics.provider_failure = "request_rejected"
                return {
                    "step": step,
                    "fallback_code": "MODEL_UNAVAILABLE",
                    "fallback_stop_reason": "MODEL_UNAVAILABLE",
                    "route": "fallback",
                }
            limited = isinstance(exc, ModelRateLimitError)
            if (
                state["transient_retries"] < self._orch.limits.retry_per_invocation
                and min(rem.available.root_model_requests, rem.available.total_model_requests) > 1
            ):
                if limited:
                    # Retry the decision once, without replaying a completed handoff.
                    await asyncio.sleep(1)
                return {
                    "step": step,
                    "transient_retries": state["transient_retries"] + 1,
                    "route": "prepare",
                }
            return {
                "step": step,
                "fallback_code": "MODEL_UNAVAILABLE",
                "fallback_stop_reason": "MODEL_RATE_LIMITED" if limited else "MODEL_UNAVAILABLE",
                "route": "fallback",
            }
        except BudgetError:
            await self._run.abort_preview()
            if manual_receipt is not None:
                await self._orch.budget.settle(self._run.scope, manual_receipt, None)
            return {
                "step": step,
                "fallback_code": "BUDGET_EXHAUSTED",
                "fallback_stop_reason": "BUDGET_EXHAUSTED",
                "route": "fallback",
            }

        if manual_receipt is not None:
            await self._orch.budget.settle(self._run.scope, manual_receipt, response.usage)
        if response.model_ref not in self._run.model_refs:
            self._run.model_refs.append(response.model_ref)

        self._run.tool_repair_items = ()
        self._run.single_decision_repair = False
        self._run.text_only_repair = False
        calls = response.tool_calls
        if calls:
            # A slow model may cross the cutoff after receiving the tool list.
            # No invocation has started. Rebuild the final request without tools.
            if self._run.step_tools and self._run.synthesis_due():
                await self._run.abort_preview()
                return {"step": step, "route": "prepare"}
            call = calls[0]
            # A mistyped reference is repairable before dispatch. Never substitute an
            # ID or retry a denied delegation. The pipeline validates the new decision.
            if len(calls) == 1 and _unknown_workload_project(call, self._run.observed_evidence):
                await self._run.abort_preview()
                if await self._can_repair(state, "DELEGATION_CONTEXT_DENIED"):
                    return {
                        "step": step,
                        "repair_attempts": state["repair_attempts"] + 1,
                        "repair_hint": (
                            "No delegation ran. The project reference was not issued this turn. "
                            "Copy the exact matching PROJECT ref_id from the current tool result "
                            "into context_ref_ids, or clarify if the target is ambiguous."
                        ),
                        "route": "prepare",
                    }
                return {
                    "fallback_code": "CONTEXT_UNAVAILABLE",
                    "fallback_stop_reason": "DELEGATION_CONTEXT_DENIED",
                    "route": "fallback",
                }
            if len(calls) > 1:
                delegations = all(c.name == "delegate_agent" for c in calls)
                eligible = False
                if (
                    delegations
                    and self._run.admitted is not None
                    and any(t.reference == "delegate_agent@2" for t in self._run.step_tools)
                ):
                    try:
                        handoffs = await self._orch.pipeline.preflight_delegations(
                            self._run.scope,
                            calls,
                            admitted=self._run.admitted,
                            lease=self._run.lease,
                        )
                    except ToolPolicyError:
                        pass
                    else:
                        eligible = pair_kind(handoffs) in self._run.delegation_pairs
                if not eligible and (
                    delegations or any(call.name not in self._run.parallel_reads for call in calls)
                ):
                    await self._run.abort_preview()
                    if await self._can_repair(state, "TOOL_BATCH_REQUIRES_READS"):
                        self._run.single_decision_repair = (
                            self._orch.prompt_version in WORK_PROJECTION_VERSIONS
                        )
                        return {
                            "step": step,
                            "repair_attempts": state["repair_attempts"] + 1,
                            "repair_hint": (
                                "Request only one tool per response."
                                if not self._run.parallel_reads
                                else "Group only independent read tools. "
                                "Request other tools individually."
                            ),
                            "route": "prepare",
                        }
                    return {
                        "fallback_code": "TOOL_BATCH_REQUIRES_READS",
                        "fallback_stop_reason": "TOOL_BATCH_REQUIRES_READS",
                        "route": "fallback",
                    }
                if len(calls) > rem.available.total_tool_calls:
                    await self._run.abort_preview()
                    return {
                        "fallback_code": "BUDGET_EXHAUSTED",
                        "fallback_stop_reason": "BUDGET_EXHAUSTED",
                        "route": "fallback",
                    }
            if call.name != "delegate_agent" or call.arguments.get("agent_id") != AgentId.PLANNING:
                await self._run.abort_preview()
            return {
                "step": step,
                "repair_attempts": 0,
                "transient_retries": 0,
                "repair_hint": None,
                "pending_calls": calls,
                "route": "execute_tool",
            }
        assert response.final is not None
        if preview is not None:
            await preview.flush()
        return {
            "step": step,
            "transient_retries": 0,
            "repair_hint": None,
            "candidate_final": response.final,
            "route": "verify_final",
        }

    async def execute_tool(self, state: ToolLoopGraphState) -> dict[str, object]:
        calls = state["pending_calls"]
        admitted = self._run.admitted
        if not calls or admitted is None:
            return {
                "fallback_code": "TOOL_RUNTIME_UNAVAILABLE",
                "fallback_stop_reason": "TOOL_RUNTIME_UNAVAILABLE",
                "route": "fallback",
            }
        try:
            if len(calls) == 1:
                outcomes = (
                    await self._orch.pipeline.execute(
                        self._run.scope,
                        calls[0],
                        admitted=admitted,
                        lease=self._run.lease,
                        resume_wait=self._run.resume_wait,
                        batch=state["recovered_batch"],
                        journal=self._run.journal,
                    ),
                )
            elif all(call.name == "delegate_agent" for call in calls):
                try:
                    outcomes = await self._orch.pipeline.execute_delegations(
                        self._run.scope,
                        calls,
                        admitted=admitted,
                        lease=self._run.lease,
                        journal=self._run.journal,
                    )
                    self._run.group_pending = False
                except PendingDelegationGroup:
                    raise
                except (BudgetError, ToolPolicyError) as exc:
                    code = exc.code if isinstance(exc, ToolPolicyError) else "BUDGET_EXHAUSTED"
                    if state["recovered_batch"] is not None:
                        raise PendingDelegationGroup(code, stop_segment=True) from None
                    return {
                        "fallback_code": code,
                        "fallback_stop_reason": code,
                        "route": "fallback",
                    }
            else:
                batch_id = uuid5(
                    self._run.scope.orchestration_run_id, _digest([call.call_id for call in calls])
                )
                async with asyncio.TaskGroup() as group:
                    tasks = [
                        group.create_task(
                            self._orch.pipeline.execute(
                                self._run.scope,
                                call,
                                admitted=admitted,
                                lease=self._run.lease,
                                batch=ToolBatchPosition(id=batch_id, index=index),
                                journal=self._run.journal,
                            )
                        )
                        for index, call in enumerate(calls)
                    ]
                outcomes = tuple(task.result() for task in tasks)
            self._run.resume_wait = None
        finally:
            self._run.close_admitted()
        return {
            "pending_calls": (),
            "recovered_batch": None,
            "last_outcomes": outcomes,
            "route": "observe_result",
        }

    async def observe_result(self, state: ToolLoopGraphState) -> dict[str, object]:
        outcomes = state["last_outcomes"]
        if not outcomes:
            return {
                "fallback_code": "TOOL_RUNTIME_UNAVAILABLE",
                "fallback_stop_reason": "TOOL_RUNTIME_UNAVAILABLE",
                "route": "fallback",
            }
        for outcome in outcomes:
            update = await self._observe_tool(outcome)
            if update["route"] != "prepare":
                return update
        return {"last_outcomes": (), "route": "prepare"}

    async def _observe_tool(self, outcome: ToolOutcome) -> dict[str, object]:
        self._run.last_invocation_id = outcome.invocation_id
        records = await self._run.journal.refresh()
        seq = records[-1].sequence if records else 0

        if isinstance(outcome, DeferredToolResult):
            updated = self._run.checkpoint.model_copy(
                update={"sequence": seq, "pending_wait": outcome.wait_ref}
            )
            self._run.checkpoint = updated
            await self._orch.store.checkpoint(self._run.scope, updated, lease=self._run.lease)
            progress_note = None
            if outcome.wait_ref.kind == "WORKFLOW_RESULT" and self._run.preview is not None:
                text = await self._run.preview.keep_text()
                self._run.preview = None
                if text and text.strip():
                    progress_note = TextResponseBlock(text=text)
            return {
                "result": _wait_result(
                    wait_ref=outcome.wait_ref,
                    log_cursor=seq,
                    model_refs=tuple(self._run.model_refs),
                    call_ids=tuple(self._run.observed_call_ids),
                    locale=self._run.value.locale,
                    progress_note=progress_note,
                ),
                "route": "done",
            }

        await self._run.abort_preview()
        if isinstance(outcome, RejectedToolResult):
            if outcome.stop_segment:
                return {
                    "fallback_code": outcome.safe_code,
                    "fallback_stop_reason": outcome.safe_code,
                    "route": "fallback",
                }
            updated = self._run.checkpoint.model_copy(update={"sequence": seq})
            self._run.checkpoint = updated
            await self._orch.store.checkpoint(self._run.scope, updated, lease=self._run.lease)
            return {"route": "prepare"}

        assert isinstance(outcome, CompletedToolResult)
        if outcome.call_id not in self._run.observed_call_ids:
            self._run.observed_call_ids.append(outcome.call_id)

        raw = await self._orch.store.get_payload(self._run.scope, outcome.payload_ref)
        payload = ToolResultPayload.model_validate(raw)
        self._run.observed_evidence.extend(dict.fromkeys((*outcome.evidence, *payload.references)))

        # Update loaded skill pins when load_skill completes.
        skill_pins = list(self._run.checkpoint.skill_versions)
        if payload.loaded_skill is not None and payload.loaded_skill not in skill_pins:
            skill_pins.append(payload.loaded_skill)

        # Inspect invocation metadata for context projection, artifact tracking & no-progress.
        receipt = await self._orch.store.get_invocation(self._run.scope, outcome.invocation_id)
        tool_ref = receipt.descriptor.tool_reference if receipt is not None else ""
        args_fp = receipt.descriptor.arguments_fingerprint if receipt is not None else ""

        if tool_ref in _CONTEXT_READ_TOOLS:
            obs = ContextReadObservation.model_validate(payload.output)
            _collect_context_evidence(self._run, obs)
            if self._orch.observation_sink is not None:
                self._orch.observation_sink[obs.invocation_id] = obs
            if self._orch.projector is not None:
                head = self._orch.projector.current or self._orch.projector.empty()
                self._orch.projector.apply(head, obs)
        elif tool_ref == "delegate_agent@2":
            value = DelegateAgentOutputV2.model_validate(payload.output)
            await _collect_delegation_evidence(
                self._run, value, outcome.invocation_id, self._orch.retrieval_projection
            )
            if self._orch.evidence_sink is not None:
                self._orch.evidence_sink((*value.evidence, *value.artifact_refs))
        elif tool_ref == "automation.preview@1":
            self._run.verified_blocks.append(
                DailySummaryResponseBlock.model_validate(payload.output)
            )
            self._run.proposal_pending = True

        # No-progress guard: 2 identical (tool, args, resource_versions, semantic_result) calls.
        versions_fp = _digest(
            [(str(r.resource_id), r.version, r.fingerprint) for r in outcome.evidence]
        )
        result_fp = _digest(_strip_ephemeral(payload.output))
        signature = (tool_ref, args_fp, versions_fp, result_fp)
        if self._run.last_progress_signature == signature:
            return {
                "fallback_code": "NO_PROGRESS_LIMIT",
                "fallback_stop_reason": "NO_PROGRESS_LIMIT",
                "route": "fallback",
            }
        self._run.last_progress_signature = signature

        obs_event_id = uuid5(outcome.invocation_id, "observed")
        if any(r.event_id == obs_event_id for r in records):
            next_seq = seq
        else:
            obs_rec = await self._orch.store.append(
                self._run.scope,
                EventDraft(event_id=obs_event_id, kind="tool.observed"),
                expected_sequence=seq,
                lease=self._run.lease,
            )
            next_seq = obs_rec.sequence
        updated = self._run.checkpoint.model_copy(
            update={
                "sequence": next_seq,
                "pending_wait": None,
                "skill_versions": tuple(skill_pins),
                "payload_refs": (*self._run.checkpoint.payload_refs, outcome.payload_ref),
            }
        )
        self._run.checkpoint = updated
        await self._orch.store.checkpoint(self._run.scope, updated, lease=self._run.lease)
        return {"route": "prepare"}

    async def _publication_access_error(self) -> str | None:
        # Shared by live and replayed delegations. Access can change while the
        # model is composing a response, even for evidence it does not cite.
        review_refs = (
            ref
            for ref in self._run.observed_evidence
            if ref.resource_type == REVIEW_SIGNAL_RESOURCE
        )
        # Keep the first observation, as in history replay. A changed binding
        # for the same ID must never be hidden by deduplication.
        sources: dict[UUID, ContextReference] = {}
        for ref in (*self._run.investigation_refs, *review_refs, *self._run.prior_evidence):
            if not sources.setdefault(ref.reference_id, ref).same_observation(ref):
                return "CONTEXT_STALE"
        refs = tuple(sources.values())
        if refs:
            try:
                current = RevalidatedContext.model_validate(
                    await self._orch.access.revalidate(self._run.scope, refs)
                )
            except Exception:
                code = "CONTEXT_UNAVAILABLE"
            else:
                if not current.allowed:
                    code = "CONTEXT_REVOKED"
                elif current.references != refs:
                    code = "CONTEXT_UNAVAILABLE"
                elif not current.fresh:
                    code = "CONTEXT_STALE"
                else:
                    code = None
            return code
        return None

    async def verify_final(self, state: ToolLoopGraphState) -> dict[str, object]:
        candidate = state["candidate_final"]
        if candidate is None:
            return {
                "fallback_code": "FINAL_VERIFICATION_FAILED",
                "fallback_stop_reason": "FINAL_VERIFICATION_FAILED",
                "route": "fallback",
            }
        if code := await self._publication_access_error():
            await self._run.abort_preview()
            return {"fallback_code": code, "fallback_stop_reason": code, "route": "fallback"}
        artifacts = ObservedArtifactState(
            draft_available=self._run.draft_available,
            proposal_pending=self._run.proposal_pending,
            applied_write=self._run.applied_write,
            verified_blocks=tuple(self._run.verified_blocks),
        )
        model_evidence = tuple(
            dict.fromkeys(
                ref
                for ref in (*self._run.observed_evidence, *self._run.history_evidence)
                if ref.resource_type != REVIEW_SIGNAL_RESOURCE
            )
        )
        try:
            if self._run.workload_notes and candidate.outcome == "ANSWER":
                first, *rest = candidate.blocks
                if first.kind == "text" and first.text:
                    prefix = "\n\n".join(dict.fromkeys(self._run.workload_notes)) + "\n\n"
                    text = prefix + first.text
                    validate_publication_limits([{"kind": "text", "text": text}])
                    candidate = candidate.model_copy(
                        update={
                            "summary": (prefix + candidate.summary)[:4000],
                            "blocks": (first.model_copy(update={"text": text}), *rest),
                        }
                    )
            published = verify_final_candidate(
                candidate,
                scope=self._run.scope,
                observed_evidence=model_evidence,
                observed_call_ids=tuple(self._run.observed_call_ids),
                observed_artifacts=artifacts,
                model_refs=tuple(self._run.model_refs),
                source_invocation_id=self._run.last_invocation_id,
            )
            if (
                self._orch.prompt_version in REVIEW_PROMPT_VERSIONS
                and self._run.review is None
                and self._run.investigation_refs
                and (
                    review := WorkReview.prepare(
                        candidate,
                        self._run.step_items,
                        score_refs=self._run.history_evidence
                        if self._orch.prompt_version in SCORE_PROMPT_VERSIONS
                        else (),
                        locale=self._run.value.locale,
                    )
                )
            ):
                # Check only the visible evidence. Re-enter the same budgeted dispatch
                # and revalidate access again before publishing the reviewed answer.
                await self._run.abort_preview()
                self._run.close_admitted()
                self._run.review = review
                self._run.step_tools = ()
                self._run.parallel_reads = ()
                self._run.delegation_pairs = frozenset()
                self._run.step_items = review.items(
                    self._run.value.message,
                    focused=self._orch.prompt_version in FOCUSED_PROMPT_VERSIONS,
                    inline_dates=self._orch.prompt_version in SCORE_PROMPT_VERSIONS,
                )
                return self._dispatch_review(review, {})
            publication = published.model_dump(mode="json")
            retrieval_projection = self._orch.retrieval_projection
            if retrieval_projection is not None:
                publication["output"]["blocks"] = [
                    await retrieval_projection.prepare_for_storage(block)
                    if isinstance(block, RetrievalAnswerResponseBlock)
                    else block.model_dump(mode="json")
                    for block in published.output.blocks
                ]
            validate_publication_limits(publication["output"]["blocks"])
        except CompletionCoverageConflict:
            return {
                "fallback_code": "CONTEXT_UNAVAILABLE",
                "fallback_stop_reason": "CONTEXT_UNAVAILABLE",
                "route": "fallback",
            }
        except (FinalVerificationError, MarkdownLimitError) as exc:
            await self._run.abort_preview()
            if isinstance(exc, MarkdownLimitError):
                code = stop_reason = "MODEL_INVALID_OUTPUT"
                hint = exc.repair_hint
            else:
                code = exc.code
                stop_reason = "FINAL_VERIFICATION_FAILED"
                hint = (
                    f"Previous answer could not be verified ({code}). "
                    "Reply in Markdown using only verified tool results and ask a focused "
                    "question only if essential information is missing."
                )
            if await self._can_repair(state, code):
                return {
                    "repair_attempts": state["repair_attempts"] + 1,
                    "candidate_final": None,
                    "repair_hint": hint,
                    "route": "prepare",
                }
            return {
                "fallback_code": code,
                "fallback_stop_reason": stop_reason,
                "route": "fallback",
            }

        records = await self._run.journal.refresh()
        seq = records[-1].sequence if records else 0
        msg_ref = await self._orch.store.put_payload(
            self._run.scope,
            MessagePayload(
                role="assistant",
                text=candidate.summary,
                # Persist dependencies for publication recovery and later turns.
                # Historical facts cannot authorize a current citation or write.
                references=model_evidence,
                inherited_references=tuple(
                    ref for ref in self._run.prior_evidence if ref not in model_evidence
                ),
                verified_publication=publication,
            ).model_dump(mode="json"),
            classification="RAW_CONTEXT",
            kind="MODEL_OUTPUT",
            lease=self._run.lease,
        )
        done_rec = await self._orch.store.append(
            self._run.scope,
            EventDraft(
                event_id=uuid5(self._run.scope.orchestration_run_id, f"turn.completed:{seq}"),
                kind="turn.completed",
                payload_ref=msg_ref,
                correlation_id=self._run.lease.job_id,
            ),
            expected_sequence=seq,
            lease=self._run.lease,
        )
        updated = self._run.checkpoint.model_copy(
            update={
                "sequence": done_rec.sequence,
                "pending_wait": published.wait_ref,
                "payload_refs": (*self._run.checkpoint.payload_refs, msg_ref),
            }
        )
        self._run.checkpoint = updated
        await self._orch.store.checkpoint(self._run.scope, updated, lease=self._run.lease)
        self._run.preview = None
        return {"result": published, "route": "done"}

    async def fallback(self, state: ToolLoopGraphState) -> dict[str, object]:
        self._run.close_admitted()
        code = state["fallback_code"] or "ORCHESTRATOR_MANUAL_FALLBACK"
        stop = state["fallback_stop_reason"] or code
        if self._run.first_output_error is not None:
            logging.getLogger(__name__).warning(
                "Orchestrator fallback run_id=%s first_output_error=%s stop_reason=%s",
                self._run.scope.orchestration_run_id,
                self._run.first_output_error,
                stop,
            )
        return {
            "result": _fallback_response(
                code=code,
                stop_reason=stop,
                model_refs=tuple(self._run.model_refs),
                call_ids=tuple(self._run.observed_call_ids),
            ),
            "route": "done",
        }
