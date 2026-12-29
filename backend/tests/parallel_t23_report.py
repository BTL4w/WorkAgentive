"""Validate the three-arm T23 worker trial and compare within each case and delay."""

import argparse
import json
from collections.abc import Callable, Iterator
from itertools import product
from pathlib import Path
from statistics import fmean, median

from tests.parallel_t4 import MODES
from tests.parallel_t16 import DELAYS, TRIALS
from tests.parallel_t16_report import LABELS, RECEIPTS, Row, verify_database

DATA = RECEIPTS.with_name("parallel-agent-t23.jsonl")


def mode(row: Row) -> str:
    if row.get("grouped_sequential"):
        if not row["enabled"]:
            raise ValueError("group not enabled")
        return "B"
    return "C" if row["enabled"] else "A"


def groups(rows: list[Row]) -> Iterator[tuple[int, str, list[list[Row]]]]:
    by_key = {(r["model_delay_ms"], r["case"], r["trial"], mode(r)): r for r in rows}
    trials = range(1, TRIALS + 1)
    if len(rows) != len(by_key) or set(by_key) != set(product(DELAYS, MODES, trials, "ABC")):
        raise ValueError("expected a complete matched A/B/C comparison")
    if len({r["run"] for r in rows}) != len(rows):
        raise ValueError("duplicate run")
    for delay, case in product(DELAYS, MODES):
        arms = [[by_key[delay, case, i, m] for i in trials] for m in "ABC"]
        for a, b, c in zip(*arms, strict=True):
            assert b["prompt"] == c["prompt"] and b["models"] == c["models"]
            assert b["usage"] == c["usage"]
            assert len(a["models"]) - len(b["models"]) == int(case != "dependent")
            assert a["profile"]["overlap_ms"] <= 0.02 and b["profile"]["overlap_ms"] <= 0.02
            assert (c["profile"]["overlap_ms"] > 0.02) == (case != "dependent")
            for r in (a, b, c):
                assert r["stop"] == "ANSWERED" and not (
                    r["retries"] or r["repairs"] or r["cost_usd"]
                )
                assert r["source_checks"] == r["usage"]["handoffs"] == len(r["branches"])
                assert r["usage"]["total_model_requests"] == len(r["models"])
                assert [br["step"] for br in r["branches"]] == [br["step"] for br in a["branches"]]
        yield delay, LABELS[case], arms


def triple(values: list[float]) -> str:
    return " / ".join(f"{v:.0f}" for v in values)


def tables(rows: list[Row]) -> str:
    latency: list[str] = []
    sql: list[str] = []
    for delay, label, arms in groups(rows):

        def avg(metric: Callable[[Row], float], samples: list[list[Row]] = arms) -> str:
            return triple([fmean(metric(r) for r in arm) for arm in samples])

        times = [[r["worker_ms"] for r in arm] for arm in arms]
        p50 = [median(t) for t in times]
        p95 = [sorted(t)[18] for t in times]
        a, b, c = p50
        wins = sum(y < x for x, y in zip(times[1], times[2], strict=True))
        latency.append(
            f"| {delay} | {label} | {triple(p50)} | {triple(p95)} | {1 - b / a:.1%} | "
            f"{1 - c / b:.1%} | {1 - c / a:.1%} | {wins}/20 |"
        )
        count = avg(lambda r: r["profile"]["sql"])
        duration = avg(
            lambda r: sum(
                r["profile"]["exclusive_ms"][k] for k in ("sql_verification", "sql_other")
            )
        )
        waits = avg(lambda r: sum(r["waits_ms"].get("assistant_jobs", [])))
        models = avg(lambda r: len(r["models"]))
        sql.append(f"| {delay} | {label} | {count} | {duration} | {waits} | {models} |")
    return "\n".join([*latency, "", *sql])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", nargs="?", type=Path, default=DATA)
    parser.add_argument("--verify-db", action="store_true")
    args = parser.parse_args()
    rows = list(map(json.loads, args.file.read_text().splitlines()))
    report = tables(rows)
    if args.verify_db:
        verify_database(rows)
    print(report)
