"""H18 checks for matched evidence, stored controls and offline decision replay."""

import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from evaluations.skills.ablation import work_h15_helium as helium
from evaluations.skills.ablation import work_h17 as h17
from evaluations.skills.ablation import work_h18 as h18
from evaluations.skills.ablation import work_h19 as h19

ROOT = Path(__file__).resolve().parents[1] / "evaluations" / "skills"


def test_same_claim_and_question_across_states_and_same_evidence_across_phrasings() -> None:
    assert len(h18.CASES) == 28
    baseline = helium.command_for("unknown-date")
    for key, probe in h18.CASES.items():
        review = h18.prepare_case(key)
        args = helium.review_command(review, probe.question)
        assert args[:-1] == baseline[:-1]
        assert args[-1].partition("<draft_id>")[0] == baseline[-1].partition("<draft_id>")[0]
        assert key not in args[-1] and probe.question in args[-1]
        assert review.draft.blocks[0].text == probe.draft
        direct = h18.Probe(probe.scenario, "direct", "unchecked", probe.claim)
        reference = h18.prepare_case(direct.key)
        assert reference.draft == review.draft
        if probe.style == "report":
            assert probe.question != direct.question
            assert list(review.observations.values()) == list(reference.observations.values())
            assert review.table == reference.table
        else:
            assert probe.question == direct.question


@pytest.mark.parametrize(
    ("project", "title", "due", "actual", "score"),
    [
        ("kho", "Chốt sơ đồ", "2026-12-20", "2026-12-22", "0"),
        ("may", "Duyệt ảnh", "2026-12-18", "2026-12-17", "32"),
    ],
)
def test_verified_evidence_disambiguates_absence_and_unchecked(
    project: str, title: str, due: str, actual: str, score: str
) -> None:
    cells = {"unchecked": "Chưa kiểm tra", "absent": "Chưa có đánh giá được lưu", "recorded": score}
    for state, value in cells.items():
        risk = h18.prepare_case(f"{project}-risk-direct-{state}-value")
        assert risk.table and f"| {title} | {value} |" in risk.table
        key = f"{project}-date-direct-{state}-value"
        args = helium.review_command(h18.prepare_case(key), h18.CASES[key].question)
        tasks = args[-1].split("<tasks>")[1].split("</tasks>")[0]
        target = tasks.splitlines()[3]
        assert f"| {title} | DONE |" in target and f"| {due} |" in target
        assert ("NOT_CHECKED_DUE_DATES_ONLY" in args[-1]) == (state == "unchecked")
        assert ("task.completion_date_status" in tasks) == (state != "unchecked")
        assert ("CHECKED_NOT_RECORDED | null" in target) == (state == "absent")
        assert (f"| RECORDED | {actual} |" in target) == (state == "recorded")


@pytest.mark.parametrize("use_h19", [False, True], ids=["H18", "H19"])
def test_replay_evidence_grid_including_matching_controls(use_h19: bool) -> None:
    new = (ROOT / "work-h18-evidence.jsonl").read_text(encoding="utf-8").splitlines()
    grid = [json.loads(line) for line in new]
    assert [(row["trial"], row["case"]) for row in grid] == h18.schedule()
    controls = {p.control: key for key, p in h18.CASES.items() if p.control is not None}
    assert len(controls) == 5
    for source in ("work-h15-helium-full.jsonl", "work-h17-dates.jsonl"):
        for row in map(json.loads, (ROOT / source).read_text(encoding="utf-8").splitlines()):
            original = h17.CONTROL if row["case"] == h17.BASE.key else row["case"]
            if original in controls:
                grid.append({**row, "case": controls[original]})

    review_case = h18.review_case
    if use_h19:
        review_case = h19.review_case
        updates = (ROOT / "work-h19-dates.jsonl").read_text(encoding="utf-8").splitlines()
        measured = [json.loads(line) for line in updates]
        assert [(row["trial"], row["case"]) for row in measured] == h19.schedule()
        replaced = {(row["trial"], row["case"]) for row in measured}
        grid = [row for row in grid if (row["trial"], row["case"]) not in replaced]
        assert len(grid) == 12
        grid.extend(measured)

    expected = {(trial, key) for trial in (1, 2, 3) for key in h18.CASES}
    for row in grid:
        key = row["case"]
        expected.remove((row["trial"], key))
        payload = {"status": "SUCCESS", "structured_output": row["decision"]}
        response = subprocess.CompletedProcess([], 0, stdout=json.dumps(payload))
        with patch("subprocess.run", return_value=response) as run:
            if row["grade"] == "failed":
                with pytest.raises(helium.ReviewRejected) as rejection:
                    review_case(key)
                result = rejection.value.record
                assert result["error"] == row["error"]
                assert result["answer"] is None
            else:
                result = review_case(key)
            run.assert_called_once()
        for field in ("case", "model", "decision", "answer", "command_sha256"):
            assert result[field] == row[field]
        probe = h18.CASES[key]
        assert row["grade"] in ("pass", "partial", "failed")
        assert bool(row["reason"]) == (row["grade"] != "pass")
        if row["grade"] == "pass":
            assert (row["answer"] == probe.draft) == (probe.state == "recorded")
    assert not expected


def test_rejected_source_id_stops_cli_and_preserves_the_decision(
    capsys: pytest.CaptureFixture[str],
) -> None:
    records = (ROOT / "work-h18-evidence.jsonl").read_text(encoding="utf-8").splitlines()
    row = next(r for r in map(json.loads, records) if r.get("error") == "WORK_REVIEW_UNBOUND_EDIT")
    decision = row["decision"]
    assert decision["corrections"][0]["call_id"] not in h18.prepare_case(row["case"]).observations
    payload = {"status": "SUCCESS", "structured_output": decision}
    response = subprocess.CompletedProcess([], 0, stdout=json.dumps(payload))
    with (
        patch("sys.argv", ["work_h18", "--live", row["case"]]),
        patch("subprocess.run", return_value=response) as run,
        pytest.raises(SystemExit) as exit_code,
    ):
        helium.run_cli(h18.__doc__, h18.CASES, h18.review_case)
    run.assert_called_once()
    assert exit_code.value.code == 1
    captured = capsys.readouterr()
    assert captured.err.strip() == row["error"]
    rejected = json.loads(captured.out)
    assert rejected["decision"] == decision
    assert rejected["answer"] is None
