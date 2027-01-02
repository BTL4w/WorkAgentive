"""Strict model-facing input/output contracts for candidate Specialist delegation."""

from datetime import date
from typing import Any, Literal, Self
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticCustomError

from work_management_ai.runtime.contracts import (
    AgentId,
    AgentRunStatus,
    CompletionTitles,
    ContextReference,
    InteractionOutcome,
    JsonValue,
    ProposedAction,
    RequestedHandoff,
)
from work_management_ai.schemas.task_layout import TaskLayout
from work_management_ai.schemas.workload_layout import WorkloadLayout


class _StrictContract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


def _iso_date(value: str | None) -> str | None:
    if value is None:
        return None
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("DATE_ISO_INVALID") from exc
    if parsed.isoformat() != value:
        raise ValueError("DATE_ISO_INVALID")
    return value


def _iana_timezone(value: str) -> str:
    try:
        ZoneInfo(value)
    except ZoneInfoNotFoundError as exc:
        raise ValueError("TIMEZONE_INVALID") from exc
    return value


# --- Capability-specific typed business inputs (no server authority fields) ---------------


class WorkQuestionDelegationInput(_StrictContract):
    capability: Literal["work.answer_question"] = Field(
        description="Capability discriminator for answering grounded work questions."
    )
    question: str = Field(
        min_length=1,
        max_length=2000,
        description="The user's work question to answer from authorized Projects and Tasks.",
    )

    locale: Literal["vi", "en"] = Field(default="vi", description="Language of the result.")


class WorkReadProjectDelegationInput(_StrictContract):
    capability: Literal["work.read_project"] = Field(
        description="Capability discriminator for reading a detailed authorized Project view."
    )
    project_reference: str = Field(
        min_length=1,
        max_length=200,
        description="Resolved Project UUID or exact search reference.",
    )

    locale: Literal["vi", "en"] = Field(default="vi", description="Language of the result.")


class PlanningCreateDelegationInput(_StrictContract):
    capability: Literal["planning.create"] = Field(
        description="Capability discriminator for creating a new Project plan draft or proposal."
    )
    goal: str = Field(
        min_length=1,
        max_length=2000,
        description="Business goal and scope for the new Project plan.",
    )
    anchor_start_date: str | None = Field(
        default=None,
        description="Optional ISO start date (YYYY-MM-DD) stated by the user.",
    )
    anchor_end_date: str | None = Field(
        default=None,
        description="Optional ISO target end date (YYYY-MM-DD) stated by the user.",
    )
    duration_days: int | None = Field(
        default=None,
        ge=1,
        le=3650,
        strict=True,
        description="Optional requested duration in days when explicitly supplied by the user.",
    )
    locale: Literal["vi", "en"] = Field(
        default="vi",
        description="Output language locale for the planning draft or clarification.",
    )

    @field_validator("anchor_start_date", "anchor_end_date")
    @classmethod
    def valid_dates(cls, value: str | None) -> str | None:
        return _iso_date(value)

    @model_validator(mode="after")
    def valid_date_order(self) -> Self:
        if (
            self.anchor_start_date is not None
            and self.anchor_end_date is not None
            and self.anchor_start_date > self.anchor_end_date
        ):
            raise ValueError("PLANNING_ANCHOR_DATE_RANGE_INVALID")
        return self


class PlanningResumeDelegationInput(_StrictContract):
    capability: Literal["planning.resume"] = Field(
        description="Capability discriminator for continuing an active Planning workflow."
    )
    workflow_run_id: UUID = Field(
        description="Identifier of the existing Planning workflow run to continue."
    )
    message: str = Field(
        min_length=1,
        max_length=2000,
        description="New user clarification or adjustment for the active Planning workflow.",
    )
    locale: Literal["vi", "en"] = Field(
        default="vi",
        description="Output language locale for the planning response.",
    )


class PlanningReviseDelegationInput(_StrictContract):
    capability: Literal["planning.revise"] = Field(
        description="Capability discriminator for revising one exact Planning proposal version."
    )
    proposal_id: UUID = Field(description="Identifier of the immutable Planning proposal.")
    expected_version: int = Field(
        ge=1,
        strict=True,
        description="Exact current version of the Planning proposal to revise.",
    )
    instruction: str = Field(
        min_length=1,
        max_length=2000,
        description="Requested changes to apply in the new proposal revision.",
    )
    locale: Literal["vi", "en"] = Field(
        default="vi",
        description="Output language locale for the revised proposal.",
    )


class PlanningExplainDelegationInput(_StrictContract):
    capability: Literal["planning.explain"] = Field(
        description="Capability discriminator for explaining an existing Planning draft or run."
    )
    workflow_run_id: UUID | None = Field(
        default=None,
        description="Optional Planning workflow run identifier to explain.",
    )
    draft_id: UUID | None = Field(
        default=None,
        description="Optional Planning draft identifier to explain.",
    )
    locale: Literal["vi", "en"] = Field(
        default="vi",
        description="Output language locale for the explanation.",
    )


class AssignmentAnalyzeWorkloadDelegationInput(_StrictContract):
    capability: Literal["assignment.analyze_workload"] = Field(
        description="Capability discriminator for deterministic Project workload analysis."
    )
    project_reference: str = Field(
        min_length=1,
        max_length=200,
        description="Resolved Project UUID or verified reference whose workload is analyzed.",
    )

    locale: Literal["vi", "en"] = Field(default="vi", description="Language of the result.")


class AssignmentRecommendTeamDelegationInput(_StrictContract):
    capability: Literal["assignment.recommend_team"] = Field(
        description="Capability discriminator for creating a Project Team recommendation proposal."
    )
    project_reference: str = Field(
        min_length=1,
        max_length=200,
        description="Resolved Project UUID or verified reference for team staffing.",
    )
    instruction: str | None = Field(
        default=None,
        max_length=1000,
        description="Optional staffing preference or constraint stated by the Manager.",
    )


class AssignmentReviseTeamDelegationInput(_StrictContract):
    capability: Literal["assignment.revise_team"] = Field(
        description="Capability discriminator for revising an existing Team recommendation."
    )
    project_reference: str = Field(
        min_length=1,
        max_length=200,
        description="Resolved Project UUID or verified reference for the recommendation.",
    )
    recommendation_id: UUID = Field(
        description="Identifier of the existing Team recommendation to revise."
    )
    expected_version: int = Field(
        ge=1,
        strict=True,
        description="Exact current version of the Team recommendation.",
    )
    instruction: str = Field(
        min_length=1,
        max_length=1000,
        description="Requested staffing changes for the new recommendation revision.",
    )


class AssignmentExplicitTaskDelegationInput(_StrictContract):
    capability: Literal["assignment.assign_task_explicitly"] = Field(
        description="Capability discriminator for an explicit Manager task assignment command."
    )
    task_id: UUID = Field(description="Exact Task UUID to assign.")
    assignee_membership_id: UUID = Field(
        description="Exact organization membership UUID of the target assignee."
    )
    expected_task_version: int = Field(
        ge=1,
        strict=True,
        description="Exact current version of the Task for optimistic concurrency.",
    )


class DailyUpdatePrepareDelegationInput(_StrictContract):
    capability: Literal["daily_update.prepare"] = Field(
        description="Capability discriminator for extracting an owner-reviewed Daily Update draft."
    )
    task_reference: UUID = Field(description="Exact UUID of the owner-visible Task.")
    task_version: int = Field(
        ge=1, strict=True, description="Exact version of the owner-visible Task."
    )
    locale: Literal["vi", "en"] = Field(default="vi", description="Language of the result.")
    update_text: str = Field(
        min_length=1,
        max_length=4000,
        description="Raw progress report supplied by the Task owner.",
    )
    draft_id: UUID | None = Field(
        default=None,
        description="Optional existing Daily Update draft UUID when revising a draft.",
    )
    draft_version: int | None = Field(
        default=None,
        ge=1,
        strict=True,
        description="Exact current version of the draft when draft_id is provided.",
    )


class RiskExplainDelegationInput(_StrictContract):
    capability: Literal["risk.explain"] = Field(
        description="Capability discriminator for explaining persisted verified Task risk."
    )
    task_reference: str = Field(
        min_length=1,
        max_length=200,
        description="Task UUID or title reference whose persisted risk should be explained.",
    )
    expected_fingerprint: str | None = Field(
        default=None,
        min_length=1,
        max_length=128,
        description="Optional verified risk context fingerprint when already observed.",
    )

    locale: Literal["vi", "en"] = Field(default="vi", description="Language of the result.")


class ReportingPrepareDelegationInput(_StrictContract):
    capability: Literal["reporting.prepare_report"] = Field(
        description="Capability discriminator for preparing a grounded management report."
    )
    project_reference: str = Field(
        min_length=1,
        max_length=200,
        description="Resolved Project UUID or verified search reference to report on.",
    )
    report_kind: Literal["weekly_status", "executive_summary", "project_status"] = Field(
        default="weekly_status",
        description="Kind of management report requested by the Manager.",
    )
    period_start: str | None = Field(
        default=None,
        description="Optional inclusive ISO start date (YYYY-MM-DD) for the reporting window.",
    )
    period_end: str | None = Field(
        default=None,
        description="Optional inclusive ISO end date (YYYY-MM-DD) for the reporting window.",
    )
    timezone: str = Field(
        default="UTC",
        min_length=1,
        max_length=64,
        description="Valid IANA timezone name (e.g. Asia/Ho_Chi_Minh, UTC) for the report window.",
    )
    locale: Literal["vi", "en"] = Field(
        default="vi",
        description="Output language locale for the management report.",
    )

    @field_validator("period_start", "period_end")
    @classmethod
    def valid_dates(cls, value: str | None) -> str | None:
        return _iso_date(value)

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value: str) -> str:
        return _iana_timezone(value)

    @model_validator(mode="after")
    def valid_period_order(self) -> Self:
        if (
            self.period_start is not None
            and self.period_end is not None
            and self.period_start > self.period_end
        ):
            raise ValueError("REPORTING_PERIOD_RANGE_INVALID")
        return self


class ReportingExplainSnapshotDelegationInput(_StrictContract):
    capability: Literal["reporting.explain_snapshot"] = Field(
        description="Capability discriminator for explaining an immutable verified report snapshot."
    )
    snapshot_id: UUID = Field(description="Exact immutable report snapshot UUID.")
    question: str = Field(
        min_length=1,
        max_length=2000,
        description="Specific question about metrics or status in the verified snapshot.",
    )
    locale: Literal["vi", "en"] = Field(
        default="vi",
        description="Output language locale for the explanation.",
    )


class RetrieveWebDelegationInput(_StrictContract):
    capability: Literal["retrieval.search_web", "retrieval.summarize_web"] = Field(
        description="Capability discriminator for read-only public web search or summarization."
    )
    query: str = Field(
        min_length=1,
        max_length=1000,
        description="Public web research query requested by the user.",
    )
    locale: Literal["vi", "en"] = Field(
        default="vi",
        description="Output language locale for the grounded web summary.",
    )


type DelegationBranchInput = (
    WorkQuestionDelegationInput
    | WorkReadProjectDelegationInput
    | PlanningCreateDelegationInput
    | PlanningResumeDelegationInput
    | PlanningReviseDelegationInput
    | PlanningExplainDelegationInput
    | AssignmentAnalyzeWorkloadDelegationInput
    | AssignmentRecommendTeamDelegationInput
    | AssignmentReviseTeamDelegationInput
    | AssignmentExplicitTaskDelegationInput
    | DailyUpdatePrepareDelegationInput
    | RiskExplainDelegationInput
    | ReportingPrepareDelegationInput
    | ReportingExplainSnapshotDelegationInput
    | RetrieveWebDelegationInput
)

AGENT_CAPABILITY_PAIRS: frozenset[tuple[AgentId, str]] = frozenset(
    {
        (AgentId.WORK_INTELLIGENCE, "work.answer_question"),
        (AgentId.WORK_INTELLIGENCE, "work.read_project"),
        (AgentId.PLANNING, "planning.create"),
        (AgentId.PLANNING, "planning.resume"),
        (AgentId.PLANNING, "planning.revise"),
        (AgentId.PLANNING, "planning.explain"),
        (AgentId.ASSIGNMENT, "assignment.analyze_workload"),
        (AgentId.ASSIGNMENT, "assignment.recommend_team"),
        (AgentId.ASSIGNMENT, "assignment.revise_team"),
        (AgentId.ASSIGNMENT, "assignment.assign_task_explicitly"),
        (AgentId.DAILY_UPDATE, "daily_update.prepare"),
        (AgentId.RISK, "risk.explain"),
        (AgentId.REPORTING, "reporting.prepare_report"),
        (AgentId.REPORTING, "reporting.explain_snapshot"),
        (AgentId.RETRIEVE, "retrieval.search_web"),
        (AgentId.RETRIEVE, "retrieval.summarize_web"),
    }
)


class DelegateAgentInput(_StrictContract):
    agent_id: AgentId = Field(
        description="Activated target Specialist agent identifier; never orchestrator."
    )
    capability: str = Field(
        min_length=1,
        max_length=100,
        description="Exact active capability boundary owned by the target Specialist.",
    )
    objective: str = Field(
        min_length=1,
        max_length=4000,
        description="Clear goal for the Specialist to accomplish within the user's request.",
    )
    context_ref_ids: tuple[UUID, ...] = Field(
        default=(),
        max_length=16,
        description=(
            "Authorized ContextRef UUIDs from prior exploration reads; never grants rights."
        ),
    )
    constraints: tuple[str, ...] = Field(
        default=(),
        max_length=16,
        description=(
            "Task constraints for the Specialist; cannot relax permissions or approval gates."
        ),
    )
    expected_result: str = Field(
        min_length=1,
        max_length=500,
        description="Short description of the outcome expected back from the Specialist.",
    )
    input: DelegationBranchInput = Field(
        description=(
            "Capability-specific typed business parameters matching the selected capability."
        ),
    )

    @field_validator("objective", "expected_result")
    @classmethod
    def non_blank_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("DELEGATION_TEXT_EMPTY")
        return value

    @field_validator("constraints")
    @classmethod
    def valid_constraints(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        if any(not item.strip() or len(item) > 500 for item in values):
            raise ValueError("DELEGATION_CONSTRAINT_INVALID")
        return values

    @field_validator("context_ref_ids")
    @classmethod
    def unique_context_refs(cls, values: tuple[UUID, ...]) -> tuple[UUID, ...]:
        if len(set(values)) != len(values):
            raise ValueError("DELEGATION_DUPLICATE_CONTEXT_REF")
        return values

    @model_validator(mode="after")
    def valid_target_and_branch(self) -> Self:
        if self.agent_id is AgentId.ORCHESTRATOR:
            raise ValueError("DELEGATION_SELF_FORBIDDEN")
        if self.input.capability != self.capability:
            raise ValueError("DELEGATION_CAPABILITY_MISMATCH")
        if (self.agent_id, self.capability) not in AGENT_CAPABILITY_PAIRS:
            raise ValueError("DELEGATION_CAPABILITY_MISMATCH")
        return self


def _omit_field_labels(schema: dict[str, Any]) -> None:
    # Generated title labels repeat the keys and consume the request byte budget.
    for field in schema["properties"].values():
        field.pop("title", None)


class WorkAnswerRequest(_StrictContract):
    """Requested outputs only. No read authority."""

    model_config = ConfigDict(json_schema_extra=_omit_field_labels)

    project_completion_only: StrictBool = Field(
        default=False,
        exclude_if=lambda value: not value,
        description=(
            "Project-wide completion count, optionally with completion dates or "
            "named task statuses. Exclude filters, forecasts and mixed requests."
        ),
    )
    completion_task_title: str | None = Field(
        default=None,
        min_length=1,
        max_length=200,
        exclude_if=lambda value: value is None,
        description=(
            "Copy one full task title for status/date within project_completion_only, "
            "else null. Display preference only."
        ),
    )
    completion_task_titles: CompletionTitles | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description=(
            "For multiple tasks in a completion count, copy full titles in order. "
            "Leave completion_task_title null."
        ),
    )
    assignment_status: StrictBool = Field(description="Whether any tasks are unassigned.")
    risk_scores: StrictBool = Field(description="Stored risk scores for all listed tasks.")
    delay_cause: StrictBool = Field(description="Which task will certainly delay the project.")
    finish_date: StrictBool = Field(description="An exact project completion date.")
    dependency_paths: StrictBool = Field(description="Explicit dependency or route analysis.")
    user_assumptions: StrictBool = Field(description="User-supplied scheduling assumptions.")
    other_requested: StrictBool = Field(description="Any further requested facts or analysis.")

    @field_validator("completion_task_title")
    @classmethod
    def validate_title(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("EMPTY_TASK_TITLE")
        return value

    @model_validator(mode="after")
    def check_titles(self) -> Self:
        if self.completion_task_titles:
            if self.completion_task_title is not None:
                raise ValueError("CONFLICTING_TASK_TITLES")
            if any(not value.strip() for value in self.completion_task_titles):
                raise ValueError("EMPTY_TASK_TITLE")
        return self

    @property
    def completion_lookup(self) -> bool:
        return self.project_completion_only and not any(
            (
                self.assignment_status,
                self.risk_scores,
                self.delay_cause,
                self.finish_date,
                self.dependency_paths,
                self.user_assumptions,
                self.other_requested,
            )
        )


class DelegateAgentInputV2(_StrictContract):
    agent_id: AgentId = Field(description="Target Specialist from the offered list.")
    objective: str = Field(
        min_length=1,
        max_length=4000,
        description="Goal for the Specialist to accomplish within the user's request.",
    )
    context_ref_ids: tuple[UUID, ...] = Field(
        default=(),
        max_length=16,
        description="Verified context reference IDs from this run. References never grant rights.",
    )
    evidence_set_ref: UUID | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description=(
            "Copy evidence_set_ref from a verified Work result in this run. For Work, leave "
            "context_ref_ids empty to reuse the set. For Risk, supply exactly one TASK or "
            "RISK_CONTEXT reference_id from that set in context_ref_ids to explain that task. "
            "Otherwise use null. If unavailable, request a fresh authorized read."
        ),
    )
    constraints: tuple[str, ...] = Field(
        default=(),
        max_length=16,
        description="User and task constraints within existing permission and approval gates.",
    )
    expected_result: str = Field(
        min_length=1,
        max_length=500,
        description="Short description of the expected result.",
    )
    task_layout: TaskLayout | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="Requested Work lists only. Include table. "
        "Group bars/pie/donut by status. Line/area count tasks by due date.",
    )

    @field_validator("task_layout", mode="before")
    @classmethod
    def optional_task_layout(cls, raw: object) -> TaskLayout | None:
        return TaskLayout.read(raw)

    workload_layout: WorkloadLayout | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description=(
            "Optional current workload or simulation display. Follow user order. "
            "Choose bars, pie/donut for shares, grouped for pairs, "
            "stacked for capacity use, line/area for multi-week simulations, or "
            "table (supply columns), optional metrics or weekly timeline. For ranked alternatives "
            "add comparison or recommendation (first ranked). No data, text or actions."
        ),
    )

    @field_validator("workload_layout", mode="before")
    @classmethod
    def optional_layout(cls, raw: object) -> WorkloadLayout | None:
        return WorkloadLayout.read(raw)

    current_workload_week: int | None = Field(
        default=None,
        strict=True,
        ge=1,
        le=2147483647,
        exclude_if=lambda v: v is None,
        description="Assignment only. Read the existing load of one project's active team for "
        "this project week. No scenarios, recommendations, approvals or writes. "
        "Use one PROJECT reference. Optional workload_layout for one week. No time series.",
    )
    simulation_only: bool = Field(
        default=False,
        strict=True,
        exclude_if=lambda value: not value,
        description=(
            "True only when the entire request is a read-only weekly workload simulation "
            "with one PROJECT reference. Assignment for transfers or splits, Planning for "
            "week moves alone. Combined transfer + move + split simulations are true. False for "
            "advice, explanations beyond feasibility, unrelated extra goals, reviews or writes."
        ),
    )
    reassignment_review_requested: bool = Field(
        default=False,
        strict=True,
        exclude_if=lambda value: not value,
        description=(
            "Assignment only. True for explicit requests to prepare a split, transfer or team plan "
            "for approval or carry it out, including requests to choose and apply a solution. "
            "False for analysis, comparisons, recommendations or unclear intent. "
            "This records intent and cannot authorize execution."
        ),
    )
    work_request: WorkAnswerRequest | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description=(
            "For work_intelligence, mark what the user explicitly wants in the final answer "
            "before investigating. Exclude supporting reads and unsolicited explanations. "
            "Use null for other Specialists or unclear scope. Guides evidence selection and review."
        ),
    )

    @field_validator("objective", "expected_result")
    @classmethod
    def non_blank_text(cls, value: str) -> str:
        return DelegateAgentInput.non_blank_text(value)

    @field_validator("constraints")
    @classmethod
    def valid_constraints(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        return DelegateAgentInput.valid_constraints(values)

    @field_validator("context_ref_ids")
    @classmethod
    def unique_context_refs(cls, values: tuple[UUID, ...]) -> tuple[UUID, ...]:
        return DelegateAgentInput.unique_context_refs(values)

    @model_validator(mode="after")
    def valid_target(self) -> Self:
        # Normalize optional presentation only after strict business fields have parsed.
        if self.task_layout and self.workload_layout:
            object.__setattr__(self, "workload_layout", None)
            object.__setattr__(self, "task_layout", None)
        if self.agent_id != AgentId.WORK_INTELLIGENCE:
            object.__setattr__(self, "task_layout", None)
        if self.agent_id == AgentId.ORCHESTRATOR:
            raise ValueError("DELEGATION_SELF_FORBIDDEN")
        if self.current_workload_week is not None and (
            self.agent_id != AgentId.ASSIGNMENT
            or len(self.context_ref_ids) != 1
            or self.simulation_only
            or self.reassignment_review_requested
        ):
            raise ValueError("INVALID_CURRENT_WORKLOAD_SCOPE")
        if (
            self.current_workload_week is not None
            and self.workload_layout
            and self.workload_layout.root
            and not self.workload_layout.supports_current()
        ):
            object.__setattr__(self, "workload_layout", None)
        if self.simulation_only and (
            self.agent_id not in (AgentId.ASSIGNMENT, AgentId.PLANNING)
            or self.reassignment_review_requested
            or len(self.context_ref_ids) != 1
        ):
            raise ValueError("INVALID_SIMULATION_SCOPE")
        if self.reassignment_review_requested and self.agent_id != AgentId.ASSIGNMENT:
            raise ValueError("REASSIGNMENT_REVIEW_TARGET_INVALID")
        if self.work_request is not None and self.agent_id != AgentId.WORK_INTELLIGENCE:
            raise ValueError("WORK_REQUEST_TARGET_INVALID")
        if self.evidence_set_ref is None:
            return self

        # The gateway exposes only the field and static rule, never submitted IDs.
        field = "context_ref_ids"
        if self.agent_id == AgentId.WORK_INTELLIGENCE:
            if not self.context_ref_ids:
                return self
            rule = "empty_when_reusing_work_set"
        elif self.agent_id == AgentId.RISK:
            if len(self.context_ref_ids) != 1:
                rule = "select_one_task_or_risk_context_ref_from_work_set"
            elif self.context_ref_ids[0] == self.evidence_set_ref:
                field = "evidence_set_ref"
                rule = "copy_work_evidence_set_ref_not_item_reference_id"
            else:
                return self
        else:
            field = "evidence_set_ref"
            rule = "omit_for_specialists_other_than_work_or_risk"

        raise ValidationError.from_exception_data(
            type(self).__name__,
            [
                {
                    "type": PydanticCustomError(rule, "DELEGATION_EVIDENCE_SET_INVALID"),
                    "loc": (field,),
                    "input": None,
                }
            ],
        )


class _DelegateAgentOutputFields(_StrictContract):
    agent_id: AgentId
    agent_version: str = Field(min_length=1, max_length=64)
    child_agent_run_id: UUID
    status: AgentRunStatus
    interaction_outcome: InteractionOutcome | None = None
    summary: str = Field(default="", max_length=4000)
    typed_output: dict[str, JsonValue] = Field(default_factory=dict)
    artifact_refs: tuple[ContextReference, ...] = ()
    evidence: tuple[ContextReference, ...] = ()
    proposed_actions: tuple[ProposedAction, ...] = ()
    requested_handoff: RequestedHandoff | None = None
    workflow_run_id: UUID | None = None
    draft_id: UUID | None = None
    draft_version: int | None = Field(default=None, ge=1, strict=True)
    proposal_id: UUID | None = None
    proposal_version: int | None = Field(default=None, ge=1, strict=True)
    stop_reason: str = Field(min_length=1, max_length=100)
    safe_error_code: str | None = Field(default=None, min_length=1, max_length=100)
    usage: dict[str, int] = Field(default_factory=dict)


class DelegateAgentOutput(_DelegateAgentOutputFields):
    """Normalized observation returned to the Orchestrator after Specialist execution."""

    capability: str = Field(min_length=1, max_length=100)


class DelegateAgentOutputV2(_DelegateAgentOutputFields):
    """Normalized observation from a goal-directed Specialist."""

    resolved_action: str | None = Field(default=None, min_length=1, max_length=100)

    @property
    def is_work_clarification(self) -> bool:
        """A read-only question returned inline to the parent, without a pending action."""
        return (
            self.agent_id is AgentId.WORK_INTELLIGENCE
            and self.status is AgentRunStatus.AWAITING_INPUT
            and self.interaction_outcome is InteractionOutcome.NEEDS_INPUT
            and self.requested_handoff is None
            and self.workflow_run_id is None
            and not self.proposed_actions
        )
