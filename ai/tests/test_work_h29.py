"""Named project tasks retain individual evidence and never displace required references."""

import json
import subprocess
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from typing import Any, cast
from unittest.mock import patch
from uuid import uuid4

import pytest
from pydantic import ValidationError

from evaluations.skills.ablation import work_h24 as h24
from evaluations.skills.ablation import work_h27 as h27
from evaluations.skills.ablation import work_h28 as h28
from evaluations.skills.ablation import work_h29 as h29
from tests.test_work_h24 import MODEL, TRIALS, Replay
from tests.test_work_h25 import scope_for
from work_management_ai.model_gateway.mock import MockModelGateway
from work_management_ai.runtime.contracts import AgentHandoffV2
from work_management_ai.runtime.delegation import work_delegation_output
from work_management_ai.runtime.evidence_sets import EvidenceSetError, verified_work
from work_management_ai.runtime.tool_pipeline import tool_output_size_bytes
from work_management_ai.tools.delegation.contracts import WorkAnswerRequest


@pytest.mark.parametrize("titles", [[], [" "], ["a" * 201], ["x"] * 13, [5], [{"title": "x"}]])
def test_bounded_title_selection(titles: object) -> None:
    with pytest.raises(ValidationError):
        WorkAnswerRequest.model_validate(
            {**h29.REQUEST.model_dump(), "completion_task_titles": titles}
        )


def test_do_not_accept_two_conflicting_preferences() -> None:
    with pytest.raises(ValidationError, match="CONFLICTING_TASK_TITLES"):
        WorkAnswerRequest.model_validate({**h29.REQUEST.model_dump(), "completion_task_title": "X"})


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["control", "last", "duplicate", "missing"])
async def test_visible_named_rows(case: str) -> None:
    output = await h29.handoff(case)
    request = h29.CONTROL if case == "control" else h29.REQUEST
    view = cast(dict[str, Any], h27.reduced(output, request=request)[1].content)
    counts = view["work_coverage"]["complete_project_status"]
    assert (counts["done"], counts["total"]) == (20, 24)
    data = view["typed_output"]
    rows = {row["reference_id"]: row["fields"] for row in data["evidence"]}
    assert len(rows) == 12
    if case == "control":
        assert not any(fields.get("title") == h29.TITLES[0] for fields in rows.values())
        assert rows[data["completion_focus"]]["title"] == h28.TITLE
        return
    first, second = data["completion_matches"]
    assert rows[first]["title"] == h29.TITLES[0] and rows[first]["status"] == "DONE"
    if case == "last":
        assert rows[second]["title"] == h28.TITLE and rows[second]["status"] == "DONE"
        pin = str(output.evidence[0].reference_id)
        small = h27.reduced(output, request=request, pinned=(pin,), limit=2)
        compact = cast(dict[str, Any], small[1].content)["typed_output"]
        assert {r["reference_id"] for r in compact["evidence"]} == {first, pin}
        assert compact["completion_matches"] == [first, "UNVERIFIED"]
        assert output.typed_output["completion_matches"] == [first, second]
    else:
        assert second == ("AMBIGUOUS" if case == "duplicate" else "NOT_FOUND")


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["large", "partial", "revoked"])
async def test_mixed_status_repeated_name_and_access(case: str) -> None:
    work, reads = h28.prepare("large", focus=False)
    tasks = reads.records.tasks
    titles = (h28.TITLE, str(tasks[0].fields["title"]), h28.TITLE.upper())
    work.handoff = work.handoff.model_copy(update={"completion_task_titles": titles})
    if case == "partial":
        work.max_calls = 1
    verify = reads.verify

    async def recheck(handoff: AgentHandoffV2) -> None:
        await verify(handoff)
        if case == "revoked" and any(
            ref.resource_type == "TASK" for ref in handoff.context_references
        ):
            raise ValueError("WORK_CONTEXT_CHANGED")

    with patch.object(reads, "verify", side_effect=recheck):
        result = await work.run(MockModelGateway(fixtures={}))
    assert result.model_attempts_used == 0
    if case == "revoked":
        assert not result.evidence and result.stop_reason == "WORK_CONTEXT_CHANGED"
        return
    if case == "partial":
        assert result.typed_output["completion_matches"] == ["UNVERIFIED"] * 3
        return
    output = work_delegation_output(work.run_id, result)
    assert tool_output_size_bytes(output) <= 32768 and len(output.evidence) == 60
    req = h29.REQUEST.model_copy(update={"completion_task_titles": titles})
    view = cast(dict[str, Any], h27.reduced(output, request=req)[1].content)
    data = view["typed_output"]
    first, second, repeat = data["completion_matches"]
    assert repeat == first and first != second
    rows = {row["reference_id"]: row["fields"] for row in data["evidence"]}
    assert [rows[key]["title"] for key in (first, second)] == list(titles[:2])
    assert rows[first]["status"] == "IN_PROGRESS"
    assert view["work_coverage"]["complete_project_status"]["done"] == 55


@pytest.mark.asyncio
async def test_two_tasks_through_orchestrator() -> None:
    steps = deepcopy(next(row for row in TRIALS if row["case"] == "date")["steps"][:2])
    call = steps[1]["tool_calls"][0]
    call["arguments"].update(
        objective=h29.QUESTION,
        expected_result="Completion count and both statuses",
        work_request=h29.REQUEST.model_dump(mode="json"),
    )
    draft = f"Có 20/24 việc đã hoàn thành. {h29.TITLES[0]} và {h28.TITLE} đã xong."
    for stage, final in (("ModelFinalResponse", draft), ("WorkAnswerReview", dict(corrections=[]))):
        steps.append(dict(stage=stage, final=final, usage=dict(input_tokens=500, output_tokens=90)))
    replay = Replay(steps)
    turn = h24.Turn("date", replay)
    turn.case_data = replace(turn.case_data, question=h29.QUESTION)
    turn.records = h28.prepare("last", focus=False)[1].records
    with patch.object(h24, "Turn", return_value=turn):
        result = await h24.run_case("date", replay, MODEL)
    assert not replay.pending and result["answer"] == draft
    assert replay.first_work
    data = replay.first_work["typed_output"]
    rows = {r["reference_id"]: r["fields"] for r in data["evidence"]}
    assert [rows[k]["title"] for k in data["completion_matches"]] == list(h29.TITLES)
    (child,) = turn.children
    assert child["scope_ok"] and child["tools"] == ["work.read_project_tasks"] * 2


@pytest.mark.asyncio
async def test_long_titles_do_not_displace_checked_statuses() -> None:
    work, reads = h28.prepare("large", focus=False)
    for i, task in enumerate(reads.records.tasks):
        task.fields["title"] = "界" * 198 + str(i)
    titles = tuple("界" * 198 + str(i) for i in range(12))
    work.handoff = work.handoff.model_copy(update={"completion_task_titles": titles})
    result = await work.run(MockModelGateway(fixtures={}))
    output = work_delegation_output(work.run_id, result)
    assert tool_output_size_bytes(output) <= 32768 and len(output.evidence) == 60
    request = h29.REQUEST.model_copy(update={"completion_task_titles": titles})
    view = cast(dict[str, Any], h27.reduced(output, request=request)[1].content)
    assert view["work_coverage"]["complete_project_status"]["done"] == 55
    data = view["typed_output"]
    rows = {row["reference_id"]: row["fields"] for row in data["evidence"]}
    matches = data["completion_matches"]
    assert 0 < matches.count("UNVERIFIED") < len(titles)
    for title, key in zip(titles, matches, strict=True):
        if key != "UNVERIFIED":
            assert rows[key]["title"] == title


@pytest.mark.asyncio
async def test_recovery_rejects_unbound_named_task() -> None:
    output = await h29.handoff("last")
    assert verified_work(scope_for(output), output)
    output.typed_output["completion_matches"] = [str(uuid4())]
    with pytest.raises(EvidenceSetError, match="EVIDENCE_INVALID"):
        verified_work(scope_for(output), output)


def test_recorded_h29_decisions() -> None:
    path = Path(__file__).resolve().parents[1] / "evaluations/skills/work-h29-reviews.jsonl"
    expected = {
        (case, n)
        for n in (1, 2, 3)
        for case in ("scope", "control", "last", "duplicate", "missing")
    }
    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        case = row["case"]
        expected.remove((case, row["trial"]))
        response = subprocess.CompletedProcess(
            [], 0, stdout=json.dumps({"status": "SUCCESS", "structured_output": row["decision"]})
        )
        with patch("subprocess.run", return_value=response) as run:
            result = h29.review_case(case)
            run.assert_called_once()
        assert {**result, "trial": row["trial"], "wall_s": row["wall_s"]} == row
        if case == "scope":
            assert row["completion_lookup"]
            assert row["decision"]["completion_task_titles"] == list(h29.TITLES)
        else:
            assert "20/24" in row["answer"]
