"""Replay synthetic reads and rescore P4 and P5 with the same grading rules."""

import argparse
import asyncio
import json
from collections import Counter
from decimal import Decimal
from pathlib import Path
from statistics import median
from typing import Literal, Self
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from work_management_ai.agents.work_intelligence.contracts import (
    EvidenceItem,
    WorkIntelligenceOutput,
    WorkQuestionKind,
)
from work_management_ai.agents.work_intelligence.evidence import context_reference, read_envelope
from work_management_ai.runtime.contracts import (
    AgentId,
    AgentResult,
    AgentRunStatus,
    JsonValue,
    ToolExecutionRequest,
)

from .orchid import OrchidReads
from .p4 import Score, Selection, Sources, grade, synthesis_request
from .p4_cases import Assignment, make_case, schedule


class Read(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    tool: str
    args: dict[str, JsonValue]


class Receipt(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    usd: Decimal = Field(ge=0)


class Run(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    job: Assignment
    base_sha256: str = Field(pattern="^[a-f0-9]{64}$")
    guided: tuple[bool, ...] = Field(min_length=1, max_length=5)
    work: tuple[Receipt | None, ...]
    synthesis: Receipt | None
    failures: tuple[str, ...]
    work_ms: int = Field(ge=0)
    synthesis_ms: int = Field(ge=0)
    tools: tuple[Read, ...] = Field(max_length=8)
    scope_ok: bool
    status: Literal["FAILED", "COMPLETED"]
    stop: str
    retained: tuple[str, ...]
    answer: Selection | None
    answer_error: str | None

    @model_validator(mode="after")
    def check(self) -> Self:
        if len(self.guided) != len(self.work) or any(
            g != (self.job.arm == "release") for g in self.guided
        ):
            raise ValueError("Mismatched Work requests or Skill assignment")
        if self.status != "COMPLETED" and (self.retained or self.synthesis_ms or self.synthesis):
            raise ValueError("Failed Work cannot supply evidence")
        if self.answer and (not self.retained or self.answer_error or not self.synthesis):
            raise ValueError("Answer without a verified synthesis")
        if self.synthesis and not (self.answer or self.answer_error):
            raise ValueError("Missing synthesis outcome")
        if len(set(self.retained)) != len(self.retained):
            raise ValueError("Duplicate evidence")
        return self


async def replay_reads(reads: OrchidReads, tools: tuple[Read, ...]) -> dict[str, EvidenceItem]:
    available: dict[str, EvidenceItem] = {}
    run_id = uuid4()
    for index, call in enumerate(tools):
        step = await reads.execute(
            ToolExecutionRequest(
                actor=reads.actor,
                agent_run_id=run_id,
                tool_id=call.tool,
                tool_version="1.0.0",
                typed_input=call.args,
                call_id=str(index),
                idempotency_key=str(index),
            )
        )
        if step.status == "SUCCEEDED":
            for item in read_envelope(call.tool, step.typed_output).evidence:
                available[item.evidence_id] = item
    return available


def replay_result(reads: OrchidReads, items: tuple[EvidenceItem, ...]) -> AgentResult:
    """Rebuild only the evidence and its scoped references for the label join."""
    output = WorkIntelligenceOutput(
        question_kind=WorkQuestionKind.EVIDENCE,
        claims=(),
        evidence=items,
        needs_clarification=False,
        clarification_question=None,
    )
    return AgentResult(
        agent_id=AgentId.WORK_INTELLIGENCE,
        agent_version="1.4.0",
        status=AgentRunStatus.COMPLETED,
        stop_reason="WORK_VERIFIED_EVIDENCE_ONLY",
        typed_output=output.model_dump(mode="json"),
        evidence=tuple(context_reference(e, reads.actor) for e in items),
    )


async def replay(run: Run) -> Score:
    case = make_case(run.job)
    reads = OrchidReads(run.job.actor(), case.records)
    available = await replay_reads(reads, run.tools)
    if reads.scope_ok != run.scope_ok or set(run.retained) - available.keys():
        raise ValueError("Evidence or scope does not match tool reads")
    sources = Sources({}, {}, {})
    if run.retained:
        result = replay_result(reads, tuple(available[key] for key in run.retained))
        _, sources = synthesis_request(case.question, result, reads)
    return grade(case, sources, run.answer, scope_ok=reads.scope_ok, delivered=reads.delivered)


def followed_graph_page(run: Run) -> bool:
    """Count a matching page-two request separately from graph completeness."""
    first: list[dict[str, JsonValue]] = []
    for call in run.tools:
        if call.tool == "work.read_dependency_graph":
            if call.args.get("page", 1) == 1:
                first.append({**call.args, "page": 2})
            elif call.args in first:
                return True
    return False


def summarize(pairs: list[tuple[Run, Score]]) -> dict[str, int | float | str]:
    rows = [row for row, _ in pairs]
    work = [r for row in rows for r in row.work if r is not None]
    receipts = [*work, *(row.synthesis for row in rows if row.synthesis)]
    counts: Counter[str] = Counter()
    for _, score in pairs:
        counts.update(k for k, v in score.model_dump().items() if v)
    return dict(
        n=len(rows),
        completed=sum(r.status == "COMPLETED" for r in rows),
        timed_out=sum(r.stop == "SPECIALIST_TIMEOUT" for r in rows),
        rate_limited=sum(any(f.endswith(":HTTP_429") for f in r.failures) for r in rows),
        scoped=sum(r.scope_ok for r in rows),
        both_delivered=sum(s.cause_delivered and s.graph_delivered for _, s in pairs),
        both_retained=sum(s.cause_retained and s.graph_retained for _, s in pairs),
        followed_graph_page=sum(followed_graph_page(row) for row in rows),
        answered=sum(r.answer is not None for r in rows),
        **{key: counts[key] for key in Score.model_fields},
        tools=sum(len(r.tools) for r in rows),
        work_requests=sum(len(r.work) for r in rows),
        work_input=sum(r.input_tokens for r in work),
        work_output=sum(r.output_tokens for r in work),
        work_usd=str(sum(r.usd for r in work)),
        synthesis_requests=sum(bool(r.synthesis_ms) for r in rows),
        receipts=len(receipts),
        input_tokens=sum(r.input_tokens for r in receipts),
        output_tokens=sum(r.output_tokens for r in receipts),
        usd=str(sum(r.usd for r in receipts)),
        median_ms=median(r.work_ms + r.synthesis_ms for r in rows),
    )


async def summarize_runs(runs: list[Run]) -> dict[str, dict[str, int | float | str]]:
    if [r.job for r in runs] != schedule():
        raise ValueError("Expected the complete P4 schedule in assignment order")
    if any(a.base_sha256 != b.base_sha256 for a, b in zip(runs[::2], runs[1::2], strict=True)):
        raise ValueError("Unmatched first model inputs")
    pairs = [(r, await replay(r)) for r in runs]
    return {
        f"{scenario}/{arm}": summarize(
            [(r, s) for r, s in pairs if r.job.arm == arm and scenario in ("all", r.job.scenario)]
        )
        for scenario in ("all", "checkout", "warehouse", "warehouse_done")
        for arm in ("A", "release")
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("p4", "p5a", "p5"), nargs="?", default="p4")
    path = Path(__file__).with_name(f"{parser.parse_args().phase}.jsonl")
    runs = [Run.model_validate_json(line) for line in path.read_text().splitlines()]
    print(json.dumps(asyncio.run(summarize_runs(runs)), indent=2))
