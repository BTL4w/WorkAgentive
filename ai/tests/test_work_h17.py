"""Replay H17 offline. Semantic judgments are recorded separately from edit checks."""

import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from evaluations.skills.ablation import work_h15_helium as helium
from evaluations.skills.ablation import work_h17 as h17
from evaluations.skills.ablation.work_h12 import LineReview, apply_lines

ROOT = Path(__file__).resolve().parents[1] / "evaluations" / "skills"


def test_grid_keeps_one_question_and_changes_only_the_target_date_evidence() -> None:
    assert len(h17.CASES) == 12
    control = helium.command_for("unknown-date")
    for key, (state, draft) in h17.CASES.items():
        review = h17.prepare_case(key)
        args = helium.review_command(review, h17.BASE.question)
        if key == h17.CONTROL:
            assert args == control
        assert args[:-1] == control[:-1]
        prompt = args[-1]
        assert prompt.partition("<draft_id>")[0] == control[-1].partition("<draft_id>")[0]
        assert h17.BASE.question in prompt and h17.BASE.rubric not in prompt
        assert review.draft.blocks[0].text == h17.DRAFTS[draft]
        assert key not in prompt
        assert ("NOT_CHECKED_DUE_DATES_ONLY" in prompt) == (state == "unchecked")
        assert ("task.completion_date_status" in prompt) == (state != "unchecked")
        tasks = prompt.split("<tasks>")[1].split("</tasks>")[0]
        assert "| Chốt sơ đồ | DONE | 0 | READY | True | 2026-12-20 |" in tasks
        assert ("| CHECKED_NOT_RECORDED | null |" in tasks) == (state == "absent")
        assert ("| RECORDED | 2026-12-22 |" in tasks) == (state == "recorded")


def test_same_draft_cannot_reuse_decision_from_another_observation() -> None:
    records = (ROOT / "work-h15-helium-full.jsonl").read_text(encoding="utf-8").splitlines()
    row = next(r for r in map(json.loads, records) if r["case"] == h17.BASE.key)
    decision = LineReview.model_validate(row["decision"])
    with pytest.raises(ValueError, match="WORK_REVIEW_STALE_DRAFT"):
        apply_lines(h17.prepare_case("absent-due"), decision)


def test_replay_h17_with_original_h15_controls() -> None:
    recorded = (ROOT / "work-h17-dates.jsonl").read_text(encoding="utf-8").splitlines()
    controls = (ROOT / "work-h15-helium-full.jsonl").read_text(encoding="utf-8").splitlines()
    grid = [json.loads(line) for line in recorded]
    assert all(row["case"] != h17.CONTROL for row in grid)
    for row in map(json.loads, controls):
        if row["case"] == h17.BASE.key:
            grid.append({**row, "case": h17.CONTROL})
    expected = {(key, trial) for key in h17.CASES for trial in range(1, 4)}
    partial: set[tuple[str, int]] = set()
    for row in grid:
        key = row["case"]
        expected.remove((key, row["trial"]))
        payload = {"status": "SUCCESS", "structured_output": row["decision"]}
        response = subprocess.CompletedProcess([], 0, stdout=json.dumps(payload))
        with patch("subprocess.run", return_value=response) as run:
            result = h17.review_case(key)
            run.assert_called_once()
        for field in ("case", "model", "decision", "answer", "command_sha256"):
            assert result[field] == row[field]
        state, draft = h17.CASES[key]
        assert (row["answer"] == h17.DRAFTS[draft]) == (state == draft)
        if row["grade"] == "partial":
            assert row["reason"] == "unverified_absence"
            partial.add((key, row["trial"]))
        else:
            assert row["grade"] == "pass" and not row["reason"]
    assert not expected
    assert partial == {(h17.CONTROL, 3), ("unchecked-recorded", 3)}
