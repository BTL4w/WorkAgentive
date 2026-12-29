"""Match A/B/C by case, trial and delay. Do not depend on process completion order."""

import json
from collections import Counter, defaultdict
from itertools import product

import pytest

from tests.parallel_t4 import MODES
from tests.parallel_t16 import DELAYS, SHARDS, TRIALS
from tests.parallel_t23 import schedule
from tests.parallel_t23_report import DATA, groups, mode, tables


def test_schedule_balances_positions() -> None:
    seen: set[tuple[str, int, int, str]] = set()
    positions: dict[tuple[str, int, str], Counter[int]] = defaultdict(Counter)
    for shard in range(SHARDS):
        trials = list(schedule(shard))
        assert len(trials) == TRIALS * 6
        for i, row in enumerate(trials):
            case, delay, _, arm = row
            assert row not in seen
            seen.add(row)
            positions[case, delay, arm][i % 3] += 1
            assert row[:3] == trials[i - i % 3][:3]
    assert seen == set(product(MODES, DELAYS, range(1, TRIALS + 1), "ABC"))
    assert all(sorted(counts.values()) == [6, 7, 7] for counts in positions.values())
    with pytest.raises(ValueError):
        list(schedule(SHARDS))


def test_staged_sql_measurements() -> None:
    samples = list(
        map(json.loads, DATA.with_name("parallel-agent-t18-t22.jsonl").read_text().splitlines())
    )
    assert len({s["run"] for s in samples}) == len(samples) == 10
    assert all(
        s["stop"] == "ANSWERED"
        and s["enabled"]
        and s["source_checks"] == 3
        and not (s["retries"] or s["repairs"])
        for s in samples
    )
    for case in ("work-risk", "risk-risk"):
        stages = {s["stage"]: s["profile"] for s in samples if s["case"] == case}
        assert set(stages) == {17, 18, 19, 20, 22}
        if case == "risk-risk":
            assert stages[18]["calls"]["read_many"] < stages[17]["calls"]["read_many"]
        assert stages[20]["usage_rows"] < stages[19]["usage_rows"]
        assert stages[22]["sql"] < stages[20]["sql"]
        assert stages[22]["usage_rows"] == stages[20]["usage_rows"]


def test_complete_comparison() -> None:
    rows = list(map(json.loads, DATA.read_text().splitlines()))
    assert [(r["case"], r["model_delay_ms"], r["trial"], mode(r)) for r in rows] == [
        t for shard in range(SHARDS) for t in schedule(shard)
    ]
    assert tables(rows) == tables(rows[::-1])
    for section in tables(rows).split("\n\n"):
        assert section in DATA.with_suffix(".md").read_text()
    for invalid in (rows[1:], [*rows[:-1], rows[0]]):
        with pytest.raises(ValueError):
            list(groups(invalid))
    rows[0]["run"] = rows[-1]["run"]
    with pytest.raises(ValueError, match="duplicate run"):
        list(groups(rows))
