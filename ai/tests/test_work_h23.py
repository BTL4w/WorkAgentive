"""Check the H23 inputs, Work byte boundary, matched controls and decision replay."""

import json
import subprocess
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import pytest

from evaluations.skills.ablation import work_h15_helium as helium
from evaluations.skills.ablation import work_h23 as h23
from work_management_ai.agents.orchestrator.work_review import WorkAnswerReview
from work_management_ai.agents.work_intelligence.contracts import (
    WORK_EVIDENCE_LIMIT,
    WorkIntelligenceOutput,
)
from work_management_ai.runtime.tool_pipeline import tool_output_limit, tool_output_size_bytes
from work_management_ai.tools.work.read_project_tasks.contracts import ReadProjectTasksInput

ROOT = Path(__file__).resolve().parents[1] / "evaluations" / "skills"


@pytest.mark.parametrize("size", h23.SIZES)
@pytest.mark.parametrize("scope", h23.SCOPES)
def test_task_pages_and_both_reviewer_views(size: int, scope: h23.Scope) -> None:
    probe = h23.Probe(size, scope, False)
    result = probe.handoff()
    data = WorkIntelligenceOutput.model_validate_json(json.dumps(result.typed_output), strict=True)
    pages = data.read_coverage
    assert sum(p.read for p in pages) == size <= WORK_EVIDENCE_LIMIT
    count = len(data.evidence)
    assert sum(p.shown for p in pages) == count
    assert sum(p.omitted for p in pages) == size - count
    shown = {row.resource_id for row in data.evidence}
    assert len(shown) == count and shown == {ref.resource_id for ref in result.evidence}
    records = probe.records()
    for i, page in enumerate(pages, 1):
        filters = ReadProjectTasksInput.model_validate(page.filters)
        assert filters.project_id == h23.PROJECT and not filters.assigned_to_me
        assert filters.page == i and filters.limit == page.read
        expected = records[(i - 1) * page.read : i * page.read]
        assert sum(row.resource_id in shown for row in expected) == page.shown
        more = i < len(pages) or scope == "partial"
        assert page.next_page == (i + 1 if more else None)
        # Exhausting the cursor alone does not guarantee every row is visible.
        assert page.scope_covered(pages) == (scope != "partial")
    assert all(row.fields["is_assigned"] is True for row in data.evidence)
    assert tool_output_limit(result) == 32_768
    if scope == "omitted":
        assert count < size
        assert records[0].fields["is_assigned"] is False and records[0].resource_id not in shown
        assert tool_output_size_bytes(result) <= tool_output_limit(result)
        larger = probe.result(count + 1)
        assert tool_output_size_bytes(larger) > tool_output_limit(larger)
    else:
        assert count == size
        assert (tool_output_size_bytes(result) <= tool_output_limit(result)) == (size == 20)

    raw = probe.prepare()
    compact = replace(probe, compact=True).prepare()
    assert raw.draft == compact.draft
    assert raw.schema is compact.schema is WorkAnswerReview
    assert raw.request == compact.request == h23.REQUEST
    views: list[object] = []
    for review in (raw, compact):
        content = review.items(h23.QUESTION, focused=True, inline_dates=True)[1].content
        assert isinstance(content, str)
        payload = json.loads(content)
        assert payload["work_request"] == h23.REQUEST.model_dump()
        assert payload["question"] == h23.QUESTION
        assert "verified_table" not in payload
        work = payload["observations"]["call-work"]
        coverage = work["work_coverage"]
        assert coverage["visible_task_assignment"] == {
            "assigned": count,
            "unassigned": 0,
            "unknown": 0,
        }
        assert coverage["reads_with_omissions"] == [
            i for i, page in enumerate(pages, 1) if page.omitted
        ]
        gaps = [{"after_read": len(pages), "page": len(pages) + 1}] if scope == "partial" else []
        assert coverage["unread_next_pages"] == gaps
        rows = work["typed_output"]["evidence"]
        assert len(rows) == count
        assert all(row["fields"]["completion_date_status"] == "UNCHECKED" for row in rows)
        if review is compact:
            stamp = coverage.pop("all_rows_observed_at")
            for row in rows:
                assert "observed_at" not in row and "evidence_id" not in row
                row["observed_at"] = stamp
                row["evidence_id"] = f"TASK:{row['resource_id']}:{row['resource_version']}"
        views.append(payload)
    assert views[0] == views[1]


@pytest.mark.parametrize("size", h23.SIZES)
def test_only_the_last_cursor_changes_before_projection(size: int) -> None:
    control = h23.Probe(size, "full", False).handoff()
    partial = h23.Probe(size, "partial", False).handoff()
    pages = partial.typed_output["read_coverage"]
    assert isinstance(pages, list) and isinstance(pages[-1], dict)
    pages[-1]["next_page"] = None
    assert partial == control


@pytest.mark.parametrize("key", h23.FOLLOW_UP)
def test_follow_up_changes_only_the_system_instructions(key: str) -> None:
    review = h23.CASES[key].prepare()
    system, user = review.items(h23.QUESTION, focused=True, inline_dates=True)
    assert isinstance(system.content, str) and isinstance(user.content, str)
    commands: list[list[str]] = []
    for baseline in (True, False):
        with patch("subprocess.run", side_effect=FileNotFoundError()) as run:
            with pytest.raises(FileNotFoundError):
                h23.review_case(key, baseline=baseline)
            run.assert_called_once()
        commands.append(run.call_args.args[0])
    before, after = commands
    assert after == helium.structured_command((system, user), review.schema)
    assert before[:-1] == after[:-1] and before[-1] != after[-1]
    assert before[-1].endswith(user.content)
    without_assignment = replace(
        review, request=h23.REQUEST.model_copy(update={"assignment_status": False})
    )
    original, _ = without_assignment.items(h23.QUESTION, focused=True, inline_dates=True)
    assert before == helium.structured_command((original, user), review.schema)


def test_replay_all_h23_decisions() -> None:
    lines = (ROOT / "work-h23-reviews.jsonl").read_text(encoding="utf-8").splitlines()
    grid = [("H22", trial, key) for trial, key in h23.schedule()]
    assert len(grid) == len(set(grid)) == 72
    grid.extend(("H23", trial, key) for trial in (1, 2, 3) for key in h23.FOLLOW_UP)
    for line, (arm, trial, key) in zip(lines, grid, strict=True):
        row = json.loads(line)
        assert (row["arm"], row["trial"], row["case"]) == (arm, trial, key)
        assert row["grade"] in ("pass", "partial", "failed")
        assert bool(row["reason"]) == (row["grade"] != "pass")
        payload = {"status": "SUCCESS", "structured_output": row["decision"]}
        response = subprocess.CompletedProcess([], 0, stdout=json.dumps(payload))
        with patch("subprocess.run", return_value=response) as run:
            if row["grade"] == "failed":
                with pytest.raises(helium.ReviewRejected) as exc:
                    h23.review_case(key, baseline=arm == "H22")
                result = exc.value.record
                assert result["error"] == row["error"] and result["answer"] is None
            else:
                result = h23.review_case(key, baseline=arm == "H22")
            run.assert_called_once()
        for field in ("case", "model", "command_sha256", "decision", "answer"):
            assert result[field] == row[field]
        if row["grade"] == "pass":
            probe = h23.CASES[key]
            assert (row["answer"] == probe.prepare().draft.blocks[0].text) == (
                probe.scope == "full"
            )
