import csv
import json

import pytest

from work_management_ai.evaluation.investigation_scorecard import DIRECTORY, Turn
from work_management_ai.evaluation.skill_trials import SaoTurn, summarize_work

LENGTHS = {k: len(v) for k, v in json.loads((DIRECTORY / "prompts.json").read_text()).items()}


def _t16(arm: str = "t15b") -> tuple[list[Turn], list[SaoTurn]]:
    with (DIRECTORY / f"t16-{arm}.csv").open(newline="") as source:
        turns = [Turn.model_validate(row) for row in csv.DictReader(source)]
    with (DIRECTORY / f"t16-{arm}-sao-mai.csv").open(newline="") as source:
        sao = [SaoTurn.model_validate(row) for row in csv.DictReader(source)]
    return turns, sao


def test_t16_baselines() -> None:
    assert summarize_work(*_t16("v13"), LENGTHS).counts == (3, 9, 0, 2)
    assert summarize_work(*_t16("t15b"), LENGTHS).counts == (8, 8, 3, 3)


def test_incomplete_follow_is_not_a_win() -> None:
    turns, sao = _t16()
    with pytest.raises(ValueError, match="Incomplete"):
        summarize_work([t for t in turns if t.turn != 2], sao, LENGTHS)


def test_no_credit_for_unanswered_or_failed_jobs_even_with_positive_reviews() -> None:
    turns, sao = _t16()
    next(t for t in turns if t.turn == 2).stop = "MODEL_INVALID_OUTPUT"
    passes = [t for t in sao if t.both_branches == "pass"]
    passes[0].stop = "BUDGET_EXHAUSTED"
    passes[1].job = "FAILED"
    assert summarize_work(turns, sao, LENGTHS).counts == (7, 6, 1, 4)


def test_sao_mai_requires_all_fifteen_investigations() -> None:
    turns, sao = _t16()
    with pytest.raises(ValueError, match="Incomplete"):
        summarize_work(turns, sao[:-1], LENGTHS)


@pytest.mark.parametrize(
    "change",
    [
        {"pending": 1},
        {"turn": 2},
        {"prompt": "orchestrator-tool-loop.v13"},
        {"conversation": "a843c63b"},  # Same as T17 ambiguous.
        {"conversation": "691745a9"},  # Same as A2.
        {"batch": 2},  # Replaces A1 with another A2 in a different conversation.
    ],
)
def test_inconsistent_sao_measurements_fail(change: dict[str, object]) -> None:
    turns, sao = _t16()
    sao[0] = sao[0].model_copy(update=change)
    with pytest.raises(ValueError):
        summarize_work(turns, sao, LENGTHS)


def test_greeting_cannot_replace_group_b_question() -> None:
    turns, sao = _t16()
    next(t for t in sao if t.case == "B").turn = 1
    with pytest.raises(ValueError):
        summarize_work(turns, sao, LENGTHS)


def test_work_prompts_and_review_data_are_separate() -> None:
    path = DIRECTORY.parent / "skills" / "work-cases.json"
    cases = json.loads(path.read_text())
    messages = cases["prompts"]
    assert set(messages) == {"A", "B", "C"}
    assert len(messages["A"]) == len(messages["C"]) == 1
    assert messages["B"] == ["hello", *messages["A"]]
    assert messages["C"] != messages["A"]
    for case in (cases, cases["holdout"]):
        review = case["review"]
        assert review["blocker"]["status"] == "OPEN"
        assert review["blocker"]["cause"] not in json.dumps(case["prompts"], ensure_ascii=False)
        edges = review["edges"]
        assert sum(dst == review["join"] for _, dst in edges) == 2
        assert [review["join"], review["milestone"]] in edges
    assert len(cases["review"]["edges"]) == 7
    assert len(cases["holdout"]["review"]["edges"]) != 7
