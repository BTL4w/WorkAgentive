"""Typed contracts for permission-safe Work Intelligence."""

from collections.abc import Sequence
from datetime import date, datetime
from enum import StrEnum
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from work_management_ai.runtime.contracts import JsonValue, RequestedHandoff
from work_management_ai.tools.work.read_dependency_graph.contracts import ReadDependencyGraphInput


class _StrictFrozenModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class WorkQuestionKind(StrEnum):
    PROGRESS = "PROGRESS"
    EVIDENCE = "EVIDENCE"
    RISK = "RISK"
    MY_TASKS = "MY_TASKS"
    NEXT_TASK = "NEXT_TASK"
    TASK_DETAIL = "TASK_DETAIL"
    PROJECT_DETAIL = "PROJECT_DETAIL"
    TASK_DEPENDENCIES = "TASK_DEPENDENCIES"
    ACCEPTANCE_CRITERIA = "ACCEPTANCE_CRITERIA"


class WorkIntelligenceInput(_StrictFrozenModel):
    question: str = Field(min_length=1, max_length=8_000)
    locale: Literal["vi", "en"]
    requested_kind: WorkQuestionKind | None
    entity_reference: str | None = Field(default=None, max_length=300)


class EvidenceItem(_StrictFrozenModel):
    evidence_id: str = Field(min_length=1, max_length=200)
    resource_type: Literal[
        "PROJECT", "TASK", "DEPENDENCY", "ACCEPTANCE_CRITERION", "BLOCKER", "RISK_CONTEXT"
    ]
    resource_id: UUID
    resource_version: int | None = Field(default=None, ge=1)
    fields: dict[str, JsonValue]
    observed_at: datetime


class EvidenceAssertion(_StrictFrozenModel):
    evidence_id: str = Field(min_length=1, max_length=200)
    field: str = Field(min_length=1, max_length=100)
    value: JsonValue


class GroundedClaim(_StrictFrozenModel):
    text: str = Field(min_length=1, max_length=20_000)
    evidence_ids: tuple[str, ...] = Field(min_length=1, max_length=16)
    assertions: tuple[EvidenceAssertion, ...] = Field(min_length=1, max_length=32)


class WorkReadCoverage(_StrictFrozenModel):
    """A single page at read time. Never an aggregate or an authorization token."""

    tool: Literal[
        "work.recall_evidence",
        "work.search_tasks",
        "work.read_project_tasks",
        "work.read_project_dependencies",
        "work.read_project_blockers",
        "work.read_my_tasks",
        "work.read_dependency_graph",
        "work.read_blockers",
    ]
    filters: dict[str, JsonValue]
    resolution: Literal["UNIQUE", "AMBIGUOUS", "NOT_FOUND"]
    read: int = Field(ge=0)
    shown: int = Field(ge=0)
    omitted: int = Field(ge=0)
    next_page: int | None = Field(default=None, ge=2, le=1000)
    depth_limited: bool = False
    page_limited: bool = False

    # For overlapping traversals, only Work can bind an edge to its exact page.
    # This metadata is discarded before projecting observations to the model.
    edge_ids: list[str] = Field(default_factory=list, max_length=5, exclude_if=lambda v: not v)

    def empty_blocker_task(self) -> str | None:
        """Only an exhaustive empty page for ALL statuses can witness absence."""
        task_id = self.filters.get("task_id")
        if (
            self.tool == "work.read_blockers"
            and self.resolution == "UNIQUE"
            and self.filters.get("page") == 1
            and self.filters.get("status") == "ALL"
            and not self.read
            and self.next_page is None
            and not self.page_limited
            and not self.depth_limited
            and isinstance(task_id, str)
        ):
            return task_id
        return None

    @model_validator(mode="after")
    def validate_counts(self) -> "WorkReadCoverage":
        if self.edge_ids and (
            self.tool != "work.read_dependency_graph"
            or self.shown != len(set(self.edge_ids))
            or self.shown != len(self.edge_ids)
            or any(str(UUID(key)) != key for key in self.edge_ids)
        ):
            raise ValueError("invalid graph page bindings")
        if self.shown + self.omitted != self.read:
            raise ValueError("inconsistent page counts")
        return self

    def covered(self, reads: Sequence["WorkReadCoverage"]) -> bool:
        """Validate the chain for this filter, independently of request order."""
        return self.coverage_gap(reads) is None

    def scope_covered(self, reads: Sequence["WorkReadCoverage"]) -> bool:
        """Require every page for this tool and filter set, independent of page number."""
        filters = self.filters.copy()
        filters.pop("page", None)
        return self.covered(reads) and all(
            other.covered(reads)
            for other in reads
            if other.tool == self.tool
            and {k: v for k, v in other.filters.items() if k != "page"} == filters
        )

    def coverage_gap(self, reads: Sequence["WorkReadCoverage"]) -> str | None:
        """First blocking condition, without disclosing filter values."""
        if self.resolution != "UNIQUE":
            return "WORK_SOURCE_" + self.resolution
        if not self._has_predecessor(reads):
            return "WORK_PAGE_CHAIN_GAP"
        if self.depth_limited:
            return "WORK_DEPTH_LIMIT"
        if self.page_limited:
            return "WORK_PAGE_LIMIT"
        if self.unread_filters(reads) is not None:
            return "WORK_UNREAD_PAGE"
        return None

    def _has_predecessor(self, reads: Sequence["WorkReadCoverage"]) -> bool:
        number = self.filters.get("page", 1)
        if number == 1:
            return True
        if not isinstance(number, int) or number < 1:
            return False
        # A redundant empty probe beyond a verified last page adds no rows.
        return any(
            prior.tool == self.tool
            and prior.resolution == "UNIQUE"
            and (prior.next_page == number or (self.read == 0 and prior.next_page is None))
            and prior.filters == {**self.filters, "page": number - 1}
            for prior in reads
        )

    def unread_filters(self, reads: Sequence["WorkReadCoverage"]) -> dict[str, JsonValue] | None:
        if self.resolution != "UNIQUE" or self.next_page is None:
            return None
        expected = {**self.filters, "page": self.next_page}
        if any(
            other.tool == self.tool and other.resolution == "UNIQUE" and other.filters == expected
            for other in reads
        ):
            return None
        return expected


def pending_graph_pages(
    reads: Sequence[WorkReadCoverage],
    *,
    task_projects: dict[str, str] | None = None,
) -> list[dict[str, JsonValue]]:
    """Suggest validated arguments only. Execution still checks scope and permissions."""
    pending: list[dict[str, JsonValue]] = []
    for read in reads:
        if read.tool != "work.read_dependency_graph" or read.page_limited:
            continue
        filters = read.unread_filters(reads)
        if (
            filters is None
            and read.depth_limited
            and read.resolution == "UNIQUE"
            and read.next_page is None
        ):
            root = read.filters.get("task_id")
            project = task_projects.get(root) if task_projects and isinstance(root, str) else None
            if project and any(
                other.tool == "work.read_project_dependencies"
                and other.filters.get("project_id") == project
                and other.scope_covered(reads)
                and not any(p.omitted for p in reads if p.tool == other.tool)
                for other in reads
            ):
                continue
            # A depth boundary ends a traversal, not necessarily the connected
            # component. Restart from page one, never splice two BFS scopes.
            depth = read.filters.get("max_depth")
            number = read.filters.get("page", 1)
            if (
                type(depth) is not int
                or not 1 <= depth < 6
                or type(number) is not int
                or not 1 <= number <= 8
            ):
                continue
            if any(
                not any(
                    prior.tool == read.tool
                    and prior.filters == {**read.filters, "page": n}
                    and prior.resolution == "UNIQUE"
                    and prior.next_page == n + 1
                    and not prior.page_limited
                    and not prior.depth_limited
                    for prior in reads
                )
                for n in range(1, number)
            ):
                continue
            filters = {**read.filters, "max_depth": 6, "page": 1}
            if any(
                other.tool == read.tool
                and (
                    other.filters == filters
                    or (
                        type(hops := other.filters.get("max_depth")) is int
                        and hops > depth
                        and {**other.filters, "page": 1, "max_depth": 6} == filters
                        and other.scope_covered(reads)
                        and not other.omitted
                    )
                )
                for other in reads
            ):
                continue
        if filters is None or filters in pending:
            continue
        try:
            ReadDependencyGraphInput.model_validate(filters)
        except ValidationError:
            continue
        pending.append(filters)
    return pending


WORK_EVIDENCE_LIMIT = 64
# At most one coverage page per tool call in the largest Work manifest (1.7).
WORK_READ_COVERAGE_LIMIT = 24


# A reference within this result only. Never a new source of access.
CompletionFocus = UUID | Literal["AMBIGUOUS", "UNVERIFIED"]
CompletionMatch = CompletionFocus | Literal["NOT_FOUND"]


class WorkIntelligenceOutput(_StrictFrozenModel):
    completion_matches: tuple[CompletionMatch, ...] = Field(
        default=(), max_length=12, exclude_if=lambda v: not v
    )
    completion_focus: CompletionFocus | None = Field(default=None, exclude_if=lambda v: v is None)
    local_date: date | None = Field(default=None, exclude_if=lambda value: value is None)
    read_coverage: tuple[WorkReadCoverage, ...] = Field(
        default=(), max_length=WORK_READ_COVERAGE_LIMIT, exclude_if=lambda value: not value
    )
    question_kind: WorkQuestionKind
    claims: tuple[GroundedClaim, ...] = Field(max_length=16)
    evidence: tuple[EvidenceItem, ...] = Field(max_length=WORK_EVIDENCE_LIMIT)
    needs_clarification: bool
    clarification_question: str | None = Field(default=None, max_length=4_000)
    limitations: tuple[str, ...] = Field(default=(), max_length=8)

    @model_validator(mode="after")
    def clarification_is_explicit(self) -> "WorkIntelligenceOutput":
        if self.needs_clarification != (self.clarification_question is not None):
            raise ValueError("clarification flag and question must agree")
        return self


class WorkStepPlan(_StrictFrozenModel):
    question_kind: WorkQuestionKind
    skill_reference: Literal["answer_work_question"]
    tool_id: Literal["work.read_my_tasks", "work.read_resource", "risk.read"] | None
    tool_input: dict[str, JsonValue]
    requested_handoff: RequestedHandoff | None

    @field_validator("skill_reference", mode="before")
    @classmethod
    def accept_recorded_skill_reference(cls, value: object) -> object:
        if value == "answer_work_question@1":
            return "answer_work_question"
        return value

    @model_validator(mode="after")
    def require_tool_or_handoff(self) -> "WorkStepPlan":
        if (self.tool_id is None) == (self.requested_handoff is None):
            raise ValueError("exactly one tool or requested handoff is required")
        return self


class GroundedAnswerDraft(_StrictFrozenModel):
    question_kind: WorkQuestionKind
    claims: tuple[GroundedClaim, ...] = Field(max_length=16)
    needs_clarification: bool
    clarification_question: str | None = Field(default=None, max_length=4_000)


class ReadToolEnvelope(_StrictFrozenModel):
    resolution: Literal["UNIQUE", "AMBIGUOUS", "NOT_FOUND"]
    evidence: tuple[EvidenceItem, ...] = Field(max_length=64)
    next_task_id: UUID | None = None
    depth_limited: bool = Field(default=False, exclude_if=lambda value: not value)
    page_limited: bool = Field(default=False, exclude_if=lambda value: not value)
    next_page: int | None = Field(default=None, ge=2, le=1000)


class WorkLoopAssertion(_StrictFrozenModel):
    evidence_id: str = Field(min_length=1, max_length=200)
    field: str = Field(min_length=1, max_length=100)
    value_json: str = Field(
        min_length=1,
        max_length=8000,
        description="Exact observed field value encoded as JSON, including quotes for strings.",
    )


class WorkLoopClaim(_StrictFrozenModel):
    text: str = Field(min_length=1, max_length=4000)
    evidence_ids: tuple[str, ...] = Field(min_length=1, max_length=16)
    assertions: tuple[WorkLoopAssertion, ...] = Field(min_length=1, max_length=32)


class WorkLoopHandoff(_StrictFrozenModel):
    target_capability: Literal["planning.create", "risk.explain"]
    objective: str = Field(min_length=1, max_length=4_000)


class WorkLoopFinal(_StrictFrozenModel):
    question_kind: WorkQuestionKind
    claims: tuple[WorkLoopClaim, ...] = Field(max_length=16)
    clarification_question: str | None = Field(min_length=1, max_length=4_000)
    requested_handoff: WorkLoopHandoff | None

    @model_validator(mode="after")
    def one_outcome(self) -> "WorkLoopFinal":
        if (
            sum(
                (
                    bool(self.claims),
                    self.clarification_question is not None,
                    self.requested_handoff is not None,
                )
            )
            != 1
        ):
            raise ValueError("WORK_FINAL_OUTCOME_INVALID")
        return self


class InvestigationFinal(_StrictFrozenModel):
    """Scope assessment only. The parent receives authoritative rows directly."""

    question_kind: WorkQuestionKind
    exhaustive: bool = Field(description="Does the requested answer require complete coverage?")
    sources: tuple[str, ...] = Field(
        max_length=8,
        description=(
            "Names of all read tools needed for the requested findings, including any necessary "
            "reads still missing. Use exact tool names. Exclude optional enrichment."
        ),
    )
    limitations: tuple[str, ...] = Field(
        max_length=3,
        description=(
            "Concise limitations of the verified data, including absent fields. "
            "Do not invent facts or request unrelated enrichment."
        ),
    )
    clarification_question: str | None = Field(min_length=1, max_length=4000)
    requested_handoff: WorkLoopHandoff | None


class ProjectRiskFinal(InvestigationFinal):
    """Optional request to complete Risk coverage of a verified project task list."""

    check_all_task_risks: bool = Field(
        default=False,
        strict=True,
        description=(
            "True only for stored assessments of every project task. Work reads and verifies "
            "unread tasks within budget. Include work__read_project_tasks and risk__read in "
            "sources and set exhaustive=true. Use false for schedule exposure or selected tasks."
        ),
    )
