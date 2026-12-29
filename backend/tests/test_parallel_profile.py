"""Validate the profiler offline, without a PostgreSQL instance or a provider."""

import json
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

from tests.parallel_profile import PHASES, covered_ms, profile_worker
from tests.parallel_t4 import MODES


def test_coverage_counts_each_instant_once() -> None:
    assert covered_ms([]) == 0
    # Unordered, nested, overlapping, touching and disjoint calls.
    assert covered_ms([(3, 5), (1, 4), (2, 3), (5, 6), (8, 9)]) == 6000


@pytest.mark.asyncio
async def test_instrumentation_is_removed_on_failure() -> None:
    class Script:
        async def generate_step(self) -> None:
            raise RuntimeError("test")

    original = Script.generate_step
    engine = create_engine("sqlite://")
    try:
        with engine.connect() as connection:
            with pytest.raises(RuntimeError, match="test"), profile_worker(Script) as metrics:
                connection.execute(text("SELECT 1"))
                await Script().generate_step()
            connection.execute(text("SELECT 2"))
        assert Script.generate_step is original
        assert metrics["sql"] == 1 and metrics["access_sql"] == 0
    finally:
        engine.dispose()


@pytest.mark.parametrize(("dataset", "count"), [("profile", 3), ("access", 2), ("t5", 20)])
def test_profile_receipts(dataset: str, count: int) -> None:
    path = Path(__file__).resolve().parents[2] / "ai/evaluations/skills"
    path = path / f"parallel-agent-{dataset}.jsonl"
    detail = dataset == "access"
    cases = ("work-risk",) if detail else tuple(MODES)
    trials = range(1, count + 1)
    grid = {
        (case, trial, enabled) for case in cases for trial in trials for enabled in (True, False)
    }
    seen: set[str] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        case, trial, enabled = row["case"], row["trial"], row["enabled"]
        grid.remove((case, trial, enabled))
        assert row["run"] not in seen
        seen.add(row["run"])
        assert row["stop"] == "ANSWERED" and row["repairs"] == row["retries"] == 0
        p = row["profile"]
        assert 0 < p["access_sql"] <= p["sql"]
        if detail:
            assert sum(p["sql_by_access_method"].values()) == p["access_sql"]
            for label in ("read_project", "get_task", "read_many", "read"):
                assert 0 < p["ms"][label] <= p["ms"]["assert_refs"]
        assert p["calls"]["generate_step"] == len(row["models"])
        assert 0 < p["ms"]["assert_refs"] <= row["worker_ms"]
        assert 0 < p["specialist_ms"] <= p["ms"]["execute_tool"]
        assert sum(p["ms"][key] for key in PHASES) == pytest.approx(p["graph_ms"], abs=0.04)
        assert 0 < p["graph_ms"] <= row["worker_ms"]
        assert sum(b["ms"] for b in row["branches"]) == pytest.approx(
            p["specialist_ms"] + p["overlap_ms"], abs=0.03
        )
        assert (p["overlap_ms"] > 0) == (enabled and case != "dependent")
    assert not grid


def test_batch_verification_receipts() -> None:
    path = Path(__file__).resolve().parents[2] / "ai/evaluations/skills/batch-verification.jsonl"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    indexed = {(r["trial"], r["enabled"], r["batch"]): r for r in rows}
    assert len(indexed) == len(rows) == len({r["run"] for r in rows}) == 12
    for trial in range(1, 4):
        for enabled in (False, True):
            old, new = (indexed[trial, enabled, batch] for batch in (False, True))
            assert old["case"] == new["case"] == "work-risk"
            assert old["stop"] == new["stop"] == "ANSWERED"
            for field in ("prompt", "models", "usage", "source_checks", "repairs", "retries"):
                assert old[field] == new[field]
            before, after = old["profile"], new["profile"]
            assert after["calls"]["assert_refs"] == before["calls"]["assert_refs"]
            assert 0 < after["access_sql"] < before["access_sql"]
            assert sum(after["sql_by_access_method"].values()) == after["access_sql"]
            assert after["sql"] - after["access_sql"] == before["sql"] - before["access_sql"]
            for label in ("read_project_overviews", "get_tasks"):
                assert after["calls"][label] > 0
