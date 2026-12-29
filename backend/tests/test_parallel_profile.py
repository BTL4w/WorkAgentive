"""Validate the profiler offline, without a PostgreSQL instance or a provider."""

import json
from contextlib import ExitStack
from contextvars import ContextVar
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.util.concurrency import greenlet_spawn
from sqlalchemy.util.queue import AsyncAdaptedQueue

from tests.parallel_profile import PHASES, Span, covered_ms, profile_worker, track_database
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


@pytest.mark.asyncio
async def test_database_profile_tracks_only_scoped_reads_and_restores_hooks() -> None:
    engine = create_engine("sqlite://")
    queue = AsyncAdaptedQueue[int]()
    queue.put_nowait(1)
    access = ContextVar("test_access", default="")
    spans: dict[str, list[Span]] = {}
    original = Engine.raw_connection, AsyncAdaptedQueue[int].get
    try:
        with pytest.raises(RuntimeError, match="stop"), ExitStack() as stack:
            track_database(stack, access, spans)
            for label in ("", "assert_refs", "read_many"):
                access.set(label)
                with engine.connect() as conn:
                    conn.execute(text("SELECT 1"))
            # This records a blocking request even when the queue is already populated.
            assert await greenlet_spawn(queue.get, True, 1) == 1
            raise RuntimeError("stop")
        assert original == (Engine.raw_connection, AsyncAdaptedQueue[int].get)
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        for name in ("cursor", "checkout", "blocking_get"):
            assert len(spans[name]) == (1 if name == "blocking_get" else 2)
            assert spans[f"risk_{name}"] == spans[name][-1:]
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    ("dataset", "count"),
    [("profile", 3), ("access", 2), ("t5", 20), ("t6", 5), ("t9", 20), ("t15", 20)],
)
def test_profile_receipts(dataset: str, count: int) -> None:
    path = Path(__file__).resolve().parents[2] / "ai/evaluations/skills"
    path = path / f"parallel-agent-{dataset}.jsonl"
    cases = {"access": ("work-risk",), "t6": ("risk-risk", "work-risk")}.get(dataset, tuple(MODES))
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
        if dataset in ("access", "t6"):
            assert sum(p["sql_by_access_method"].values()) == p["access_sql"]
            tasks = "get_task" if dataset == "access" else "get_tasks"
            for label in ("read_project", tasks, "read_many", "read"):
                assert 0 < p["ms"][label] <= p["ms"]["assert_refs"]
        if dataset == "t6":
            assert p["calls"]["cursor"] == p["access_sql"]
            assert p["calls"]["risk_cursor"] == p["sql_by_access_method"]["read_many"]
            assert p["calls"]["risk_checkout"] == p["calls"]["read_many"]
            assert p["calls"]["blocking_get"] == 0
            for name in ("cursor", "checkout"):
                assert 0 < p["ms"][f"risk_{name}"] <= p["ms"][name] <= p["ms"]["assert_refs"]
                assert p["ms"][f"risk_{name}"] <= p["ms"]["read_many"]
            waits = row["lock_waits_ms"]
            assert bool(waits["assistant_jobs"]) == enabled
            assert all(ms > 0 for group in waits.values() for ms in group)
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


def test_ledger_settlement_receipts() -> None:
    path = Path(__file__).resolve().parents[2] / "ai/evaluations/skills/parallel-agent-t7.jsonl"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    grid = {(r["case"], r["enabled"], r["trial"], r["ledger"]): r for r in rows}
    assert len(grid) == len(rows) == len({r["run"] for r in rows}) == 36
    for case in ("risk-risk", "work-risk"):
        for enabled in (False, True):
            for trial in range(1, 4):
                old = grid[case, enabled, trial, "baseline"]
                for stage in ("dynamic", "bound"):
                    new = grid[case, enabled, trial, stage]
                    assert old["stop"] == new["stop"] == "ANSWERED"
                    assert old["source_checks"] == new["source_checks"] == 3
                    assert old["repairs"] == new["repairs"] == old["retries"] == new["retries"] == 0
                    for key in ("usage", "models", "prompt"):
                        assert old[key] == new[key]
                    before, after = old["profile"], new["profile"]
                    for name in ("usage_entries", "settle_usage", "assert_refs"):
                        assert before["calls"][name] == after["calls"][name] > 0
                    assert 0 < after["usage_rows"] < before["usage_rows"]
                    # Risk rechecks vary with branch order.
                    saved = (
                        before["sql"] - before["access_sql"] - (after["sql"] - after["access_sql"])
                    )
                    assert saved == after["calls"]["settle_usage"]


def test_work_scope_receipts() -> None:
    root = Path(__file__).resolve().parents[2] / "ai/evaluations/skills"
    previous = (root / "parallel-agent-t7.jsonl").read_text(encoding="utf-8").splitlines()
    baseline = {
        (r["case"], r["enabled"], r["trial"]): r
        for r in map(json.loads, previous)
        if r["ledger"] == "bound"
    }
    assert len(baseline) == 12
    seen = {r["run"] for r in baseline.values()}
    for line in (root / "parallel-agent-t8.jsonl").read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        old = baseline.pop((row["case"], row["enabled"], row["trial"]))
        assert row["run"] not in seen
        seen.add(row["run"])
        for key in ("usage", "models", "prompt", "stop", "source_checks", "repairs", "retries"):
            assert row[key] == old[key]
        before, after = old["profile"], row["profile"]
        assert before["calls"]["assert_refs"] == after["calls"]["assert_refs"]
        for method in ("read_project", "read_project_overviews", "get_tasks"):
            count = before["calls"].get(method, 0)
            assert after["calls"].get(method, 0) == count
            original = before["sql_by_access_method"].get(method, 0)
            assert after["sql_by_access_method"].get(method, 0) == original - count
        assert after["sql"] < before["sql"]
    assert not baseline
