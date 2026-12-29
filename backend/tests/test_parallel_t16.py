"""Offline checks for the controlled-latency experiment."""

import json
from itertools import batched, product

import pytest

from tests.parallel_t0 import main
from tests.parallel_t4 import MODES
from tests.parallel_t16 import DELAYS, SHARDS, TRIALS, schedule
from tests.parallel_t16_report import RECEIPTS, Row, groups, tables


def test_matrix_alternates_adjacent_pairs() -> None:
    expected: set[tuple[str, int, int]] = set(product(MODES, DELAYS, range(1, TRIALS + 1)))
    for shard in range(SHARDS):
        runs = list(schedule(shard))
        assert len(runs) == 80
        for (case, delay, trial, enabled), second in batched(runs, 2, strict=True):
            expected.remove((case, delay, trial))
            assert enabled == (trial % 2 == 0)
            assert second == (case, delay, trial, not enabled)
    assert not expected
    for invalid in (-1, SHARDS):
        with pytest.raises(ValueError, match="invalid shard"):
            list(schedule(invalid))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("delay", "profile", "case"), [(-1, True, "work-work"), (0, True, ""), (1, False, "work-work")]
)
async def test_invalid_latency_comparison_fails_before_seeding(
    delay: int, profile: bool, case: str
) -> None:
    with pytest.raises(ValueError, match="Latency trials"):
        await main(model_delay_ms=delay, profile=profile, comparison=case)


def test_report_rejects_missing_and_duplicate_samples() -> None:
    rows: list[Row] = [
        dict(case=c, model_delay_ms=d, trial=t, enabled=e, run=i)
        for i, (c, d, t, e) in enumerate(
            product(MODES, DELAYS, range(1, TRIALS + 1), (False, True))
        )
    ]
    assert len(list(groups(rows))) == 12
    for invalid in (rows[1:], [*rows, rows[0]], [*rows[:-1], rows[0]]):
        with pytest.raises(ValueError, match="one receipt"):
            list(groups(invalid))
    rows[-1]["run"] = rows[0]["run"]
    with pytest.raises(ValueError, match="Duplicate run"):
        list(groups(rows))


def test_recorded_schedule_and_report() -> None:
    rows = [json.loads(line) for line in RECEIPTS.read_text(encoding="utf-8").splitlines()]
    assert [(r["case"], r["model_delay_ms"], r["trial"], r["enabled"]) for r in rows] == [
        run for shard in range(SHARDS) for run in schedule(shard)
    ]
    report = tables(rows)
    assert tables(rows[::-1]) == report
    document = RECEIPTS.with_suffix(".md").read_text(encoding="utf-8")
    for section in report.split("\n\n"):
        assert section in document
