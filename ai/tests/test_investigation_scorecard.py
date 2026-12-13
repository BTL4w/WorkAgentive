import pytest

from work_management_ai.evaluation.investigation_scorecard import Turn, summarize


def _turn(number: int, conversation: str = "same") -> Turn:
    return Turn(
        batch=1,
        case="follow",
        conversation=conversation,
        turn=number,
        prompt="v16",
        job="COMPLETED",
        stop="ANSWERED",
        seconds=10 * number,
        reads=3,
        duplicates=1,
        pending=0,
        review="pass" if number == 2 else "fail",
    )


def test_answered_does_not_imply_success() -> None:
    score = summarize([_turn(1), _turn(2)], {"follow": 2})
    assert score["answered"] == 2
    assert score["passed_cases"] == 0
    assert score["cases"] == 1
    assert score["median_seconds"] == 15
    assert score["reads"] == 6 and score["duplicates"] == 2
    assert (
        summarize([_turn(1).model_copy(update={"review": "pass"}), _turn(2)], {"follow": 2})[
            "passed_cases"
        ]
        == 1
    )


@pytest.mark.parametrize(
    "rows",
    [
        [_turn(1)],
        [_turn(1), _turn(1)],
        [_turn(1), _turn(2, "other")],
        [_turn(1), _turn(2).model_copy(update={"pending": 1})],
        [_turn(1), _turn(2).model_copy(update={"prompt": "v15"})],
        [_turn(1), _turn(2).model_copy(update={"duplicates": 4})],
    ],
)
def test_incomplete_or_inconsistent_measurements_fail(rows: list[Turn]) -> None:
    with pytest.raises(ValueError):
        summarize(rows, {"follow": 2})
