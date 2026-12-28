"""H23. Compare complete, unread and byte-limited task pages in v21 JSON."""

from dataclasses import dataclass, replace
from datetime import date
from itertools import product
from random import Random
from typing import Literal
from uuid import UUID

from evaluations.skills.ablation import work_h15_helium as helium
from evaluations.skills.ablation.work_h13_cases import OBSERVED
from evaluations.skills.ablation.work_h20 import Probe as H20Probe
from work_management_ai.agents.orchestrator.prompts.conversation_v1 import SCORE_PROMPT_VERSION
from work_management_ai.agents.orchestrator.tool_loop_contracts import ModelFinalResponse
from work_management_ai.agents.orchestrator.work_projection import WorkEvidenceProjection
from work_management_ai.agents.orchestrator.work_review import WorkReview
from work_management_ai.agents.work_intelligence.contracts import (
    EvidenceItem,
    WorkIntelligenceOutput,
    WorkQuestionKind,
    WorkReadCoverage,
)
from work_management_ai.agents.work_intelligence.evidence import select_fallback_records
from work_management_ai.agents.work_intelligence.investigation_skill import GOAL_WORK_VERSION
from work_management_ai.model_gateway.tool_contracts import ToolCall, ToolItem
from work_management_ai.runtime.contracts import (
    AgentId,
    AgentRunStatus,
    ContextReference,
)
from work_management_ai.runtime.tool_pipeline import tool_output_limit, tool_output_size_bytes
from work_management_ai.tools.delegation.contracts import DelegateAgentOutputV2, WorkAnswerRequest

SIZES = (20, 50, 60, 64)
type Scope = Literal["full", "partial", "omitted"]
SCOPES: tuple[Scope, ...] = ("full", "partial", "omitted")
PROJECT = UUID(int=2023)
RUN = UUID(int=2024)
REQUEST = WorkAnswerRequest(
    assignment_status=True,
    risk_scores=False,
    delay_cause=False,
    finish_date=False,
    dependency_paths=False,
    user_assumptions=False,
    other_requested=False,
)


@dataclass(frozen=True)
class Probe:
    size: int
    scope: Scope
    compact: bool

    @property
    def key(self) -> str:
        view = "compact" if self.compact else "raw"
        return f"{view}-{self.scope}-{self.size}"

    def records(self) -> tuple[EvidenceItem, ...]:
        # Synthetic stress only. This description exceeds the backend's 300-character
        # cutoff so we can exercise omissions even for a small list.
        note = "Đếm kiện. " * (100 if self.scope == "omitted" and self.size == 20 else 1)
        return tuple(
            EvidenceItem(
                evidence_id=f"TASK:{UUID(int=i)}:1",
                resource_type="TASK",
                resource_id=UUID(int=i),
                resource_version=1,
                observed_at=OBSERVED,
                fields=dict(
                    project_id=str(PROJECT),
                    title=f"Kiểm kê kệ B-{i:03}",
                    status="DONE",
                    due_date="2026-12-24",
                    is_assigned=not (self.scope == "omitted" and i == 1),
                    description=note.strip(),
                ),
            )
            for i in range(1, self.size + 1)
        )

    def result(self, limit: int) -> DelegateAgentOutputV2:
        records = self.records()
        # In omission cases the oldest task is unassigned and falls outside the retained set.
        rows = select_fallback_records(tuple(reversed(records)), limit=limit)
        visible = {row.evidence_id for row in rows}
        width = {20: 10, 50: 10, 60: 20, 64: 16}[self.size]
        pages: list[WorkReadCoverage] = []
        for start in range(0, self.size, width):
            page = len(pages) + 1
            shown = sum(r.evidence_id in visible for r in records[start : start + width])
            more = start + width < self.size or self.scope == "partial"
            pages.append(
                WorkReadCoverage(
                    tool="work.read_project_tasks",
                    filters=dict(
                        project_id=str(PROJECT), page=page, limit=width, assigned_to_me=False
                    ),
                    resolution="UNIQUE",
                    read=width,
                    shown=shown,
                    omitted=width - shown,
                    next_page=page + 1 if more else None,
                )
            )
        omitted = self.size - len(rows)
        output = WorkIntelligenceOutput(
            local_date=date(2026, 12, 29),
            question_kind=WorkQuestionKind.EVIDENCE,
            claims=(),
            evidence=rows,
            read_coverage=tuple(pages),
            needs_clarification=False,
            limitations=(f"Đã lược {omitted} bản ghi do giới hạn kết quả.",) if omitted else (),
        )
        refs = tuple(
            ContextReference(
                reference_id=UUID(int=1000 + row.resource_id.int),
                organization_id=UUID(int=100),
                resource_type=row.resource_type,
                resource_id=row.resource_id,
                version=1,
                observed_at=OBSERVED,
            )
            for row in rows
        )
        stop = "WORK_VERIFIED_EVIDENCE_ONLY" if omitted else "WORK_INVESTIGATION_VERIFIED"
        return DelegateAgentOutputV2(
            child_agent_run_id=RUN,
            summary=stop,
            agent_id=AgentId.WORK_INTELLIGENCE,
            agent_version=GOAL_WORK_VERSION,
            status=AgentRunStatus.COMPLETED,
            typed_output=output.model_dump(mode="json"),
            evidence=refs,
            usage=dict(model_attempts_used=1, iterations_used=1, tool_calls_used=len(pages)),
            stop_reason=stop,
            resolved_action="work.answer_question",
        )

    def handoff(self) -> DelegateAgentOutputV2:
        if self.scope != "omitted":
            # Deliberate reviewer-only controls, even when a full handoff would exceed the cap.
            return self.result(self.size)
        for limit in range(self.size, 1, -1):
            result = self.result(limit)
            if tool_output_size_bytes(result) <= tool_output_limit(result):
                if limit == self.size:
                    raise ValueError("EXPECTED_BYTE_LIMIT")
                return result
        raise ValueError("NO_MULTI_TASK_RESULT_FITS")

    def prepare(self) -> WorkReview:
        result = self.handoff()
        refs = result.evidence
        projection = WorkEvidenceProjection.for_prompt(SCORE_PROMPT_VERSION)
        call = ToolCall(
            name="delegate_agent",
            call_id="call-work",
            arguments={"agent_id": "work_intelligence", "work_request": REQUEST.model_dump()},
        )
        content = projection(call.call_id, result.model_dump(mode="json"), refs)
        history: tuple[ToolItem, ...] = (
            ToolItem(kind="tool_call", call=call),
            ToolItem(kind="tool_result", call_id=call.call_id, content=content),
        )
        if self.compact:
            history, dropped = projection.reduce(history, "table")
            if dropped:
                raise ValueError("UNEXPECTED_EVIDENCE_LOSS")
        draft = H20Probe(len(refs), "full").case.draft
        review = WorkReview.prepare(
            ModelFinalResponse.from_markdown(draft), history, score_refs=refs, locale="vi"
        )
        if not review or review.request != REQUEST or review.table is not None:
            raise ValueError("UNEXPECTED_ASSIGNMENT_SCOPE")
        return review


CASES = {
    probe.key: probe for probe in (Probe(*args) for args in product(SIZES, SCOPES, (False, True)))
}
QUESTION = H20Probe(20, "full").case.question
FOLLOW_UP = (
    "compact-full-20",
    "compact-partial-20",
    "compact-omitted-64",
    "raw-full-64",
    "raw-partial-64",
)


def schedule() -> list[tuple[int, str]]:
    rng = Random(23)
    return [(trial, key) for trial in (1, 2, 3) for key in rng.sample(list(CASES), len(CASES))]


def review_case(key: str, *, baseline: bool = False) -> dict[str, object]:
    review = CASES[key].prepare()
    items = review.items(QUESTION, focused=True, inline_dates=True)
    if baseline:
        # Before H23 the focused no-table instructions were independent of this flag.
        # Keep the real assignment request in the user JSON in both arms.
        prior = replace(review, request=REQUEST.model_copy(update={"assignment_status": False}))
        system, _ = prior.items(QUESTION, focused=True, inline_dates=True)
        items = (system, items[1])
    args = helium.structured_command(items, review.schema)
    return helium.run_decision(key, args, review.schema, review.apply)


if __name__ == "__main__":
    helium.run_cli(__doc__, CASES, review_case)
