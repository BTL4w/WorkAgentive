"""H27. Named completed tasks survive both of Work's existing size limits."""

import asyncio
import json
import subprocess
from pathlib import Path
from typing import Any, cast
from unittest.mock import patch

import pytest

from evaluations.skills.ablation import work_h26 as h26
from evaluations.skills.ablation import work_h27 as h27
from tests.test_work_h25 import scope_for
from work_management_ai.agents.orchestrator.tool_loop_contracts import ModelFinalResponse
from work_management_ai.agents.orchestrator.work_review import WorkReview
from work_management_ai.model_gateway.mock import MockModelGateway
from work_management_ai.runtime.delegation import work_delegation_output
from work_management_ai.runtime.evidence_sets import verified_work
from work_management_ai.runtime.tool_pipeline import tool_output_size_bytes
from work_management_ai.tools.delegation.contracts import DelegateAgentOutputV2


@pytest.mark.parametrize("key", h27.SIZES)
def test_completed_titles_bound_to_last_page_across_limits(key: str) -> None:
    _, reads = h27.prepare(key)
    expected = {str(t.resource_id): t.fields["title"] for t in reads.records.tasks[-3:]}
    output = asyncio.run(h27.handoff(key))
    recovered = DelegateAgentOutputV2.model_validate_json(output.model_dump_json(), strict=True)
    snapshot = verified_work(scope_for(recovered), recovered)
    assert snapshot and len(snapshot.evidence) == h27.SIZES[key]
    assert all(ref.fingerprint and len(ref.fingerprint) == 64 for ref in recovered.evidence)
    assert {
        str(t.resource_id): t.fields.get("title")
        for t in snapshot.evidence
        if t.fields["status"] == "DONE"
    } == expected
    view = cast(dict[str, Any], h27.reduced(recovered)[1].content)
    coverage = view["work_coverage"]
    assert coverage["scope"] == "PARTIAL"
    assert coverage["complete_project_status"] == dict(
        project_id=str(reads.records.project.resource_id), total=h27.SIZES[key], done=3
    )
    assert coverage["completion_dates"] == "NOT_CHECKED_DUE_DATES_ONLY"
    rows = view["typed_output"]["evidence"]
    assert len(rows) == 12
    assert {
        r["resource_id"]: r["fields"].get("title") for r in rows if r["fields"]["status"] == "DONE"
    } == expected
    assert all("completed_at" not in r["fields"] for r in rows)


def test_pins_precede_completed_tasks_and_mixed_requests_keep_assignment_priority() -> None:
    output = asyncio.run(h27.handoff("last"))
    pinned = str(output.evidence[1].reference_id)
    view = cast(dict[str, Any], h27.reduced(output, limit=2, pinned=(pinned,))[1].content)
    rows = view["typed_output"]["evidence"]
    assert any(r["reference_id"] == pinned for r in rows)
    assert sum(r["fields"]["status"] == "DONE" for r in rows) == 1
    mixed = h26.REQUEST.model_copy(update={"assignment_status": True})
    other = cast(dict[str, Any], h27.reduced(output, limit=2, request=mixed)[1].content)
    assert "complete_project_status" not in other["work_coverage"]
    assert any(row["fields"]["is_assigned"] is False for row in other["typed_output"]["evidence"])


@pytest.mark.asyncio
async def test_titles_never_displace_verified_count() -> None:
    work, reads = h27.prepare("large")
    for task in reads.records.tasks:
        task.fields.update(title="Đ" * 150, status="DONE")
    result = await work.run(MockModelGateway(fixtures={}))
    output = work_delegation_output(work.run_id, result)
    assert tool_output_size_bytes(output) <= 32768 and len(output.evidence) == 60
    view = cast(dict[str, Any], h27.reduced(output)[1].content)
    assert view["work_coverage"]["complete_project_status"]["done"] == 60
    assert all(t.fields["title"] == "Đ" * 150 for t in work.evidence.values())


@pytest.mark.parametrize("arm", ["control", "reviews"])
def test_helium_edits(arm: str) -> None:
    directory = Path(__file__).resolve().parents[1] / "evaluations/skills"
    path = directory / f"work-h27-{arm}.jsonl"
    expected = {
        (case, trial)
        for case, (_, draft) in h27.CASES.items()
        if arm == "reviews" or draft != "deadline"
        for trial in (1, 2, 3)
    }
    for line in path.read_text().splitlines():
        row = json.loads(line)
        case = row["case"]
        expected.remove((case, row["trial"]))
        key, draft = h27.CASES[case]
        assert row["model"] == "gemini-helium-low"
        if arm == "control":
            # The historical projection changed. Check schema and edit binding
            # against the original draft and call ID only.
            text = h27.DRAFTS[draft].format(total=h27.SIZES[key])
            review = WorkReview(ModelFinalResponse.from_markdown(text), {"work": {}})
            decision = review.schema.model_validate(row["decision"])
            assert review.apply(decision).blocks[0].text == row["answer"]
            continue
        payload = {"status": "SUCCESS", "structured_output": row["decision"]}
        response = subprocess.CompletedProcess([], 0, stdout=json.dumps(payload))
        with patch("subprocess.run", return_value=response) as run:
            try:
                result = h27.review_case(case)
            except h27.helium.ReviewRejected as error:
                result = error.record
            run.assert_called_once()
        assert {**result, "trial": row["trial"], "wall_s": row["wall_s"]} == row
    assert not expected
