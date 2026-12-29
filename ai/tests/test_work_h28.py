"""H28. Pin a unique named task only within a complete authorized inventory."""

import json
import subprocess
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from typing import Any, cast
from unicodedata import normalize
from unittest.mock import patch
from uuid import UUID

import pytest
from pydantic import ValidationError

from evaluations.skills.ablation import work_h24 as h24
from evaluations.skills.ablation import work_h26 as h26
from evaluations.skills.ablation import work_h27 as h27
from evaluations.skills.ablation import work_h28 as h28
from tests.test_work_h24 import MODEL, TRIALS, Replay
from tests.test_work_h25 import scope_for
from work_management_ai.model_gateway.mock import MockModelGateway
from work_management_ai.runtime.contracts import AgentHandoffV2
from work_management_ai.runtime.delegation import work_delegation_output
from work_management_ai.runtime.evidence_sets import verified_work
from work_management_ai.runtime.tool_pipeline import tool_output_size_bytes
from work_management_ai.tools.delegation.contracts import DelegateAgentOutputV2, WorkAnswerRequest

REQUEST = WorkAnswerRequest.model_validate(
    {**h26.REQUEST.model_dump(), "completion_task_title": h28.TITLE}
)


@pytest.mark.parametrize("value", [" ", "", "a" * 201, 123, {"reference_id": "forged"}])
def test_invalid_title(value: object) -> None:
    with pytest.raises(ValidationError):
        WorkAnswerRequest.model_validate({**REQUEST.model_dump(), "completion_task_title": value})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("case", "done", "status"), [("last", 20, "DONE"), ("large", 55, "IN_PROGRESS")]
)
async def test_focus_survives_both_limits(case: str, done: int, status: str) -> None:
    control = await h28.handoff(case, focus=False)
    before = cast(dict[str, Any], h27.reduced(control)[1].content)
    assert not any(
        row["fields"].get("title") == h28.TITLE for row in before["typed_output"]["evidence"]
    )
    output = await h28.handoff(case, focus=True)
    assert tool_output_size_bytes(output) <= 32768
    recovered = DelegateAgentOutputV2.model_validate_json(output.model_dump_json(), strict=True)
    work = verified_work(scope_for(recovered), recovered)
    assert work and len(work.evidence) == len(control.evidence)
    (target,) = [row for row in work.evidence if row.fields.get("title") == h28.TITLE]
    (ref,) = [r for r in control.evidence if r.resource_id == target.resource_id]
    assert ref.fingerprint and ref.reference_id == work.completion_focus
    assert ref in recovered.evidence
    view = cast(dict[str, Any], h27.reduced(recovered, request=REQUEST)[1].content)
    counts = view["work_coverage"]["complete_project_status"]
    assert counts == before["work_coverage"]["complete_project_status"]
    assert counts["done"] == done and counts["total"] == len(work.evidence)
    data = view["typed_output"]
    assert len(data["evidence"]) == 12 and data["completion_focus"] == str(ref.reference_id)
    (row,) = [r for r in data["evidence"] if r["reference_id"] == data["completion_focus"]]
    assert row["fields"]["title"] == h28.TITLE and row["fields"]["status"] == status
    assert row["resource_version"] == ref.version and row["resource_id"] == str(ref.resource_id)


@pytest.mark.asyncio
async def test_pins_win_without_leaving_a_dangling_focus() -> None:
    output = await h28.handoff("last", focus=True)
    pin = str(output.evidence[0].reference_id)
    for limit in (1, 2):
        items = h27.reduced(output, request=REQUEST, limit=limit, pinned=(pin,))
        data = cast(dict[str, Any], items[1].content)["typed_output"]
        visible = {row["reference_id"] for row in data["evidence"]}
        assert len(visible) == limit and pin in visible
        if limit == 1:
            assert data["completion_focus"] == "UNVERIFIED"
        else:
            assert data["completion_focus"] in visible - {pin}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case", ["duplicate", "missing", "partial", "revoked", "fragment", "no_title"]
)
async def test_no_unverified_selection(case: str) -> None:
    work, reads = h28.prepare(case, focus=True)
    tasks = reads.records.tasks
    if case == "partial":
        # One visible match is insufficient while another page is unread.
        tasks[0].fields["title"] = h28.TITLE
        work.max_calls = 1
    elif case == "fragment":
        work.handoff = work.handoff.model_copy(update={"completion_task_title": h28.TITLE[:10]})
    elif case == "no_title":
        tasks[0].fields.pop("title")
    elif case == "duplicate":
        tasks[0].fields["title"] = normalize("NFD", h28.TITLE.upper())
    verify = reads.verify

    async def check(handoff: AgentHandoffV2) -> None:
        await verify(handoff)
        if case == "revoked" and any(r.resource_type == "TASK" for r in handoff.context_references):
            raise ValueError("WORK_CONTEXT_CHANGED")

    with patch.object(reads, "verify", side_effect=check):
        result = await work.run(MockModelGateway(fixtures={}))
    if case == "revoked":
        assert result.stop_reason == "WORK_CONTEXT_CHANGED" and not result.evidence
        assert "completion_focus" not in result.typed_output
        return
    assert result.typed_output["completion_focus"] == (
        "AMBIGUOUS" if case == "duplicate" else "UNVERIFIED"
    )
    output = work_delegation_output(work.run_id, result)
    view = cast(dict[str, Any], h27.reduced(output, request=REQUEST)[1].content)
    assert ("complete_project_status" in view["work_coverage"]) == (case != "partial")


@pytest.mark.asyncio
async def test_status_only_handoff_keeps_one_title_without_editing_source() -> None:
    work, reads = h28.prepare("large", focus=True)
    for i, task in enumerate(reads.records.tasks):
        task.fields.update(title="Đ" * 150 + str(i), status="DONE")
    reads.records.tasks[-2].fields["title"] = h28.TITLE
    result = await work.run(MockModelGateway(fixtures={}))
    output = work_delegation_output(work.run_id, result)
    assert tool_output_size_bytes(output) <= 32768 and len(output.evidence) == 60
    snapshot = verified_work(scope_for(output), output)
    assert snapshot and [r.fields["title"] for r in snapshot.evidence if "title" in r.fields] == [
        h28.TITLE
    ]
    assert all(r.fields["title"] for r in work.evidence.values())


@pytest.mark.asyncio
@pytest.mark.parametrize("duplicate", [False, True])
async def test_full_64_row_inventory_drops_assignment_before_status(duplicate: bool) -> None:
    work, reads = h28.prepare("large", focus=True)
    tasks = list(reads.records.tasks)
    for i in range(60, 64):
        uid = UUID(int=i)
        tasks.append(
            tasks[0].model_copy(
                update={
                    "resource_id": uid,
                    "resource_version": 1,
                    "evidence_id": f"TASK:{uid}:1",
                    "fields": dict(tasks[0].fields),
                }
            )
        )
    for i, task in enumerate(tasks):
        task.fields.update(title="Đ" * 150 + str(i), status="DONE")
    title = "界" * 200
    tasks[58].fields["title"] = title
    if duplicate:
        tasks[-1].fields["title"] = title
    reads.records = replace(reads.records, tasks=tuple(tasks))
    work.handoff = work.handoff.model_copy(update={"completion_task_title": title})
    result = await work.run(MockModelGateway(fixtures={}))
    output = work_delegation_output(work.run_id, result)
    assert tool_output_size_bytes(output) <= 32768 and len(output.evidence) == 64
    request = REQUEST.model_copy(update={"completion_task_title": title})
    view = cast(dict[str, Any], h27.reduced(output, request=request)[1].content)
    assert view["work_coverage"]["complete_project_status"]["done"] == 64
    assert view["work_coverage"]["complete_project_assignment"]["unknown"] == 64
    data = view["typed_output"]
    if duplicate:
        assert data["completion_focus"] == "AMBIGUOUS"
    else:
        (row,) = [r for r in data["evidence"] if r["reference_id"] == data["completion_focus"]]
        assert row["fields"]["title"] == title


@pytest.mark.parametrize("arm", ["control", "reviews", "scopes"])
def test_recorded_decisions(arm: str, monkeypatch: pytest.MonkeyPatch) -> None:
    directory = Path(__file__).resolve().parents[1] / "evaluations/skills"
    if arm == "scopes":
        scope = json.loads((directory / "work-h28-scope.json").read_text())
        monkeypatch.setattr(h26, "PROJECT_COMPLETION_RULES", scope["rules"])
        monkeypatch.setattr(WorkAnswerRequest, "model_json_schema", lambda: scope["schema"])
    cases = (
        h28.SCOPES.keys() if arm == "scopes" else h28.CASES[:2] if arm == "control" else h28.CASES
    )
    expected = {(case, i) for case in cases for i in (1, 2, 3)}
    for line in (directory / f"work-h28-{arm}.jsonl").read_text().splitlines():
        row = json.loads(line)
        case = row["case"]
        expected.remove((case, row["trial"]))
        payload = {"status": "SUCCESS", "structured_output": row["decision"]}
        response = subprocess.CompletedProcess([], 0, stdout=json.dumps(payload))
        with patch("subprocess.run", return_value=response) as run:
            result = h28.review_case(case, focus=arm != "control")
            run.assert_called_once()
        assert {**result, "trial": row["trial"], "wall_s": row["wall_s"]} == row
        if arm == "scopes":
            assert row["completion_lookup"] == (case != "scope-mixed")
            assert row["decision"].get("completion_task_title") == (
                h28.TITLE if case in ("scope-date", "scope-status") else None
            )
    assert not expected


@pytest.mark.asyncio
async def test_named_task_through_orchestrator_and_work() -> None:
    # Replay project discovery with a controlled handoff, draft and correction.
    steps = deepcopy(next(row for row in TRIALS if row["case"] == "date")["steps"][:2])
    call = steps[1]["tool_calls"][0]
    call["arguments"].update(
        objective=h28.QUESTION,
        expected_result="Project count and named task status",
        work_request=REQUEST.model_dump(mode="json"),
    )
    draft = f"Có 55/60 việc đã hoàn thành. {h28.TITLE} đã xong."
    correction = dict(
        issue="STATUS", call_id=call["call_id"], quote="đã xong.", replacement="đang làm."
    )
    for stage, final in (
        ("ModelFinalResponse", draft),
        ("WorkAnswerReview", dict(corrections=[correction])),
    ):
        steps.append(dict(stage=stage, final=final, usage=dict(input_tokens=500, output_tokens=90)))
    replay = Replay(steps)
    turn = h24.Turn("large", replay)
    turn.case_data = replace(turn.case_data, question=h28.QUESTION)
    turn.records = h28.prepare("large", focus=True)[1].records
    with patch.object(h24, "Turn", return_value=turn):
        result = await h24.run_case("large", replay, MODEL)
    assert (
        not replay.pending
        and result["answer"] == f"Có 55/60 việc đã hoàn thành. {h28.TITLE} đang làm."
    )
    assert replay.first_work
    data = replay.first_work["typed_output"]
    (row,) = [r for r in data["evidence"] if r["reference_id"] == data["completion_focus"]]
    assert row["fields"]["title"] == h28.TITLE and row["fields"]["status"] == "IN_PROGRESS"
    (child,) = turn.children
    assert child["scope_ok"] and child["tools"] == ["work.read_project_tasks"] * 3
