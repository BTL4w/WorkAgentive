"""Offline checks for the standalone synthetic review command."""

import json
import subprocess
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from evaluations.skills.ablation.work_h12 import LineReview
from evaluations.skills.ablation.work_h15_helium import CASES, MODEL, command_for, review_case

ROOT = Path(__file__).resolve().parents[1] / "evaluations" / "skills"


def test_helium_command_scopes_reviews_to_synthetic_inputs() -> None:
    for key, case in CASES.items():
        args = command_for(key)
        assert args[:3] == ["agy", "--model", "gemini-helium-low"]
        assert "--disable-slash-commands" in args
        assert "--dangerously-skip-permissions" not in args
        assert json.loads(args[args.index("--json-schema") + 1]) == LineReview.model_json_schema()
        assert args[-2] == "-p"
        assert case.question in args[-1] and case.rubric not in args[-1]
    with pytest.raises(KeyError):
        command_for("unregistered")


@pytest.mark.parametrize(
    "payload",
    [
        {"status": "SUCCESS", "response": "{}"},
        {"status": "SUCCESS", "structured_output": {"corrections": []}},
        {"status": "ERROR", "structured_output": {}},
    ],
)
def test_helium_invalid_result_has_no_fallback(payload: dict[str, object]) -> None:
    with patch("subprocess.run") as run:
        run.return_value = subprocess.CompletedProcess([], 0, stdout=json.dumps(payload))
        with pytest.raises(ValidationError):
            review_case("quoted")
        run.assert_called_once()


@pytest.mark.parametrize("error", [FileNotFoundError(), subprocess.TimeoutExpired("agy", 110)])
def test_helium_cli_failure_stops_the_review(error: Exception) -> None:
    with patch("subprocess.run", side_effect=error) as run:
        with pytest.raises(type(error)):
            review_case("quoted")
        run.assert_called_once()


def test_helium_uses_final_decision_and_rejects_stale_draft() -> None:
    recorded = (ROOT / "work-h15-helium.jsonl").read_text(encoding="utf-8").splitlines()
    row = next(item for item in map(json.loads, recorded) if item["model"] == MODEL)
    payload = {"status": "SUCCESS", "response": "invalid", "structured_output": row["decision"]}
    with patch("subprocess.run") as run:
        run.return_value = subprocess.CompletedProcess([], 0, stdout=json.dumps(payload))
        result = review_case(row["case"])
        assert result["answer"] == row["answer"]
        assert result["decision"] == row["decision"]
        assert run.call_args.kwargs["timeout"] == 110
        assert not Path(run.call_args.kwargs["cwd"]).exists()
        with pytest.raises(ValueError, match="WORK_REVIEW_STALE_DRAFT"):
            review_case("partial" if row["case"] != "partial" else "join")


def test_replay_full_helium_grid() -> None:
    recorded = (ROOT / "work-h15-helium-full.jsonl").read_text(encoding="utf-8").splitlines()
    schedule = [(key, trial) for trial in (1, 2, 3) for key in CASES]
    for line, (key, trial) in zip(recorded, schedule, strict=True):
        row = json.loads(line)
        assert (row["case"], row["trial"], row["model"]) == (key, trial, MODEL)
        args = command_for(key)
        encoded = json.dumps(args, ensure_ascii=False).encode()
        assert row["command_sha256"] == sha256(encoded).hexdigest()
        payload = {"status": "SUCCESS", "structured_output": row["decision"]}
        response = subprocess.CompletedProcess(args, 0, stdout=json.dumps(payload))
        with patch("subprocess.run", return_value=response):
            replayed = review_case(key)
        assert replayed["answer"] == row["answer"]
        assert sha256((key + "\n" + row["answer"]).encode()).hexdigest()[:10] == row["id"]
        assert row["grade"] == ("partial" if row["reason"] else "pass")
