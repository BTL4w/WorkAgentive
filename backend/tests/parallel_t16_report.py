"""Recompute T16 tables offline. Optionally verify the original PostgreSQL events."""

import argparse
import json
import os
from collections.abc import Iterable, Iterator
from itertools import pairwise, product
from pathlib import Path
from statistics import fmean, median
from typing import Any

from sqlalchemy import create_engine, text

from app.core.config import Settings
from tests.parallel_t4 import MODES
from tests.parallel_t16 import DELAYS, TRIALS

RECEIPTS = Path(__file__).resolve().parents[2] / "ai/evaluations/skills/parallel-agent-t16.jsonl"
LABELS = {
    "work-work": "Work + Work",
    "risk-risk": "Risk + Risk",
    "work-risk": "Work + Risk",
    "dependent": "Phụ thuộc",
}
BUCKETS = (
    "model",
    "sql_verification",
    "sql_other",
    "verification",
    "specialist",
    "orchestration",
    "outside_graph",
)
type Row = dict[str, Any]


def groups(rows: list[Row]) -> Iterator[tuple[str, int, list[Row], list[Row]]]:
    """Join by trial even if processes finish out of order. Reject incomplete samples."""
    index = {(r["case"], r["model_delay_ms"], r["trial"], r["enabled"]): r for r in rows}
    trials = range(1, TRIALS + 1)
    if len(index) != len(rows) or index.keys() != set(
        product(MODES, DELAYS, trials, (False, True))
    ):
        raise ValueError("Expected one receipt per case, delay, trial and mode")
    if len({r["run"] for r in rows}) != len(rows):
        raise ValueError("Duplicate run")
    for delay, case in product(DELAYS, MODES):
        off = [index[case, delay, t, False] for t in trials]
        on = [index[case, delay, t, True] for t in trials]
        yield LABELS[case], delay, off, on


def verify_database(rows: Iterable[Row]) -> None:
    settings = Settings()
    if (
        not __debug__
        or settings.environment != "test"
        or os.getenv("RUN_POSTGRES_INTEGRATION") != "1"
        or not os.getenv("APP_DATABASE_URL")
    ):
        raise RuntimeError("Use the original test database")
    job = text("SELECT status, attempt_count FROM assistant_jobs WHERE orchestration_run_id=:run")
    events = text("""
        SELECT kind, sequence FROM orchestration_session_events
        WHERE orchestration_run_id=:run AND invocation_id=:invocation
        AND kind IN ('tool.started','tool.completed') ORDER BY sequence
    """)
    engine = create_engine(settings.database_url)
    try:
        with engine.connect() as conn:
            for row in rows:
                run = row["run"]
                assert conn.execute(job, {"run": run}).all() == [("COMPLETED", 1)], run
                spans: list[tuple[int, int]] = []
                for branch in row["branches"]:
                    params = {"run": run, "invocation": branch["invocation"]}
                    start, end = conn.execute(events, params).all()
                    assert (start.kind, end.kind) == ("tool.started", "tool.completed"), params
                    spans.append((start.sequence, end.sequence))
                if (
                    row["enabled"]
                    and not row.get("grouped_sequential")
                    and row["case"] != "dependent"
                ):
                    pair = spans[-2:]
                    assert max(s for s, _ in pair) < min(e for _, e in pair), run
                    assert all(e < min(s for s, _ in pair) for _, e in spans[:-2]), run
                else:
                    assert all(a[1] < b[0] for a, b in pairwise(spans)), run
    finally:
        engine.dispose()


def tables(rows: list[Row]) -> str:
    timings: list[str] = []
    breakdown: list[str] = []
    for label, delay, off, on in groups(rows):
        a, b = ([r["worker_ms"] for r in mode] for mode in (off, on))
        saving = 100 * (1 - median(b) / median(a))
        wins = sum(y < x for x, y in zip(a, b, strict=True))
        target = sum(y <= 0.8 * x for x, y in zip(a, b, strict=True))
        timings.append(
            f"| {delay} | {label} | {median(a):.0f} → {median(b):.0f} | {saving:.1f}% "
            f"| {sorted(a)[18]:.0f} → {sorted(b)[18]:.0f} | {wins}/20 | {target}/20 |"
        )
        averages: list[str] = []
        for key in BUCKETS:
            old, new = (
                fmean(r["profile"]["exclusive_ms"][key] for r in mode) for mode in (off, on)
            )
            averages.append(f"{old:.0f} → {new:.0f}")
        overlap = fmean(
            r["profile"]["model_sum_ms"] - r["profile"]["exclusive_ms"]["model"] for r in on
        )
        breakdown.append(f"| {delay} | {label} | {' | '.join(averages)} | {overlap:.0f} |")
    return "\n".join([*timings, "", *breakdown])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", nargs="?", type=Path, default=RECEIPTS)
    parser.add_argument("--verify-db", action="store_true")
    args = parser.parse_args()
    rows = [json.loads(line) for line in args.file.read_text(encoding="utf-8").splitlines()]
    report = tables(rows)
    if args.verify_db:
        verify_database(rows)
    print(report)
