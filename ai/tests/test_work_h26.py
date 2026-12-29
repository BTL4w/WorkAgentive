"""H26 controlled handoffs, scope checks and offline Antigravity decisions."""

import asyncio
import json
import subprocess
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import patch
from uuid import uuid4

import pytest
from pydantic import ValidationError

from evaluations.skills.ablation import work_h24 as h24
from evaluations.skills.ablation import work_h26 as h26
from tests.test_work_h24 import MODEL, TRIALS, Replay
from work_management_ai.agents.orchestrator.prompts.conversation_v1 import SCORE_PROMPT_VERSION
from work_management_ai.agents.orchestrator.work_projection import WorkEvidenceProjection
from work_management_ai.model_gateway.mock import MockModelGateway
from work_management_ai.model_gateway.tool_contracts import ToolCall, ToolItem
from work_management_ai.runtime.contracts import AgentHandoffV2
from work_management_ai.runtime.delegation import work_delegation_output
from work_management_ai.runtime.tool_pipeline import tool_output_size_bytes
from work_management_ai.tools.delegation.contracts import WorkAnswerRequest

DATE_TRIALS = [row for row in TRIALS if row["case"] == "date"]
RECORDS = Path(__file__).resolve().parents[1] / "evaluations/skills"


@pytest.mark.asyncio
@pytest.mark.parametrize("row", DATE_TRIALS, ids=[str(r["trial"]) for r in DATE_TRIALS])
async def test_controlled_completion_request(row: dict[str, Any]) -> None:
    # Replay discovery and delegation, changing only the typed request.
    # A fixed draft and review isolate the evidence received by the parent.
    steps = deepcopy(row["steps"][:2])
    args = steps[1]["tool_calls"][0]["arguments"]
    args["work_request"] = h26.REQUEST.model_dump(mode="json")
    for stage, final in (
        ("ModelFinalResponse", h26.DRAFTS["verified"]),
        ("WorkAnswerReview", {"corrections": list[object]()}),
    ):
        steps.append(dict(stage=stage, final=final, usage=dict(input_tokens=500, output_tokens=90)))
    replay = Replay(steps)
    result = await h24.run_case("date", replay, MODEL, work_timeout=row["handoff_seconds"] == 90)
    assert not replay.pending and result["answer"] == h26.DRAFTS["verified"]
    assert replay.first_work is not None
    coverage = replay.first_work["work_coverage"]
    assert coverage["visible_task_counts"]["done"] == 3
    assert coverage["completion_dates"] == "NOT_CHECKED_DUE_DATES_ONLY"
    (child,) = cast(list[dict[str, Any]], result["children"])
    assert child["scope_ok"] and child["observed"] == child["visible"] == 10
    assert child["tools"] == ["work.read_project_tasks"]


def test_requires_explicit_exclusive_scope() -> None:
    data = h26.REQUEST.model_dump()
    assert h26.REQUEST.completion_lookup
    for key in data.keys() - {"project_completion_only"}:
        assert not WorkAnswerRequest.model_validate({**data, key: True}).completion_lookup
    with pytest.raises(ValidationError):
        WorkAnswerRequest.model_validate({**data, "project_completion_only": "true"})
    del data["project_completion_only"]
    assert WorkAnswerRequest.model_validate(data).model_dump() == data


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["empty", "last", "large", "oversize", "partial"])
async def test_page_scope_and_history_reduction(case: str) -> None:
    work, reads = h26.prepare()
    gateway = MockModelGateway(fixtures={})
    tasks = h24.Turn("last" if case == "last" else "large", gateway).records.tasks
    if case == "empty":
        tasks = ()
    if case == "partial":
        work.max_calls = 1
    for task in tasks:
        task.fields["due_date"] = None
        if case == "oversize":
            task.fields["title"] = "T" * 150
            task.fields["description"] = "X" * 300
    reads.records = replace(reads.records, tasks=tasks)
    result = await work.run(gateway)
    assert reads.scope_ok and not result.model_attempts_used
    assert len(reads.requests) == {"last": 2, "empty": 1, "partial": 1}.get(case, 3)
    if case == "empty":
        assert result.stop_reason == "WORK_INVESTIGATION_VERIFIED" and not result.evidence
        return
    output = work_delegation_output(uuid4(), result)
    assert tool_output_size_bytes(output) <= 32768
    project = WorkEvidenceProjection.for_prompt(SCORE_PROMPT_VERSION)
    content = project("call", output.model_dump(mode="json"), output.evidence)
    view = cast(dict[str, Any], content)
    total = 20 if case == "partial" else len(tasks)
    assert len(output.evidence) == total
    if case == "oversize":
        assert result.stop_reason == "WORK_VERIFIED_EVIDENCE_ONLY"
        assert "Chưa xác minh đủ nguồn yêu cầu" not in str(result.typed_output["limitations"])
    assert view["work_coverage"]["visible_task_status"] == {"total": total, "done": 3}
    assert "visible_task_counts" not in view["work_coverage"]
    call = ToolCall(
        name="delegate_agent",
        call_id="call",
        arguments={
            "agent_id": "work_intelligence",
            "work_request": h26.REQUEST.model_dump(mode="json"),
        },
    )
    items = (
        ToolItem(kind="tool_call", call=call),
        ToolItem(kind="tool_result", call_id="call", content=content),
    )
    reduced, dropped = project.reduce(items, 12)
    assert len(dropped) == total - 12
    coverage = cast(dict[str, Any], reduced[-1].content)["work_coverage"]
    if case == "partial":
        assert result.stop_reason == "WORK_VERIFIED_EVIDENCE_ONLY"
        assert "complete_project_status" not in coverage
        assert view["work_coverage"]["unread_next_pages"]
    else:
        assert coverage["complete_project_status"] == dict(
            project_id=str(reads.records.project.resource_id), done=3, total=total
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("issue", ["revoked", "duplicate", "unknown", "project"])
async def test_reject_unverified_inventory(issue: str) -> None:
    work, reads = h26.prepare()
    tasks = reads.records.tasks
    if issue == "duplicate":
        reads.records = replace(reads.records, tasks=(*tasks, tasks[0]))
    if issue == "unknown":
        tasks[0].fields["status"] = "UNKNOWN"
    if issue == "project":
        tasks[0].fields["project_id"] = str(uuid4())
    verify = reads.verify

    async def check(handoff: AgentHandoffV2) -> None:
        await verify(handoff)
        if issue == "revoked" and any(
            r.resource_type == "TASK" for r in handoff.context_references
        ):
            raise ValueError("WORK_CONTEXT_CHANGED")

    with patch.object(reads, "verify", side_effect=check):
        result = await work.run(MockModelGateway(fixtures={}))
    assert not result.evidence and result.stop_reason == "WORK_CONTEXT_CHANGED"


@pytest.mark.asyncio
async def test_deadline_and_parent_cancellation() -> None:
    work, reads = h26.prepare()
    binding = SimpleNamespace(investigation_deadline=asyncio.get_running_loop().time() - 1)
    with patch(
        "work_management_ai.agents.work_intelligence.tool_loop.current_candidate_budget",
        return_value=binding,
    ):
        result = await work.run(MockModelGateway(fixtures={}))
    assert not reads.requests and result.stop_reason == "BUDGET_EXHAUSTED"
    assert result.budget_stop and result.budget_stop.code == "INVESTIGATION_DEADLINE_MS"
    work, reads = h26.prepare()
    with (
        patch.object(reads, "execute", side_effect=asyncio.CancelledError),
        pytest.raises(asyncio.CancelledError),
    ):
        await work.run(MockModelGateway(fixtures={}))


def test_helium_decisions(monkeypatch: pytest.MonkeyPatch) -> None:
    # Replay the exact pre-H28 scope prompt and schema while validating recorded
    # decisions with the current application contract.
    scope = json.loads((RECORDS / "work-h26-scope.json").read_text())
    monkeypatch.setattr(h26, "PROJECT_COMPLETION_RULES", scope["rules"])
    monkeypatch.setattr(WorkAnswerRequest, "model_json_schema", lambda: scope["schema"])
    records = [
        json.loads(line) for line in (RECORDS / "work-h26-reviews.jsonl").read_text().splitlines()
    ]
    expected = {(key, i) for key in (*h26.QUESTIONS, *h26.DRAFTS) for i in (1, 2, 3)}
    for row in records:
        key = row["case"]
        expected.remove((key, row["trial"]))
        payload = {"status": "SUCCESS", "structured_output": row["decision"]}
        response = subprocess.CompletedProcess([], 0, stdout=json.dumps(payload))
        with patch("subprocess.run", return_value=response) as run:
            try:
                result = h26.review_case(key)
            except h26.helium.ReviewRejected as error:
                result = error.record
            run.assert_called_once()
        assert {**result, "trial": row["trial"], "wall_s": row["wall_s"]} == row
        if key in h26.QUESTIONS:
            assert row["completion_lookup"] == (key in ("count", "date"))
        elif key == "verified":
            assert row["answer"] == h26.DRAFTS[key]
        else:
            assert row["decision"]["corrections"]
    assert not expected


@pytest.mark.asyncio
async def test_review_control_preserves_rejection_of_unbound_edits() -> None:
    records = (RECORDS / "work-h26-control.jsonl").read_text().splitlines()
    rejected = 0
    assert len(records) == 9
    for line in records:
        row = json.loads(line)
        review = await h26.review_draft(row["case"])
        decision = review.schema.model_validate(row["decision"])
        if row.get("error"):
            with pytest.raises(ValueError, match="WORK_REVIEW_UNBOUND_EDIT"):
                review.apply(decision)
            rejected += 1
        else:
            assert review.apply(decision).blocks[0].text == row["answer"]
    assert rejected == 4


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", ["set", "multiple", "no_project"])
async def test_lookup_requires_one_pinned_project(scope: str) -> None:
    work, reads = h26.prepare()
    if scope == "set":
        work.handoff = work.handoff.model_copy(update={"evidence_set_ref": uuid4()})
    elif scope == "multiple":
        work.handoff = work.handoff.model_copy(
            update={"context_references": work.handoff.context_references * 2}
        )
    else:
        work.project_scope.clear()
    with (
        patch(
            "work_management_ai.agents.work_intelligence.tool_loop.SpecialistToolLoop.run",
            side_effect=RuntimeError("ordinary investigation"),
        ) as loop,
        pytest.raises(RuntimeError, match="ordinary investigation"),
    ):
        await work.run(MockModelGateway(fixtures={}))
    loop.assert_awaited_once()
    assert not reads.requests
