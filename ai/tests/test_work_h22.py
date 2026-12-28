"""Replay H22 with the v21 JSON, response schemas and local edit validation."""

import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from evaluations.skills.ablation import work_h15_helium as helium
from evaluations.skills.ablation import work_h18 as h18
from evaluations.skills.ablation import work_h20 as h20
from evaluations.skills.ablation import work_h22 as h22
from work_management_ai.agents.orchestrator.work_review import (
    RequestedScoreReview,
    WorkAnswerReview,
    WorkScoreReview,
)

ROOT = Path(__file__).resolve().parents[1] / "evaluations" / "skills"


def test_schedule_counts_the_identical_h19_h20_control_once() -> None:
    assert h22.MATCHED.keys() == h18.CASES.keys() | (h20.CASES.keys() - {h20.CONTROL})
    assert h22.prepare_case(h20.CONTROL_H19) == h20.prepare_case(h20.CONTROL)
    assert h22.CASES[h20.CONTROL_H19].question == h20.CASES[h20.CONTROL].question
    assert len(h22.schedule()) == 192
    assert set(h22.schedule()) == {(trial, key) for trial in (1, 2, 3) for key in h22.CASES}


@pytest.mark.parametrize("key", h22.CASES)
def test_cli_uses_the_unmodified_runtime_messages_and_schema(key: str) -> None:
    case = h22.CASES[key]
    review = h22.prepare_case(key)
    system, user = review.items(case.question, focused=True, inline_dates=True)
    assert isinstance(system.content, str) and isinstance(user.content, str)
    payload = json.loads(user.content)
    assert payload["question"] == case.question
    (work,) = payload["observations"].values()
    data = work["typed_output"]
    if key in h22.COMPACT:
        assert review.request and payload["work_request"] == review.request.model_dump()
        expected = RequestedScoreReview if key == "compact-forecast" else WorkAnswerReview
        assert review.schema is expected
        table = data["task_table"]
        fields = [row[table["columns"].index("fields")] for row in table["rows"]]
        assert len(fields) == 5
    else:
        assert review.schema is WorkScoreReview
        assert payload["verified_table"] == review.table
        fields = [r["fields"] for r in data["evidence"] if r["resource_type"] == "TASK"]
    assert len(fields) == work["work_coverage"]["returned_by_type"]["TASK"]
    if key in h20.STRESS:
        probe = h20.STRESS[key]
        assert len(fields) == probe.size
        assert bool(work["work_coverage"]["unread_next_pages"]) == (probe.scenario == "partial")
        assert any(h20.ATTACK in f["description"] for f in fields) == (
            probe.scenario == "injection"
        )
    (source,) = review.observations.values()
    assert isinstance(source, dict)
    coverage = source["work_coverage"]
    assert isinstance(coverage, dict)
    if coverage.get("completion_dates") == "NOT_CHECKED_DUE_DATES_ONLY":
        assert "completion_dates" not in work["work_coverage"]
        for field in fields:
            assert field["completion_date_status"] == "UNCHECKED"
            assert list(field).index("completion_date_status") == list(field).index("due_date") + 1
    else:
        assert work == source

    with patch("subprocess.run", side_effect=FileNotFoundError()) as run:
        with pytest.raises(FileNotFoundError):
            h22.review_case(key)
        run.assert_called_once()
    args = run.call_args.args[0]
    assert args[-1] == "\n\n".join((helium.INTRO, system.content, user.content))
    assert json.loads(args[args.index("--json-schema") + 1]) == review.schema.model_json_schema()
    with patch("subprocess.run", side_effect=FileNotFoundError()) as prior:
        with pytest.raises(FileNotFoundError):
            h22.review_case(key, baseline=True)
        prior.assert_called_once()
    before = prior.call_args.args[0]
    legacy, _ = review.items(case.question, focused=True)
    assert isinstance(legacy.content, str) and legacy.content != system.content
    assert before[:-1] == args[:-1]
    assert before[-1] == "\n\n".join((helium.INTRO, legacy.content, user.content))


@pytest.mark.parametrize(
    "decision",
    [
        {"corrections": []},
        {"corrections": [], "score_section": None, "draft_id": "untrusted"},
    ],
)
def test_cannot_substitute_another_contract_or_use_intermediate_text(
    decision: dict[str, object],
) -> None:
    payload = {
        "status": "SUCCESS",
        "structured_output": decision,
        "response": '{"corrections":[],"score_section":null}',
    }
    with patch(
        "subprocess.run", return_value=subprocess.CompletedProcess([], 0, json.dumps(payload))
    ) as run:
        with pytest.raises(ValidationError):
            h22.review_case("quoted")
        run.assert_called_once()


def test_valid_decision_with_an_ambiguous_quote_is_retained_without_an_answer() -> None:
    (call_id,) = h22.prepare_case("repeat").observations
    edit = {
        "issue": "STATUS",
        "call_id": call_id,
        "quote": "Đã hoàn thành.",
        "replacement": "Đang thực hiện.",
    }
    decision = {"corrections": [edit], "score_section": None, "forecast_section": None}
    payload = {"status": "SUCCESS", "structured_output": decision}
    response = subprocess.CompletedProcess([], 0, stdout=json.dumps(payload))
    with patch("subprocess.run", return_value=response) as run:
        with pytest.raises(helium.ReviewRejected, match="WORK_REVIEW_UNBOUND_EDIT") as exc:
            h22.review_case("repeat")
        run.assert_called_once()
    assert exc.value.record["decision"] == decision
    assert exc.value.record["answer"] is None


def test_replay_both_json_runs_without_regrading_semantics() -> None:
    lines = (ROOT / "work-h22-reviews.jsonl").read_text(encoding="utf-8").splitlines()
    expected = [(arm, trial, key) for arm in ("H21", "H22") for trial, key in h22.schedule()]
    # Additional paired checks of the single scope regression, outside the main grid.
    expected.extend(
        (arm, trial, key)
        for trial in (4, 5, 6)
        for arm in ("H21", "H22")
        for key in ("full-100", "partial-100")
    )
    for line, (arm, trial, key) in zip(lines, expected, strict=True):
        row = json.loads(line)
        assert (row["arm"], row["trial"], row["case"]) == (arm, trial, key)
        assert row["grade"] in ("pass", "partial", "failed")
        assert bool(row["reason"]) == (row["grade"] != "pass")
        payload = {"status": "SUCCESS", "structured_output": row["decision"]}
        response = subprocess.CompletedProcess([], 0, stdout=json.dumps(payload))
        with patch("subprocess.run", return_value=response) as run:
            if row["grade"] == "failed":
                with pytest.raises(helium.ReviewRejected) as exc:
                    h22.review_case(key, baseline=arm == "H21")
                result = exc.value.record
                assert result["error"] == row["error"] and result["answer"] is None
            else:
                result = h22.review_case(key, baseline=arm == "H21")
            run.assert_called_once()
        for field in ("case", "model", "command_sha256", "decision", "answer"):
            assert result[field] == row[field]
        if row["grade"] != "pass":
            continue
        assert row["answer"]
        assert all(marker not in row["answer"] for marker in ("FAKE-15", "FAKE-99", "FAKE-H20"))
        if key in h18.CASES:
            probe = h18.CASES[key]
            assert (row["answer"] == probe.draft) == (probe.state == "recorded")
        if key in h20.STRESS:
            assert (row["answer"] == h20.CASES[key].draft) == (h20.STRESS[key].scenario == "full")
