"""Typed Planning Specialist Agent contracts."""

import re
from datetime import date
from enum import StrEnum
from typing import Literal, Protocol, runtime_checkable
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

from work_management_ai.agents.retrieve.contracts import GroundedSummary, ShortText, SourceBinding
from work_management_ai.agents.risk.contracts import RiskReplanRequest
from work_management_ai.runtime.contracts import (
    AgentHandoffV2,
    ContextReference,
    JsonValue,
    RequestedHandoff,
)
from work_management_ai.runtime.specialist_retrieval import (
    PLANNING_RESEARCH_MANIFESTS,
    PlanningResearchEvidence,
    RetrieveEvidenceRequest,
)
from work_management_ai.schemas.adaptive_planning import PlanningDraftV2
from work_management_ai.schemas.progressive_planning import DraftBinding
from work_management_ai.tools.planning.exploration import ExplorationScope
from work_management_ai.tools.planning.simulation import SimulationInput
from work_management_ai.workflows.planning.adaptive_materialization import (
    PlanningReviewV1,
    SharedPlanOutline,
)
from work_management_ai.workflows.planning.adaptive_patch import DraftScopeSelection


class _StrictFrozenModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class PlanningOperation(StrEnum):
    CREATE = "CREATE"
    RESUME_INPUT = "RESUME_INPUT"
    REVISE = "REVISE"
    EXPLAIN = "EXPLAIN"
    UPDATE_DRAFT = "UPDATE_DRAFT"
    PREPARE_ACTION = "PREPARE_ACTION"


class PlanningGoalChoice(_StrictFrozenModel):
    operation: PlanningOperation | None
    anchor_date: date | None = None


class PlanningAgentInput(_StrictFrozenModel):
    retrieval_context_refs: tuple[SourceBinding, ...] = Field(default=(), max_length=8)
    progressive: bool = False
    operation: PlanningOperation
    locale: Literal["vi", "en"]
    brief: str = Field(min_length=1, max_length=8_000)
    workflow_run_id: UUID | None = None
    proposal_id: UUID | None = None
    expected_proposal_version: int | None = Field(default=None, ge=1)
    manager_instruction: str | None = Field(default=None, max_length=8_000)
    risk_context: RiskReplanRequest | None = None
    draft_id: UUID | None = None
    expected_draft_version: int | None = Field(default=None, ge=1)
    anchor_date: date | None = None

    @model_validator(mode="after")
    def operation_references_are_complete(self) -> "PlanningAgentInput":
        if self.risk_context is not None:
            if (
                self.operation is not PlanningOperation.REVISE
                or not self.manager_instruction
                or self.risk_context.risk_assessment_id is None
            ):
                raise ValueError(
                    "risk revision requires a verified assessment and Manager instruction"
                )
            if self.workflow_run_id is not None or self.proposal_id is not None:
                raise ValueError("risk revision cannot select an unrelated proposal")
            return self
        if self.operation is PlanningOperation.CREATE:
            return self
        if self.workflow_run_id is None:
            raise ValueError("existing workflow run is required")
        if self.operation in {PlanningOperation.UPDATE_DRAFT, PlanningOperation.PREPARE_ACTION}:
            if self.draft_id is None or self.expected_draft_version is None:
                raise ValueError("exact draft binding is required")
            if self.operation is PlanningOperation.UPDATE_DRAFT and not self.manager_instruction:
                raise ValueError("draft instruction is required")
            if self.operation is PlanningOperation.PREPARE_ACTION and self.anchor_date is None:
                raise ValueError("anchor date is required")
        if self.operation is PlanningOperation.RESUME_INPUT and not self.manager_instruction:
            raise ValueError("manager input is required")
        if self.operation is PlanningOperation.REVISE and (
            self.proposal_id is None
            or self.expected_proposal_version is None
            or not self.manager_instruction
        ):
            raise ValueError("exact proposal version and revision instruction are required")
        if self.operation is PlanningOperation.EXPLAIN and self.proposal_id is None:
            raise ValueError("proposal reference is required")
        return self


class PlanningAgentOutput(_StrictFrozenModel):
    operation: PlanningOperation
    workflow_run_id: UUID
    workflow_status: str = Field(min_length=1, max_length=100)
    proposal_id: UUID | None
    proposal_version: int | None = Field(default=None, ge=1)
    approval_id: UUID | None
    awaiting: Literal["NONE", "MANAGER_INPUT", "MANAGER_DECISION"]
    public_summary: str = Field(min_length=1, max_length=20_000)
    question: str | None = Field(default=None, min_length=1, max_length=4_000)
    draft_id: UUID | None = None
    draft_version: int | None = Field(default=None, ge=1)


class PlanningStepPlan(_StrictFrozenModel):
    skill_reference: Literal["create_project_plan", "revise_project_plan"]
    tool_id: Literal["planning.manage_run"] | None
    tool_input: dict[str, JsonValue]
    requested_handoff: RequestedHandoff | None

    @field_validator("skill_reference", mode="before")
    @classmethod
    def accept_recorded_skill_reference(cls, value: object) -> object:
        if isinstance(value, str) and value in ("create_project_plan@1", "revise_project_plan@1"):
            return value.partition("@")[0]
        return value

    @model_validator(mode="after")
    def require_tool_or_handoff(self) -> "PlanningStepPlan":
        if (self.tool_id is None) == (self.requested_handoff is None):
            raise ValueError("exactly one tool or requested handoff is required")
        return self


ADAPTIVE_PLANNING_AGENT_VERSION = "2.0.0"
LEGACY_ADAPTIVE_SKILLED_PLANNING_AGENT_VERSION = "2.1.0"
ADAPTIVE_SKILLED_PLANNING_AGENT_VERSION = "2.2.0"
LOCAL_SIMULATION_VERSION = "2.8.1"
ADAPTIVE_PLANNING_MANIFESTS = {
    "2.6.1": "agent.adaptive-skills.v6-local.yaml",
    "2.7.1": "agent.adaptive-skills.v7-local.yaml",
    LOCAL_SIMULATION_VERSION: "agent.adaptive-skills.v8-local.yaml",
    ADAPTIVE_PLANNING_AGENT_VERSION: "agent.adaptive.yaml",
    LEGACY_ADAPTIVE_SKILLED_PLANNING_AGENT_VERSION: "agent.adaptive-skills.yaml",
    ADAPTIVE_SKILLED_PLANNING_AGENT_VERSION: "agent.adaptive-skills.v2.yaml",
    **PLANNING_RESEARCH_MANIFESTS,
}

type AdaptivePlanningOperation = Literal[
    PlanningOperation.CREATE,
    PlanningOperation.RESUME_INPUT,
    PlanningOperation.UPDATE_DRAFT,
    PlanningOperation.REVISE,
    PlanningOperation.EXPLAIN,
]

_PLANNING_TARGET_TYPES = {
    "draft": "draft",
    "planning_draft": "draft",
    "proposal": "proposal",
    "planning_proposal": "proposal",
    "workflow_run": "workflow_run",
    "planning_workflow_run": "workflow_run",
}
ADAPTIVE_PLANNING_TARGET_KINDS: dict[AdaptivePlanningOperation, frozenset[str]] = {
    PlanningOperation.CREATE: frozenset(),
    PlanningOperation.RESUME_INPUT: frozenset({"draft", "workflow_run"}),
    PlanningOperation.UPDATE_DRAFT: frozenset({"draft"}),
    PlanningOperation.REVISE: frozenset({"proposal"}),
    PlanningOperation.EXPLAIN: frozenset({"draft", "proposal"}),
}


def planning_target_kind(reference: ContextReference) -> str | None:
    return _PLANNING_TARGET_TYPES.get(reference.resource_type.casefold())


class AdaptivePlanningIntent(_StrictFrozenModel):
    """Model interpretation of the verified turn with no authority fields."""

    operation: AdaptivePlanningOperation | None
    target_version: int | None = Field(default=None, ge=1, strict=True)


class AdaptivePlanningAssessmentIntent(AdaptivePlanningIntent):
    assess: bool = False


class AdaptivePlanningResearchIntent(AdaptivePlanningAssessmentIntent):
    retrieve_evidence: RetrieveEvidenceRequest | None = None


class PlanningProjectRequest(_StrictFrozenModel):
    project_reference_id: UUID | None = None
    project_name: str | None = Field(default=None, min_length=1, max_length=160)
    include_team: bool = False
    week_of: date | None = None

    @model_validator(mode="after")
    def check_selector(self) -> "PlanningProjectRequest":
        if (
            (self.project_reference_id is not None and self.project_name is not None)
            or (self.project_name is not None and not self.project_name.strip())
            or (self.week_of is not None and not self.include_team)
        ):
            raise ValueError("PLANNING_PROJECT_SELECTOR_INVALID")
        return self


class PlanningProjectBinding(_StrictFrozenModel):
    project_id: UUID
    include_team: bool
    week_of: date


class PlanningTeamFacts(_StrictFrozenModel):
    active_members: int
    sampled_members: int
    observed_skills: tuple[str, ...]
    week_start: date | None = None
    capacity_members: int = 0
    effective_hours: int | None = None
    allocated_hours: int | None = None
    residual_hours: int | None = None


class PlanningProjectFacts(_StrictFrozenModel):
    project_id: UUID
    name: str
    description: str | None
    version: int
    observed_at: AwareDatetime
    team: PlanningTeamFacts | None = None
    limitations: tuple[str, ...] = ()


class AdaptivePlanningContextIntent(AdaptivePlanningIntent):
    read_project_context: PlanningProjectRequest | None = None


class AdaptivePlanningContextAssessmentIntent(
    AdaptivePlanningContextIntent, AdaptivePlanningAssessmentIntent
):
    pass


class AdaptivePlanningContextResearchIntent(
    AdaptivePlanningContextIntent, AdaptivePlanningResearchIntent
):
    pass


class SimulationIntent(AdaptivePlanningContextAssessmentIntent):
    simulate_week_moves: SimulationInput | None = None

    @model_validator(mode="after")
    def standalone_read(self) -> "SimulationIntent":
        if self.simulate_week_moves is not None and (
            self.operation is not None
            or self.assess
            or self.target_version is not None
            or self.read_project_context is not None
            or getattr(self, "retrieve_evidence", None) is not None
        ):
            raise ValueError("SIMULATION_MUST_BE_STANDALONE")
        return self


class SimulationResearchIntent(SimulationIntent, AdaptivePlanningResearchIntent):
    pass


class ExplorationIntent(SimulationIntent):
    explore_week_moves: ExplorationScope | None = None

    @model_validator(mode="after")
    def standalone_exploration(self) -> "ExplorationIntent":
        if self.explore_week_moves is not None and (
            self.simulate_week_moves is not None
            or self.operation is not None
            or self.assess
            or self.target_version is not None
            or self.read_project_context is not None
            or getattr(self, "retrieve_evidence", None) is not None
        ):
            raise ValueError("EXPLORATION_MUST_BE_STANDALONE")
        return self


class ExplorationResearchIntent(ExplorationIntent, AdaptivePlanningResearchIntent):
    pass


class WeekReviewIntent(ExplorationIntent):
    request_week_move_review: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def requires_comparison(self) -> "WeekReviewIntent":
        if self.request_week_move_review and not (
            self.simulate_week_moves or self.explore_week_moves
        ):
            raise ValueError("WEEK_MOVE_REQUIRES_SIMULATION")
        return self


class WeekReviewResearchIntent(WeekReviewIntent, AdaptivePlanningResearchIntent):
    pass


class AdaptivePlanningResearchFollowup(_StrictFrozenModel):
    summary: GroundedSummary | None = None
    question: ShortText | None = None

    @model_validator(mode="after")
    def require_summary_or_question(self) -> "AdaptivePlanningResearchFollowup":
        if self.summary is None and self.question is None:
            raise ValueError("PLANNING_RESEARCH_CONTINUATION_REQUIRED")
        return self


class AdaptivePlanningAssessment(_StrictFrozenModel):
    summary: str = Field(min_length=1, max_length=4000)


class AdaptiveChatEditDecision(_StrictFrozenModel):
    scope: DraftScopeSelection | None = None
    question: ShortText | None = None

    @model_validator(mode="after")
    def one_outcome(self) -> "AdaptiveChatEditDecision":
        if (self.scope is None) == (self.question is None):
            raise ValueError("PLANNING_EDIT_SCOPE_REQUIRED")
        return self


class AdaptivePlanningGoal(_StrictFrozenModel):
    """Planning intent with source text and an exact runtime-bound target."""

    operation: AdaptivePlanningOperation
    source_text: str = Field(min_length=1, max_length=8_000)
    target: ContextReference | None = None
    assess: bool = False
    public_research: PlanningResearchEvidence | None = None
    edit_scope: DraftScopeSelection | None = None
    project_context: PlanningProjectRequest | None = None

    @model_validator(mode="after")
    def validate_target(self) -> "AdaptivePlanningGoal":
        if not self.source_text.strip():
            raise ValueError("PLANNING_SOURCE_TURN_EMPTY")
        if self.assess and self.operation is not PlanningOperation.EXPLAIN:
            raise ValueError("PLANNING_ASSESSMENT_REQUIRES_READ")
        if self.public_research is not None and self.operation is not PlanningOperation.CREATE:
            raise ValueError("PLANNING_RESEARCH_REQUIRES_CREATE")
        if self.edit_scope is not None and self.operation not in {
            PlanningOperation.UPDATE_DRAFT,
            PlanningOperation.REVISE,
        }:
            raise ValueError("PLANNING_EDIT_SCOPE_UNEXPECTED")
        if self.operation is PlanningOperation.CREATE:
            if self.target is not None:
                raise ValueError("PLANNING_TARGET_UNEXPECTED")
        elif (
            self.target is None
            or self.target.version is None
            or planning_target_kind(self.target)
            not in ADAPTIVE_PLANNING_TARGET_KINDS[self.operation]
        ):
            raise ValueError("PLANNING_TARGET_INVALID")
        return self


class AdaptivePlanningReceipt(_StrictFrozenModel):
    output: PlanningAgentOutput | None = None
    evidence: tuple[ContextReference, ...] = Field(default=(), max_length=16)
    assessment_outline: SharedPlanOutline | None = None
    assessment_brief: str | None = None
    project_facts: PlanningProjectFacts | None = None
    project_context_unavailable: bool = False
    prepared_review: PlanningReviewV1 | None = None
    historical: bool = False
    remaining_item_ids: tuple[UUID, ...] = ()
    question: str | None = Field(default=None, min_length=1, max_length=4_000)

    @model_validator(mode="after")
    def output_or_question(self) -> "AdaptivePlanningReceipt":
        if (self.output is None) == (self.question is None):
            raise ValueError("PLANNING_RECEIPT_OUTPUT_OR_QUESTION_REQUIRED")
        if self.question is not None and (not self.question.strip() or self.evidence):
            raise ValueError("PLANNING_QUESTION_INVALID")
        return self


class AdaptivePlanningError(ValueError):
    """Application rejection with a public safe code."""

    def __init__(self, code: str) -> None:
        self.code = (
            code if re.fullmatch(r"[A-Z][A-Z0-9_]{0,99}", code) else "PLANNING_GOAL_UNAVAILABLE"
        )
        super().__init__(self.code)


class AdaptivePlanningPort(Protocol):
    """Resolve accepted card intent, read exact snapshots, and enqueue draft work.

    Each call uses the handoff's actor and source turn. The application rechecks
    permissions and bindings at the point of use and owns write idempotency.
    """

    async def bound_goal(self, handoff: AgentHandoffV2) -> AdaptivePlanningGoal | None: ...

    async def explain(
        self, handoff: AgentHandoffV2, goal: AdaptivePlanningGoal
    ) -> AdaptivePlanningReceipt: ...

    async def execute(
        self, handoff: AgentHandoffV2, goal: AdaptivePlanningGoal
    ) -> AdaptivePlanningReceipt: ...


@runtime_checkable
class AdaptivePlanningEditPort(Protocol):
    async def edit_target(
        self, handoff: AgentHandoffV2, goal: AdaptivePlanningGoal
    ) -> tuple[DraftBinding, PlanningDraftV2]: ...


@runtime_checkable
class AdaptivePlanningProjectPort(Protocol):
    def can_read_project_context(self) -> bool: ...
