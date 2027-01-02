"""Provider-neutral contracts shared by all activated Agent Harnesses."""

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal, Protocol
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    computed_field,
    field_validator,
    model_validator,
)

from work_management_ai.agents.retrieve.contracts import PublicURL
from work_management_ai.schemas.chat_limits import MAX_ASSISTANT_TEXT
from work_management_ai.schemas.task_layout import TaskLayout
from work_management_ai.schemas.workload_layout import WorkloadLayout

type JsonScalar = str | int | float | bool | None
type JsonValue = JsonScalar | list[JsonValue] | dict[str, JsonValue]


class _StrictFrozenModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class AgentId(StrEnum):
    ORCHESTRATOR = "orchestrator"
    WORK_INTELLIGENCE = "work_intelligence"
    PLANNING = "planning"
    ASSIGNMENT = "assignment"
    DAILY_UPDATE = "daily_update"
    RISK = "risk"
    REPORTING = "reporting"
    RETRIEVE = "retrieve"


class AgentRunStatus(StrEnum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    AWAITING_INPUT = "AWAITING_INPUT"
    AWAITING_HUMAN = "AWAITING_HUMAN"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class RiskLevel(StrEnum):
    READ_ONLY = "READ_ONLY"
    PROPOSAL_ONLY = "PROPOSAL_ONLY"
    EXPLICIT_WRITE = "EXPLICIT_WRITE"


# Contract ceiling only. PolicyGuard enforces the lower limits in each manifest.
MAX_AGENT_INPUT_TOKENS = 512_000


class AgentBudget(_StrictFrozenModel):
    max_model_attempts: int = Field(default=3, ge=0, le=7)
    # Pooled runs charge both directions and use max_output_tokens per request.
    max_total_tokens: int | None = Field(
        default=None, ge=1, le=512_000, exclude_if=lambda value: value is None
    )
    max_input_tokens: int = Field(default=24000, ge=0, le=MAX_AGENT_INPUT_TOKENS)
    max_output_tokens: int = Field(default=4000, ge=0, le=8000)
    max_iterations: int = Field(ge=1, le=16)
    max_tool_calls: int = Field(ge=0, le=32)
    max_handoffs: int = Field(default=0, ge=0, le=16)
    max_replans: int = Field(default=0, ge=0, le=4)
    timeout_seconds: int = Field(ge=1, le=180)


class ActorReference(_StrictFrozenModel):
    membership_id: UUID
    organization_id: UUID


class ResolvedActorContext(_StrictFrozenModel):
    membership_id: UUID
    organization_id: UUID
    role: Literal["ADMIN", "MANAGER", "EMPLOYEE"]
    is_active: bool


class ContextReference(_StrictFrozenModel):
    reference_id: UUID
    organization_id: UUID
    resource_type: str = Field(min_length=1, max_length=100)
    resource_id: UUID
    version: int | None = Field(default=None, ge=1)
    fingerprint: str | None = Field(default=None, min_length=1, max_length=128)
    observed_at: datetime
    freshness_required: bool = True

    def same_observation(self, other: "ContextReference") -> bool:
        """Repeated versioned Work reads can differ only in their observation time."""
        return self == other or (
            self.resource_type
            in {"PROJECT", "TASK", "DEPENDENCY", "ACCEPTANCE_CRITERION", "BLOCKER", "RISK_CONTEXT"}
            and (self.version is not None or self.fingerprint is not None)
            and self == other.model_copy(update={"observed_at": self.observed_at})
        )


class ParallelRead(StrEnum):
    """Runtime authority derived from verified locks, never from the goal text."""

    PROJECT = "work.read_project"
    RISK = "risk.explain"

    @property
    def pin(self) -> tuple[AgentId, str]:
        return {
            ParallelRead.PROJECT: (AgentId.WORK_INTELLIGENCE, "1.7.0"),
            ParallelRead.RISK: (AgentId.RISK, "1.2.0"),
        }[self]

    @classmethod
    def for_target(cls, ref: ContextReference) -> "ParallelRead | None":
        if ref.version is None or not ref.freshness_required:
            return None
        kind = ref.resource_type.upper()
        if kind == "PROJECT":
            return cls.PROJECT
        if kind == "TASK" or (kind == "RISK_CONTEXT" and ref.fingerprint):
            return cls.RISK
        return None


class DelegationBrief(_StrictFrozenModel):
    objective: str = Field(min_length=1, max_length=4000)
    constraints: tuple[str, ...] = Field(default=(), max_length=16)
    expected_result: str = Field(min_length=1, max_length=500)


class AgentHandoff(_StrictFrozenModel):
    schema_version: Literal["1.0"] = "1.0"
    orchestration_run_id: UUID
    parent_agent_run_id: UUID
    target_agent_id: AgentId
    target_agent_version: str = Field(min_length=1, max_length=64)
    capability: str = Field(min_length=1, max_length=100)
    objective: str = Field(min_length=1, max_length=4_000)
    typed_input: dict[str, JsonValue]
    context_references: tuple[ContextReference, ...]
    actor: ActorReference
    budget: AgentBudget
    step_id: str = Field(min_length=1, max_length=128)
    idempotency_key: str = Field(min_length=1, max_length=255)

    @field_validator("budget")
    @classmethod
    def legacy_attempts(cls, value: AgentBudget) -> AgentBudget:
        if value.max_model_attempts > 5:
            raise ValueError("agent model attempt limit exceeded")
        return value


CompletionTitles = Annotated[
    tuple[Annotated[str, Field(min_length=1, max_length=200)], ...],
    Field(min_length=1, max_length=12),
]


class AgentHandoffV2(_StrictFrozenModel):
    """Goal and references bound by the runtime for one Specialist run."""

    schema_version: Literal["2.0"] = "2.0"
    orchestration_run_id: UUID
    parent_agent_run_id: UUID
    target_agent_id: AgentId
    target_agent_version: str = Field(min_length=1, max_length=64)
    brief: DelegationBrief
    task_layout: TaskLayout | None = Field(default=None, exclude_if=lambda v: v is None)
    workload_layout: WorkloadLayout | None = Field(default=None, exclude_if=lambda v: v is None)
    # A ceiling on the requested outcome, never an execution grant.
    current_workload_week: int | None = Field(
        default=None, strict=True, ge=1, le=2147483647, exclude_if=lambda v: v is None
    )
    simulation_only: bool = Field(default=False, strict=True, exclude_if=lambda v: not v)
    reassignment_review_requested: bool = Field(
        default=False, strict=True, exclude_if=lambda v: not v
    )
    # Presentation preference only. It never changes scope or authorizes reads.
    prefer_task_assignments: bool = Field(default=False, strict=True, exclude_if=lambda v: not v)
    # Advisory evidence goal from the validated Work request, never a read grant.
    dependency_paths: bool = Field(default=False, strict=True, exclude_if=lambda v: not v)
    locked_task: ContextReference | None = Field(default=None, exclude_if=lambda v: v is None)
    project_completion_only: bool = Field(default=False, strict=True, exclude_if=lambda v: not v)
    completion_task_titles: CompletionTitles | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    completion_task_title: str | None = Field(
        default=None, min_length=1, max_length=200, exclude_if=lambda v: v is None
    )
    context_references: tuple[ContextReference, ...] = Field(max_length=64)
    evidence_set_ref: UUID | None = Field(default=None, exclude_if=lambda value: value is None)
    # Runtime-only binding. Absent on ordinary and historical handoffs.
    locked_project: ContextReference | None = Field(default=None, exclude_if=lambda v: v is None)
    actor: ActorReference
    source_turn_ref: UUID
    locale: Literal["vi", "en"]
    timezone: str = Field(min_length=1, max_length=100)
    budget: AgentBudget
    step_id: str = Field(min_length=1, max_length=128)
    idempotency_key: str = Field(min_length=1, max_length=255)

    @property
    def parallel_read(self) -> ParallelRead | None:
        # Derived so historical fingerprints and ordinary single reads stay unchanged.
        if (self.locked_project is None) == (self.locked_task is None):
            return None
        target = self.locked_project or self.locked_task
        if (
            target is None
            or target.organization_id != self.actor.organization_id
            or self.evidence_set_ref is not None
            or self.budget.max_handoffs
        ):
            return None
        operation = ParallelRead.for_target(target)
        if operation is None or operation.pin != (self.target_agent_id, self.target_agent_version):
            return None
        if (operation is ParallelRead.PROJECT) != (self.locked_project is not None):
            return None
        return operation

    @model_validator(mode="after")
    def bounded_attempts(self) -> "AgentHandoffV2":
        task = self.locked_task
        if task is not None and self.context_references != (task,):
            # A selected Work TASK may be pinned to its published RISK_CONTEXT.
            if len(self.context_references) != 2:
                raise ValueError("invalid Risk task scope")
            selected, assessment = self.context_references
            if (
                assessment != task
                or task.resource_type != "RISK_CONTEXT"
                or selected.resource_type != "TASK"
                or selected.organization_id != task.organization_id
                or selected.resource_id != task.resource_id
                or selected.version != task.version
                or selected.reference_id == task.reference_id
                or not selected.freshness_required
            ):
                raise ValueError("invalid Risk task scope")
        if task is not None and self.parallel_read is not ParallelRead.RISK:
            raise ValueError("invalid Risk task scope")
        project = self.locked_project
        if project is not None and (
            self.parallel_read is not ParallelRead.PROJECT or self.context_references != (project,)
        ):
            raise ValueError("invalid Work project scope")
        if self.evidence_set_ref is None:
            if len(self.context_references) > 16:
                raise ValueError("too many context references")
        elif (
            self.target_agent_id != AgentId.WORK_INTELLIGENCE
            or self.target_agent_version != "1.7.0"
            or not self.context_references
        ):
            raise ValueError("invalid Work evidence set")
        if self.budget.max_model_attempts > 5 and (
            self.target_agent_id != AgentId.WORK_INTELLIGENCE
            or self.target_agent_version != "1.7.0"
        ):
            raise ValueError("agent model attempt limit exceeded")
        return self

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, name: str) -> str:
        try:
            ZoneInfo(name)
        except (ValueError, ZoneInfoNotFoundError) as error:
            raise ValueError("TIMEZONE_INVALID") from error
        return name


class RequestedHandoff(_StrictFrozenModel):
    target_capability: str = Field(min_length=1, max_length=100)
    objective: str = Field(min_length=1, max_length=4_000)
    typed_input: dict[str, JsonValue]


class ProposedAction(_StrictFrozenModel):
    action_type: str = Field(min_length=1, max_length=100)
    risk: RiskLevel
    requires_human_gate: bool
    reference_id: UUID | None = None


class VerifierResult(_StrictFrozenModel):
    verifier_id: str = Field(min_length=1, max_length=100)
    verifier_version: str = Field(min_length=1, max_length=64)
    passed: bool
    safe_codes: tuple[str, ...] = ()


class InteractionOutcome(StrEnum):
    NEEDS_INPUT = "NEEDS_INPUT"
    DRAFT_READY = "DRAFT_READY"
    RESULT_READY = "RESULT_READY"
    ACTION_REVIEW_REQUIRED = "ACTION_REVIEW_REQUIRED"
    FAILED = "FAILED"


class AgentResult(_StrictFrozenModel):
    schema_version: Literal["1.0"] = "1.0"
    interaction_outcome: InteractionOutcome | None = None
    agent_id: AgentId
    agent_version: str = Field(min_length=1, max_length=64)
    status: AgentRunStatus
    typed_output: dict[str, JsonValue]
    evidence: tuple[ContextReference, ...] = ()
    proposed_actions: tuple[ProposedAction, ...] = ()
    verifier_results: tuple[VerifierResult, ...] = ()
    requested_handoff: RequestedHandoff | None = None
    model_attempts_used: int = Field(default=0, ge=0, le=5)
    iterations_used: int = Field(default=0, ge=0, le=16)
    tool_calls_used: int = Field(default=0, ge=0, le=32)
    stop_reason: str = Field(min_length=1, max_length=100)
    safe_error_code: str | None = Field(default=None, min_length=1, max_length=100)


class AgentHarness(Protocol):
    async def run(self, handoff: AgentHandoff) -> AgentResult: ...


class BudgetStop(_StrictFrozenModel):
    """Internal snapshot of a reservation failure, timeout or settled overage."""

    code: Literal[
        "MODEL_STEPS",
        "MODEL_ATTEMPTS",
        "TOOL_BATCH",
        "TOOL_CALLS",
        "INPUT_TOKENS",
        "OUTPUT_TOKENS",
        "TOTAL_TOKENS",
        "REQUEST_OUTPUT_TOKENS",
        "INVESTIGATION_DEADLINE_MS",
        "SPECIALIST_TIMEOUT_MS",
        "RETRY_ATTEMPTS",
        "LEDGER_ROOT_MODEL_REQUESTS",
        "LEDGER_TOTAL_MODEL_REQUESTS",
        "LEDGER_TOTAL_TOOL_CALLS",
        "LEDGER_HANDOFFS",
        "LEDGER_SEGMENTS",
        "LEDGER_ACTIVE_MILLISECONDS",
        "LEDGER_INTERVAL_MS",
        "MODEL_RESERVATION_DENIED",
        "TOOL_RESERVATION_DENIED",
    ]
    limit: int | None = Field(default=None, ge=0)
    used: int | None = Field(default=None, ge=0)
    requested: int | None = Field(default=None, ge=0)
    step: int | None = Field(default=None, ge=0)
    ledger_scope: Literal["RUN", "CHILD"] | None = None
    estimated_token_charges: int | None = Field(default=None, ge=0)
    charged_input_tokens: int | None = Field(default=None, ge=0)
    charged_output_tokens: int | None = Field(default=None, ge=0)
    model_attempt_limit: int | None = Field(default=None, ge=0)
    tool_call_limit: int | None = Field(default=None, ge=0)

    @computed_field
    @property
    def remaining(self) -> int | None:
        if self.limit is None or self.used is None:
            return None
        return max(0, self.limit - self.used)


class GoalDirectedAgentResult(AgentResult):
    model_attempts_used: int = Field(default=0, ge=0, le=7)

    @model_validator(mode="after")
    def bounded_attempts(self) -> "GoalDirectedAgentResult":
        if self.model_attempts_used > 5 and (
            self.agent_id != AgentId.WORK_INTELLIGENCE or self.agent_version != "1.7.0"
        ):
            raise ValueError("agent model attempt limit exceeded")
        return self

    # For the recorder only. Never part of a handoff, tool payload or replay contract.
    budget_stop: BudgetStop | None = Field(default=None, exclude=True)
    resolved_action: str | None = Field(default=None, min_length=1, max_length=100)


class GoalActionAccessPort(Protocol):
    """Recheck exact authorized references using the current application state."""

    async def verify(self, handoff: AgentHandoffV2) -> None: ...


class SourceTurnTextPort(Protocol):
    """Load the original, authorized user turn referenced by a goal handoff."""

    async def read(self, handoff: AgentHandoffV2) -> str: ...


class ToolExecutionRequest(_StrictFrozenModel):
    locked_project: ContextReference | None = Field(default=None, exclude_if=lambda v: v is None)
    locked_task: ContextReference | None = Field(default=None, exclude_if=lambda v: v is None)
    agent_run_id: UUID
    tool_id: str = Field(min_length=1, max_length=100)
    tool_version: str = Field(min_length=1, max_length=64)
    call_id: str = Field(min_length=1, max_length=128)
    actor: ActorReference
    typed_input: dict[str, JsonValue]
    idempotency_key: str = Field(min_length=1, max_length=255)


class ToolExecutionResult(_StrictFrozenModel):
    status: Literal["SUCCEEDED", "REJECTED", "FAILED"]
    typed_output: dict[str, JsonValue]
    evidence: tuple[ContextReference, ...] = ()
    safe_error_code: str | None = Field(default=None, min_length=1, max_length=100)


class ToolExecutorPort(Protocol):
    async def execute(self, request: ToolExecutionRequest) -> ToolExecutionResult: ...


class PublicEvidenceReference(_StrictFrozenModel):
    evidence_id: str = Field(min_length=1, max_length=128)
    resource_type: str = Field(min_length=1, max_length=100)
    resource_id: UUID
    version: int | None = Field(default=None, ge=1)


class TextResponseBlock(_StrictFrozenModel):
    kind: Literal["text"] = "text"
    text: str = Field(min_length=1, max_length=MAX_ASSISTANT_TEXT)


class ActivityResponseBlock(_StrictFrozenModel):
    kind: Literal["activity"] = "activity"
    label_key: str = Field(min_length=1, max_length=200)
    status: Literal["PENDING", "RUNNING", "COMPLETED", "FAILED"]
    agent_id: AgentId | None = None


class WorkEvidenceResponseBlock(_StrictFrozenModel):
    kind: Literal["work_evidence"] = "work_evidence"
    summary: str = Field(min_length=1, max_length=20_000)
    evidence: tuple[PublicEvidenceReference, ...]


class RetrievalClaim(_StrictFrozenModel):
    text: str = Field(min_length=1, max_length=3000)
    evidence_ids: tuple[UUID, ...] = Field(min_length=1, max_length=8)


class RetrievalSource(_StrictFrozenModel):
    evidence_id: UUID
    title: str = Field(min_length=1, max_length=500)
    canonical_url: PublicURL
    method: Literal["SEARCH_SNIPPET", "PAGE_CONTENT"]
    excerpt: str = Field(min_length=1, max_length=65536)
    published_at: AwareDatetime | None = None
    source_fetched_at: AwareDatetime | None = None


class RetrievalAnswerResponseBlock(_StrictFrozenModel):
    kind: Literal["retrieval_answer"] = "retrieval_answer"
    schema_version: Literal["1.0"] = "1.0"
    context_run_id: UUID
    outcome: Literal[
        "ANSWER_READY",
        "EVIDENCE_READY",
        "PARTIAL",
        "NOT_FOUND",
        "SOURCE_UNAVAILABLE",
        "DOCUMENTS_NOT_READY",
        "REJECTED",
    ]
    claims: tuple[RetrievalClaim, ...] = Field(default=(), max_length=12)
    sources: tuple[RetrievalSource, ...] = Field(default=(), max_length=8)
    limitations: tuple[str, ...] = Field(default=(), max_length=16)
    observed_at: AwareDatetime
    availability: Literal["AVAILABLE", "EXPIRED", "UNAVAILABLE"] = "AVAILABLE"

    @model_validator(mode="after")
    def validate_bindings(self) -> "RetrievalAnswerResponseBlock":
        ids = {source.evidence_id for source in self.sources}
        if len(ids) != len(self.sources) or any(
            not set(claim.evidence_ids).issubset(ids) for claim in self.claims
        ):
            raise ValueError("RETRIEVAL_CITATION_INVALID")
        if any(not 1 <= len(text) <= 500 for text in self.limitations):
            raise ValueError("RETRIEVAL_LIMITATION_INVALID")
        if self.availability != "AVAILABLE":
            if self.claims or self.sources:
                raise ValueError("unavailable evidence must be redacted")
            return self
        if self.outcome == "ANSWER_READY" and not self.claims:
            raise ValueError("answer requires cited claims")
        if self.outcome == "EVIDENCE_READY" and (not self.sources or self.claims):
            raise ValueError("evidence-only requires sources without claims")
        if self.outcome not in {"ANSWER_READY", "PARTIAL"} and self.claims:
            raise ValueError("non-answer cannot carry claims")
        return self


class QuestionResponseBlock(_StrictFrozenModel):
    kind: Literal["question"] = "question"
    question: str = Field(min_length=1, max_length=4_000)
    response_context: dict[str, JsonValue]


class CapabilityUnavailableResponseBlock(_StrictFrozenModel):
    kind: Literal["capability_unavailable"] = "capability_unavailable"
    capability: str = Field(min_length=1, max_length=100)
    message_key: str = Field(min_length=1, max_length=200)


class PlanningRunResponseBlock(_StrictFrozenModel):
    kind: Literal["planning_run"] = "planning_run"
    workflow_run_id: UUID
    status: str = Field(min_length=1, max_length=100)


class PlanningDraftResponseBlock(_StrictFrozenModel):
    kind: Literal["planning_draft"] = "planning_draft"
    workflow_run_id: UUID
    draft_id: UUID
    draft_version: int = Field(ge=1)
    summary: str = Field(min_length=1, max_length=4000)
    state: Literal["DRAFT_AVAILABLE", "CONFLICTED"]
    conflicts: tuple[str, ...] = Field(default=(), max_length=20)


class ProposalResponseBlock(_StrictFrozenModel):
    kind: Literal["proposal"] = "proposal"
    workflow_run_id: UUID
    proposal_id: UUID
    proposal_version: int = Field(ge=1)
    approval_id: UUID | None


class TeamRecommendationResponseBlock(_StrictFrozenModel):
    kind: Literal["team_recommendation"] = "team_recommendation"
    project_id: UUID
    recommendation_id: UUID
    recommendation_version: int = Field(ge=1)
    status: Literal["PROPOSED", "APPROVED", "REJECTED", "STALE"]
    explanation_status: Literal["NOT_REQUESTED", "AVAILABLE", "UNAVAILABLE"]


class TeamDecisionResultResponseBlock(_StrictFrozenModel):
    kind: Literal["team_decision_result"] = "team_decision_result"
    recommendation_id: UUID
    recommendation_version: int = Field(ge=1)
    decision: Literal["APPROVE", "REJECT"]


class AssignmentResultResponseBlock(_StrictFrozenModel):
    kind: Literal["assignment_result"] = "assignment_result"
    task_id: UUID
    task_version: int = Field(ge=1)
    membership_id: UUID
    warning_codes: tuple[str, ...] = ()


class DailySummaryResponseBlock(_StrictFrozenModel):
    kind: Literal["daily_summary"] = "daily_summary"
    project_id: UUID
    draft_id: UUID | None = None
    expected_version: int = Field(ge=0)
    operation: Literal["CONFIGURE", "PAUSE", "RESUME"]
    needs_manager_confirmation: Literal[True] = True


class DailyUpdateResponseBlock(_StrictFrozenModel):
    kind: Literal["daily_update"] = "daily_update"
    draft_id: UUID
    draft_version: int = Field(ge=1)
    task_id: UUID
    task_version: int = Field(ge=1)
    assessment_id: UUID | None = None
    needs_owner_confirmation: Literal[True] = True


class RiskResponseBlock(_StrictFrozenModel):
    kind: Literal["risk"] = "risk"
    task_id: UUID
    fingerprint: str
    content: dict[str, JsonValue]


class ReportMetricSummary(_StrictFrozenModel):
    key: str = Field(max_length=256)
    value: str | None
    unit: str = Field(max_length=32)
    state: Literal["KNOWN", "PARTIAL", "UNKNOWN", "STALE", "NOT_APPLICABLE"]
    time_basis: str = Field(max_length=64)


class ReportSourceSummary(_StrictFrozenModel):
    resource_type: str = Field(max_length=100)
    resource_id: UUID
    version: int = Field(ge=1)


class ReportResponseBlock(_StrictFrozenModel):
    context_run_id: UUID
    kind: Literal["report"] = "report"
    project_id: UUID
    project_label: str = Field(max_length=200)
    report_id: UUID
    report_version_id: UUID
    snapshot_id: UUID
    snapshot_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    period_start: str = Field(max_length=10)
    period_end: str = Field(max_length=10)
    timezone: str = Field(max_length=100)
    report_kind: Literal["DAILY", "WEEKLY"]
    captured_at: datetime
    generation_state: str = Field(max_length=32)
    metrics: tuple[ReportMetricSummary, ...] = Field(max_length=6)
    sources: tuple[ReportSourceSummary, ...] = Field(max_length=8)
    limitations: tuple[str, ...] = Field(max_length=10)
    href: str = Field(
        pattern=r"^/\?project=[0-9a-f-]{36}&report=[0-9a-f-]{36}&version=[0-9a-f-]{36}$"
    )
    needs_manager_review: Literal[True] = True


class ProjectStatusResponseBlock(_StrictFrozenModel):
    kind: Literal["project_status"] = "project_status"
    project_id: UUID
    project_label: str = Field(max_length=200)
    context_run_id: UUID
    snapshot_id: UUID
    snapshot_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    period_start: str = Field(max_length=10)
    period_end: str = Field(max_length=10)
    timezone: str = Field(max_length=100)
    report_kind: Literal["DAILY", "WEEKLY"]
    captured_at: datetime
    metrics: tuple[ReportMetricSummary, ...] = Field(max_length=6)
    sources: tuple[ReportSourceSummary, ...] = Field(max_length=8)
    limitations: tuple[str, ...] = Field(max_length=10)
    analysis: tuple[str, ...] = Field(default=(), max_length=3)
    analysis_state: Literal["VERIFIED", "UNAVAILABLE"] = "UNAVAILABLE"


class SafeErrorResponseBlock(_StrictFrozenModel):
    kind: Literal["safe_error"] = "safe_error"
    code: str = Field(min_length=1, max_length=100)
    message_key: str = Field(min_length=1, max_length=200)
    manual_fallback: str | None = Field(
        default=None,
        min_length=1,
        max_length=100,
        exclude_if=lambda value: value is None,
    )


type ResponseBlock = Annotated[
    TextResponseBlock
    | ActivityResponseBlock
    | WorkEvidenceResponseBlock
    | RetrievalAnswerResponseBlock
    | QuestionResponseBlock
    | CapabilityUnavailableResponseBlock
    | PlanningRunResponseBlock
    | PlanningDraftResponseBlock
    | ProposalResponseBlock
    | TeamRecommendationResponseBlock
    | TeamDecisionResultResponseBlock
    | AssignmentResultResponseBlock
    | DailySummaryResponseBlock
    | DailyUpdateResponseBlock
    | RiskResponseBlock
    | ReportResponseBlock
    | ProjectStatusResponseBlock
    | SafeErrorResponseBlock,
    Field(discriminator="kind"),
]
