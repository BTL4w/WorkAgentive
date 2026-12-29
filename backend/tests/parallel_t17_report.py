"""Validate and rank recorded SQL profiles. No database unless --verify-db is supplied."""

import argparse
import json
from collections.abc import Sequence
from pathlib import Path
from statistics import fmean
from typing import Any

from tests.parallel_t16_report import Row, verify_database
from tests.parallel_t17 import CASES, schedule

BASE = Path(__file__).resolve().parents[2] / "ai/evaluations/skills"


def validate(rows: list[Row], shards: Sequence[int | None]) -> None:
    expected = [trial for shard in shards for trial in schedule(shard)]
    assert len({r["run"] for r in rows}) == len(rows)
    for row, trial in zip(rows, expected, strict=True):
        assert (
            row["case"],
            row["model_delay_ms"],
            row["trial"],
            row["enabled"],
            "trace" in row,
        ) == trial
        assert row["stop"] == "ANSWERED" and row["source_checks"] == 3
        assert not (row["retries"] or row["repairs"] or row["cost_usd"])
        if "trace" not in row:
            continue
        trace = row["trace"]
        stats = trace["stats"]
        for prefix in ("op.", "sql.", "phase.", "branch."):
            assert (
                sum(v[0] for k, v in stats.items() if k.startswith(prefix)) == row["profile"]["sql"]
            )
        assert stats["op.verify"][0] == row["profile"]["access_sql"]
        assert all("branch." + b["invocation"] in stats for b in row["branches"])
        assert 0 < trace["claim_ms"] < row["worker_ms"]
        assert 0 < trace["cursor_union_ms"] <= row["worker_ms"] + 0.01


def summarize(rows: list[Row]) -> None:
    for case, delay in CASES:
        for enabled in (False, True):
            selected = [r for r in rows if r["case"] == case and r["enabled"] == enabled]
            traces = [r["trace"] for r in selected if "trace" in r]

            def avg(key: str, index: int, traces: list[dict[str, Any]] = traces) -> float:
                return round(fmean(t["stats"].get(key, [0, 0, 0])[index] or 0 for t in traces), 2)

            print(case, delay, "C" if enabled else "A", len(traces))
            for active in (True, False):
                times = [r["worker_ms"] for r in selected if ("trace" in r) == active]
                if times:
                    print("worker" if active else "control", round(fmean(times), 2))
            print("cursor", round(fmean(t["cursor_union_ms"] for t in traces), 2))
            print(
                "job waits",
                round(fmean(sum(t["waits_ms"].get("assistant_jobs", [])) for t in traces), 2),
            )
            keys = {k for t in traces for k in t["stats"]}
            for prefix in ("sql.", "op.", "tx.", "job_hold.", "pool_block", "loop_lag"):
                ranked = sorted(
                    (k for k in keys if k.startswith(prefix)), key=lambda k: (-avg(k, 1), k)
                )
                for k in ranked[:10]:
                    print(k, avg(k, 0), avg(k, 1), avg(k, 2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=BASE)
    parser.add_argument("--verify-db", action="store_true")
    args = parser.parse_args()
    for name, shards in (("single", [None]), ("multi", list(range(6)))):
        source = args.directory / f"parallel-agent-t17-{name}.jsonl"
        records = list(map(json.loads, source.read_text().splitlines()))
        validate(records, shards)
        if args.verify_db:
            verify_database(records)
        summarize(records)
