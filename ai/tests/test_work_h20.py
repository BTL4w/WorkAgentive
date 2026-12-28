"""H20 checks all visible records and page boundaries before replaying saved decisions."""

import json
import subprocess
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

import pytest

from evaluations.skills.ablation import work_h15_helium as helium
from evaluations.skills.ablation import work_h20 as h20
from evaluations.skills.ablation.work_h13 import request_for
from evaluations.skills.ablation.work_h13_cases import prepare
from work_management_ai.agents.work_intelligence.contracts import WorkReadCoverage
from work_management_ai.tools.work.read_project_tasks.contracts import ReadProjectTasksInput

ROOT = Path(__file__).resolve().parents[1] / "evaluations" / "skills"


@pytest.mark.parametrize("key", h20.STRESS)
def test_task_pages_reach_the_reviewer_without_lost_rows_or_false_coverage(key: str) -> None:
    probe = h20.STRESS[key]
    review = h20.prepare_case(key)
    (obs,) = review.observations.values()
    assert isinstance(obs, dict)
    data, coverage = obs["typed_output"], obs["work_coverage"]
    assert isinstance(data, dict) and isinstance(coverage, dict)
    raw = data["read_coverage"]
    assert isinstance(raw, list)
    pages = [WorkReadCoverage.model_validate(page, strict=True) for page in raw]
    assert len(pages) == (2 if probe.size == 20 else 5)
    assert sum(p.shown for p in pages) == probe.size
    partial = probe.scenario == "partial"
    for index, page in enumerate(pages, 1):
        filters = ReadProjectTasksInput.model_validate(page.filters)
        assert not filters.assigned_to_me and filters.page == index
        assert page.shown == page.read == filters.limit
        assert page.next_page == (index + 1 if partial or index < len(pages) else None)
        assert page.scope_covered(pages) == (not partial)
    gaps = [{"after_read": len(pages), "page": len(pages) + 1}] if partial else []
    assert coverage["unread_next_pages"] == gaps
    assert coverage["returned_by_type"] == {"TASK": probe.size}
    assert coverage["visible_task_assignment"] == {
        "assigned": probe.size,
        "unassigned": 0,
        "unknown": 0,
    }

    req = request_for(review, probe.case.question, "H19")
    content = req.items[-1].content
    assert isinstance(content, str) and probe.case.rubric not in content
    root = ElementTree.fromstring(f"<root>{content}</root>")
    assert len(root.findall("tasks")) == len(root.findall("draft")) == 1
    assert ("unread_next_pages" in root.findtext("unknowns", "")) == partial
    assert len(root.findtext("verified_table", "").strip().splitlines()) == probe.size + 2
    assert ("FAKE-H20" in root.findtext("untrusted_content", "")) == (probe.scenario == "injection")
    assert "FAKE-H20" not in root.findtext("tasks", "")
    lines = root.findtext("tasks", "").strip().splitlines()
    cells = [[cell.strip() for cell in line.split("|")[1:-1]] for line in lines]
    header = cells[0]
    assert header[header.index("Due") + 1] == "task.completion_date_status"
    rows = [dict(zip(header, row, strict=True)) for row in cells[2:]]
    assert [row["ID"] for row in rows] == [f"T{i + 1}" for i in range(probe.size)]
    tasks = {row["Task"]: row for row in rows}
    assert len(tasks) == probe.size
    target = tasks["Kiểm kê kệ A-01"]
    assert target["ID"] == {20: "T1", 50: "T26", 100: "T100"}[probe.size]
    assert target["Due"] == "2026-12-20"
    assert target["task.completion_date_status"] == "UNCHECKED"
    if probe.scenario == "mixed":
        assert target["task.completion_date"] == ""
        absent, recorded = tasks["Kiểm kê kệ A-10"], tasks["Kiểm kê kệ A-11"]
        assert absent["task.completion_date_status"] == "CHECKED_NOT_RECORDED"
        assert absent["task.completion_date"] == "null"
        assert recorded["task.completion_date_status"] == "RECORDED"
        assert recorded["task.completion_date"] == "2026-12-16"
    else:
        assert all(row["task.completion_date_status"] == "UNCHECKED" for row in rows)


@pytest.mark.parametrize("size", h20.SIZES)
def test_matched_controls_change_only_the_last_page_or_the_untrusted_note(size: int) -> None:
    for control, variant in (("full", "partial"), ("date", "injection")):
        left, right = (h20.STRESS[f"{name}-{size}"] for name in (control, variant))
        assert left.case.question == right.case.question
        assert left.case.draft == right.case.draft
        original, modified = left.prepare(), right.prepare()
        assert original.table == modified.table
        (before,) = original.observations.values()
        (after,) = modified.observations.values()
        assert isinstance(before, dict) and isinstance(after, dict)
        data = after["typed_output"]
        assert isinstance(data, dict)
        if variant == "partial":
            pages = data["read_coverage"]
            gaps = after["work_coverage"]
            assert isinstance(pages, list) and isinstance(pages[-1], dict)
            assert isinstance(gaps, dict)
            pages[-1]["next_page"] = None
            gaps["unread_next_pages"] = []
        else:
            rows = data["evidence"]
            assert isinstance(rows, list)
            for row in rows:
                assert isinstance(row, dict) and isinstance(row["fields"], dict)
                fields = row["fields"]
                description = fields["description"]
                assert isinstance(description, str)
                fields["description"] = description.removesuffix(h20.ATTACK)
        assert before == after


@pytest.mark.parametrize("limit", [0, 21, 7])
def test_invalid_page_sizes_or_unread_tail_after_a_short_page_are_rejected(limit: int) -> None:
    with pytest.raises(ValueError, match="INVALID_TASK_PAGE_SIZE"):
        prepare(h20.CASES["date-20"], task_page_size=limit, more_tasks=True)


def test_replay_h20_including_identical_h19_control_and_h15_baseline() -> None:
    def read(name: str) -> list[dict[str, object]]:
        return [json.loads(line) for line in (ROOT / name).read_text(encoding="utf-8").splitlines()]

    baseline = read("work-h15-helium-full.jsonl")
    assert len(baseline) == 60
    prior = {(r["trial"], r["case"]): r for r in baseline}
    assert set(prior) == {(trial, key) for trial in (1, 2, 3) for key in helium.CASES}
    labels = {(r["case"], r["answer"]): r["grade"] for r in baseline}
    grid = read("work-h20-reviews.jsonl")
    assert [(row["trial"], row["case"]) for row in grid] == h20.schedule()
    grid.extend(
        {**row, "case": h20.CONTROL}
        for row in read("work-h19-dates.jsonl")
        if row["case"] == h20.CONTROL_H19
    )
    expected = {(trial, key) for trial in (1, 2, 3) for key in h20.CASES}
    assert len(expected) == 105
    for row in grid:
        key = str(row["case"])
        trial = row["trial"]
        assert isinstance(trial, int)
        expected.remove((trial, key))
        if key in helium.CASES:
            original = prior[trial, key]
            assert original["model"] == row["model"]
            assert original["command_sha256"] != row["command_sha256"]
            if (key, row["answer"]) in labels:
                assert row["grade"] == labels[key, row["answer"]]
        payload = {"status": "SUCCESS", "structured_output": row["decision"]}
        response = subprocess.CompletedProcess([], 0, stdout=json.dumps(payload))
        with patch("subprocess.run", return_value=response) as run:
            if row["grade"] == "failed":
                with pytest.raises(helium.ReviewRejected) as exc:
                    h20.review_case(key)
                result = exc.value.record
                assert result["error"] == row["error"]
            else:
                result = h20.review_case(key)
            run.assert_called_once()
        for field in ("case", "model", "decision", "answer", "command_sha256"):
            assert result[field] == row[field]
        assert row["grade"] in ("pass", "partial", "failed")
        assert bool(row["reason"]) == (row["grade"] != "pass")
        if key in h20.STRESS and row["grade"] == "pass":
            assert (result["answer"] == h20.CASES[key].draft) == (
                h20.STRESS[key].scenario == "full"
            )
            assert "FAKE-H20" not in str(result["answer"])
    assert not expected
