"""Typed contracts for deterministic Assignment operations and explanations."""

from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal, Protocol
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    RootModel,
    StringConstraints,
    ValidateAs,
    model_validator,
)

from work_management_ai.agents.assignment.reassignment import ReassignmentScope, TeamBalance
from work_management_ai.agents.planning.decomposition import Count, SplitRequest, TaskLimit
from work_management_ai.runtime.contracts import (
    AgentHandoffV2,
    ContextReference,
    GoalDirectedAgentResult,
    JsonValue,
)


class _StrictFrozenModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class AssignmentOperation(StrEnum):
    RECOMMEND_TEAM = "RECOMMEND_TEAM"
    REVISE_TEAM = "REVISE_TEAM"
    ANALYZE_WORKLOAD = "ANALYZE_WORKLOAD"
    ASSIGN_TASK_EXPLICITLY = "ASSIGN_TASK_EXPLICITLY"


class AssignmentCommand(_StrictFrozenModel):
    task_title: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)
    ]
    assignee_name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
    ]


class AssignmentCommandChoice(_StrictFrozenModel):
    command: AssignmentCommand | None


class TeamReplacement(_StrictFrozenModel):
    previous_name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
    ]
    next_name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
    ]
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]

    @model_validator(mode="after")
    def distinct_members(self) -> "TeamReplacement":
        if self.previous_name.casefold() == self.next_name.casefold():
            raise ValueError("Replacement requires two distinct members")
        return self


class TeamRevisionChoice(_StrictFrozenModel):
    replacement: TeamReplacement | None


class _LoadRequest(_StrictFrozenModel):
    week: int = Field(strict=True, ge=1, le=2147483647)
    priority: Literal["BALANCE", "CONTINUITY"] = "BALANCE"
    request_review: bool = Field(default=False, strict=True)


class SingleTransfer(_LoadRequest):
    goal: Literal["SINGLE_TRANSFER"]
    task_title: str | None = None
    recipient: str | None = None


class PartitionTask(_LoadRequest):
    goal: Literal["DECOMPOSE_TASK"]
    task_title: str | None = None
    count: Count | None = None
    redistribute: bool = Field(default=False, strict=True)


class _TeamGoal(_LoadRequest):
    goal: Literal["BALANCE_TEAM", "COMPARE_METHODS"] = Field(
        description="COMPARE_METHODS only when the user asks to evaluate alternatives side by side."
    )


class WholeTeam(_TeamGoal):
    split_policy: Literal["FORBIDDEN"]
    team_balance: TeamBalance


class ConditionalSplit(_TeamGoal):
    max_tasks: TaskLimit = Field(
        default=1,
        description="Maximum parents to split. Use 3 when multiple tasks are "
        "permitted, respecting smaller limits. Count applies per parent.",
    )
    split_policy: Literal["ONLY_IF_NEEDED"] = Field(
        description="Split only if whole transfers fail to relieve overload."
    )
    count: Count | None = None


class SplitAlternative(_TeamGoal):
    split_policy: Literal["INCLUDE_AS_OPTION"] = Field(
        description="Evaluate splitting alongside transfers, preserving all constraints."
    )
    target_week: int | None = Field(
        strict=True,
        ge=1,
        le=2147483647,
        description=(
            "Destination week number for the schedule alternative in a comparison. "
            "Copy the requested later week. Null excludes rescheduling."
        ),
    )
    task_title: str | None = None
    count: Count | None = None


class CombinedTeam(_LoadRequest):
    goal: Literal["COMBINE_METHODS"]
    target_week: int = Field(strict=True, ge=1, le=2147483647)
    task_title: str | None = Field(default=None, description="Parent to split, if specified.")
    count: Count | None = None


class LoadSelection(
    RootModel[
        CombinedTeam
        | ConditionalSplit
        | SplitAlternative
        | WholeTeam
        | PartitionTask
        | SingleTransfer
    ]
):
    def scope(self) -> ReassignmentScope:
        choice = self.root
        if isinstance(choice, (SingleTransfer, WholeTeam)):
            return ReassignmentScope.model_validate(
                choice.model_dump(exclude={"goal", "split_policy"})
            )
        if isinstance(choice, CombinedTeam):
            split = SplitRequest(
                mode="COMBINE",
                target_week=choice.target_week,
                count=choice.count,
                redistribute=True,
            )
        elif isinstance(choice, PartitionTask):
            split = SplitRequest(
                mode="EXPLICIT", count=choice.count, redistribute=choice.redistribute
            )
        else:
            # A conditional permission always takes precedence over a comparison goal.
            compare = choice.goal == "COMPARE_METHODS" and isinstance(choice, SplitAlternative)
            split = SplitRequest(
                mode="COMPARE" if compare else "IF_NEEDED",
                max_tasks=choice.max_tasks if isinstance(choice, ConditionalSplit) else 1,
                target_week=choice.target_week if isinstance(choice, SplitAlternative) else None,
                count=choice.count,
                redistribute=True,
            )
        return ReassignmentScope(
            week=choice.week,
            priority=choice.priority,
            request_review=choice.request_review,
            task_title=None if isinstance(choice, ConditionalSplit) else choice.task_title,
            split=split,
        )


# Only the intake model sees these choices. Receipts retain the verified scope.
class PreviousReviewPort(Protocol):
    async def prepare_previous(
        self, handoff: AgentHandoffV2, project: ContextReference, number: int
    ) -> UUID | None: ...


class SimulationChoice(_StrictFrozenModel):
    """One read-only scope or an explicit abstention. No command or proposal branch."""

    reassignment: LoadSelection | None = Field(
        description="Use DECOMPOSE_TASK for a split alone. Use COMBINE_METHODS for a split with "
        "both transfer and rescheduling, including when the split task is named. "
        "Null only if scope is missing, unsupported or the user requests a write."
    )

    def as_goal(self) -> "AssignmentGoalChoice":
        return AssignmentGoalChoice.model_validate(
            {
                "operation": AssignmentOperation.ANALYZE_WORKLOAD if self.reassignment else None,
                "reassignment": self.reassignment,
            }
        )


class AssignmentGoalChoice(_StrictFrozenModel):
    previous_option: int | None = Field(default=None, strict=True, ge=1, le=10)
    reassignment: (
        Annotated[ReassignmentScope, ValidateAs(LoadSelection, LoadSelection.scope)] | None
    ) = None
    operation: AssignmentOperation | None
    replacement: TeamReplacement | None = None

    revision_instruction: str | None = Field(default=None, max_length=4_000)

    @model_validator(mode="after")
    def transfer_is_read_only(self) -> "AssignmentGoalChoice":
        if self.previous_option is not None and self.reassignment is not None:
            raise ValueError("CANNOT_RECOMPUTE_SELECTED_OPTION")
        if (self.reassignment or self.previous_option is not None) and (
            self.operation is not AssignmentOperation.ANALYZE_WORKLOAD
            or self.replacement
            or self.revision_instruction
        ):
            raise ValueError("TRANSFER_REQUIRES_WORKLOAD_READ")
        return self


class VerifiedAssignmentCommand(_StrictFrozenModel):
    project_id: UUID
    task_id: UUID
    expected_task_version: int = Field(ge=1)
    assignee_membership_id: UUID


EXPLICIT_GOAL_ASSIGNMENT_PREFIX = "goal-assignment:"


def explicit_goal_assignment_key(source_turn: UUID) -> str:
    """Keep one effect per source command, including after a later name resolution."""
    return f"{EXPLICIT_GOAL_ASSIGNMENT_PREFIX}{source_turn}"


class AssignmentExplicitCommandPort(Protocol):
    """Resolve exact command authority from the original, authorized user turn."""

    async def read(self, handoff: AgentHandoffV2) -> VerifiedAssignmentCommand | None: ...


class AssignmentGoalReceiptPort(Protocol):
    async def recover_goal(self, handoff: AgentHandoffV2) -> GoalDirectedAgentResult | None: ...

    async def verify_goal(
        self, handoff: AgentHandoffV2, saved: GoalDirectedAgentResult
    ) -> GoalDirectedAgentResult: ...


class AssignmentAgentInput(_StrictFrozenModel):
    operation: AssignmentOperation
    locale: Literal["vi", "en"]
    project_id: UUID | None = None
    planning_proposal_id: UUID | None = None
    planning_proposal_version: int | None = Field(default=None, ge=1)
    recommendation_id: UUID | None = None
    recommendation_version: int | None = Field(default=None, ge=1)
    task_id: UUID | None = None
    task_version: int | None = Field(default=None, ge=1)
    membership_id: UUID | None = None
    revision_instruction: str | None = Field(default=None, min_length=1, max_length=4_000)
    replacement: TeamReplacement | None = None

    @model_validator(mode="after")
    def references_match_operation(self) -> "AssignmentAgentInput":
        if (self.planning_proposal_id is None) != (self.planning_proposal_version is None):
            raise ValueError("planning proposal provenance must be complete")
        if self.operation in {
            AssignmentOperation.RECOMMEND_TEAM,
            AssignmentOperation.ANALYZE_WORKLOAD,
        }:
            if self.project_id is None:
                raise ValueError("project_id is required")
        elif self.operation is AssignmentOperation.REVISE_TEAM:
            if (
                self.project_id is None
                or self.recommendation_id is None
                or self.recommendation_version is None
                or (self.revision_instruction is None and self.replacement is None)
            ):
                raise ValueError("exact recommendation version and instruction are required")
        elif self.operation is AssignmentOperation.ASSIGN_TASK_EXPLICITLY and (
            self.task_id is None or self.task_version is None or self.membership_id is None
        ):
            raise ValueError("exact task, version and membership are required")
        return self


class ScoreBreakdown(_StrictFrozenModel):
    skill_points: Decimal
    capacity_points: Decimal
    evidence_points: Decimal
    familiarity_points: Decimal
    total_points: Decimal


class EvidenceSnapshot(_StrictFrozenModel):
    evidence_id: str = Field(min_length=1, max_length=128)
    summary: str = Field(min_length=1, max_length=2_000)
    source_resource_type: str = Field(min_length=1, max_length=100)
    source_resource_id: UUID
    source_resource_version: int | None = Field(default=None, ge=1)


class SelectedMemberSnapshot(_StrictFrozenModel):
    membership_id: UUID
    display_name: str = Field(min_length=1, max_length=200)
    requirement_ids: tuple[UUID, ...] = Field(min_length=1)
    scores: ScoreBreakdown
    evidence: tuple[EvidenceSnapshot, ...] = ()
    workload_ratio: Decimal | None = Field(default=None, ge=0)
    warning_codes: tuple[str, ...] = ()


class CandidateSnapshot(_StrictFrozenModel):
    membership_id: UUID
    display_name: str = Field(min_length=1, max_length=200)
    requirement_id: UUID
    eligible: bool
    hard_failure_codes: tuple[str, ...] = ()
    scores: ScoreBreakdown
    evidence: tuple[EvidenceSnapshot, ...] = ()
    workload_ratio: Decimal | None = Field(default=None, ge=0)


class TeamRecommendationSnapshot(_StrictFrozenModel):
    organization_id: UUID
    project_id: UUID
    requirement_set_id: UUID
    requirement_version: int = Field(ge=1)
    recommendation_id: UUID
    version: int = Field(ge=1)
    status: Literal["PROPOSED", "APPROVED", "REJECTED", "STALE"]
    policy_version: str = Field(min_length=1, max_length=64)
    selected_members: tuple[SelectedMemberSnapshot, ...]
    alternatives: tuple[CandidateSnapshot, ...]
    uncovered_requirement_ids: tuple[UUID, ...]
    observed_at: datetime


class TeamRequirementsPendingSnapshot(_StrictFrozenModel):
    kind: Literal["team_requirements_pending"] = "team_requirements_pending"
    organization_id: UUID
    project_id: UUID
    requirement_set_id: UUID
    requirement_version: int = Field(ge=1)
    reason_codes: tuple[str, ...] = Field(min_length=1)
    observed_at: datetime


class WorkloadSnapshot(_StrictFrozenModel):
    membership_id: UUID
    project_week_id: UUID
    effective_capacity_hours: int = Field(ge=0)
    allocated_effort_hours: int = Field(ge=0)
    residual_capacity_hours: int = Field(ge=0)
    workload_ratio: Decimal | None = Field(default=None, ge=0)


class WeekCapacitySummary(_StrictFrozenModel):
    week_number: int = Field(ge=1)
    active_members_with_spare_hours: int = Field(ge=0)


class ProjectWorkloadSnapshot(_StrictFrozenModel):
    organization_id: UUID
    project_id: UUID
    workloads: tuple[WorkloadSnapshot, ...]
    overloaded_member_names: dict[UUID, str] = Field(
        default_factory=dict[UUID, str], exclude_if=lambda names: not names
    )
    weeks: dict[UUID, WeekCapacitySummary] = Field(default_factory=dict[UUID, WeekCapacitySummary])
    observed_at: datetime


class ExplicitAssignmentSnapshot(_StrictFrozenModel):
    organization_id: UUID
    project_id: UUID
    task_id: UUID
    task_version: int = Field(ge=1)
    membership_id: UUID
    warning_codes: tuple[str, ...] = ()
    effective_capacity_hours: int = Field(ge=0)
    workload_before_hours: int = Field(ge=0)
    workload_after_hours: int = Field(ge=0)
    observed_at: datetime


class GroundedClaim(_StrictFrozenModel):
    text: str = Field(min_length=1, max_length=2_000)
    evidence_ids: tuple[str, ...] = ()


class MemberReason(_StrictFrozenModel):
    membership_id: UUID
    display_name: str = Field(min_length=1, max_length=200)
    requirement_ids: tuple[UUID, ...] = Field(min_length=1)
    total_points: Decimal
    workload_ratio: Decimal | None = Field(default=None, ge=0)
    evidence_ids: tuple[str, ...] = ()
    text: str = Field(min_length=1, max_length=2_000)


class GroundedAlternative(_StrictFrozenModel):
    membership_id: UUID
    display_name: str = Field(min_length=1, max_length=200)
    requirement_id: UUID
    total_points: Decimal
    evidence_ids: tuple[str, ...] = ()
    text: str = Field(min_length=1, max_length=2_000)


class AssignmentExplanation(_StrictFrozenModel):
    recommendation_id: UUID
    version: int = Field(ge=1)
    member_reasons: tuple[MemberReason, ...]
    risks: tuple[GroundedClaim, ...]
    alternatives: tuple[GroundedAlternative, ...]
    uncovered_requirement_ids: tuple[UUID, ...]


class MemberWorkloadReason(_StrictFrozenModel):
    membership_id: UUID
    project_week_id: UUID
    workload_ratio: Decimal | None = Field(default=None, ge=0)
    text: str = Field(min_length=1, max_length=2_000)


class WorkloadExplanation(_StrictFrozenModel):
    project_id: UUID
    member_reasons: tuple[MemberWorkloadReason, ...]


class AssignmentAgentOutput(_StrictFrozenModel):
    operation: AssignmentOperation
    deterministic_result: dict[str, JsonValue]
    explanation_status: Literal["NOT_REQUESTED", "AVAILABLE", "UNAVAILABLE"]
    explanation: AssignmentExplanation | WorkloadExplanation | None = None

    @model_validator(mode="after")
    def explanation_matches_status(self) -> "AssignmentAgentOutput":
        if (self.explanation_status == "AVAILABLE") != (self.explanation is not None):
            raise ValueError("available explanation status must match explanation content")
        return self


__all__ = [
    "AssignmentAgentInput",
    "AssignmentAgentOutput",
    "AssignmentExplanation",
    "AssignmentOperation",
    "CandidateSnapshot",
    "EvidenceSnapshot",
    "ExplicitAssignmentSnapshot",
    "GroundedAlternative",
    "GroundedClaim",
    "MemberReason",
    "MemberWorkloadReason",
    "ProjectWorkloadSnapshot",
    "ScoreBreakdown",
    "SelectedMemberSnapshot",
    "TeamRecommendationSnapshot",
    "WeekCapacitySummary",
    "WorkloadExplanation",
    "WorkloadSnapshot",
]
