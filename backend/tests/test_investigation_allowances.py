"""Integer allocation invariants for the first two-Work release."""

import pytest

from app.modules.assistant.domain.session import SessionError
from app.modules.assistant.domain.session_usage import (
    InvestigationLimits,
    investigation_allowances,
    vector,
)

POOL = {"segment_seconds": 180, "repair_per_response": 1}
WORK = InvestigationLimits(2, 1, 7, 24)
BARE = vector(
    root_model_requests=1,
    total_model_requests=5,
    total_tool_calls=4,
    handoffs=2,
    segments=2,
    active_milliseconds=360000,
)


@pytest.mark.parametrize("dimension", [key for key, value in BARE.items() if value])
def test_short_by_one(dimension: str) -> None:
    with pytest.raises(SessionError, match="BUDGET_EXHAUSTED"):
        investigation_allowances({**BARE, dimension: BARE[dimension] - 1}, POOL, (WORK, WORK))


@pytest.mark.parametrize(
    ("models", "root", "repair", "expected"),
    [
        (5, 1, 1, [2, 2]),
        (6, 2, 1, [2, 2]),
        (6, 1, 1, [3, 2]),
        (6, 2, 0, [3, 2]),
        (9, 2, 1, [4, 3]),
        (24, 8, 1, [7, 7]),
    ],
)
def test_synthesis_repair_and_remainder(
    models: int, root: int, repair: int, expected: list[int]
) -> None:
    grants = investigation_allowances(
        {
            **BARE,
            "total_model_requests": models,
            "root_model_requests": root,
            "total_tool_calls": 11,
        },
        {**POOL, "repair_per_response": repair},
        (WORK, WORK),
    )
    assert [g["total_model_requests"] for g in grants] == expected
    assert [g["total_tool_calls"] for g in grants] == [5, 4]
    assert all(g["segments"] == 1 and g["active_milliseconds"] == 180000 for g in grants)


def test_redistribute_surplus_after_one_branch_reaches_cap() -> None:
    grants = investigation_allowances(
        {**BARE, "total_model_requests": 10, "total_tool_calls": 9},
        POOL,
        (InvestigationLimits(2, 1, 2, 2), WORK),
    )
    assert [g["total_model_requests"] for g in grants] == [2, 7]
    assert [g["total_tool_calls"] for g in grants] == [2, 5]
