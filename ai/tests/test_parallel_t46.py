"""Replay the accounting and experiment layout without calling a provider."""

import json
from decimal import Decimal
from pathlib import Path

import pytest

from work_management_ai.model_gateway.codex_proxy import LUNA, TERRA

DATA = Path(__file__).parents[1] / "evaluations/skills"


@pytest.mark.parametrize("task", ["t46", "t47"])
def test_worker_trials_and_diagnostic_receipts(task: str) -> None:
    path = DATA / f"parallel-agent-{task}.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    trials = (
        (1, "12345"),
        (2, "21"),
        (3, "13425"),
        (4, "2"),
        (5, "34"),
        (6, "12345"),
        (7, "12345"),
    )
    if task == "t47":
        trials = ((1, "12345"), (2, "12345"))
    expected = {
        (trial, model, case)
        for trial, cases in trials
        for model in ((LUNA,) if trial == 5 else (LUNA, TERRA))
        for case in map(int, cases)
    }
    assert len(rows) == len({r["run"] for r in rows}) == len(expected)
    assert {(r["trial"], r["model"], r["case"]) for r in rows} == expected
    for trial, model in {(t, m) for t, m, case in expected if case == 4}:
        cases = {r["case"]: r for r in rows if r["trial"] == trial and r["model"] == model}
        assert cases[3]["conversation"] == cases[4]["conversation"]
        assert len({r["conversation"] for r in cases.values()}) == len(cases) - 1
    for row in rows:
        assert row["provider"] == "codex_proxy" and row["session_key"] == "isolated"
        assert row["prompt"] == "orchestrator-tool-loop.v24"
        assert row["grade"] in {"pass", "partial", "clarify", "fail"}
        assert row["job"] == "COMPLETED" and row["open_reservations"] == 0
        assert row["usd"] is None and row["wall_s"] > 0
        if task == "t47" or row["trial"] >= 6:
            assert row["proxy_wait_s"] >= 0
        if task == "t47" or row["grade"] != "fail":
            assert row["published"] and row["stop"] == "ANSWERED"
        if task == "t47":
            assert row["http"] == {"200": row["total_model_requests"]}
        assert sum(row["http"].values()) == row["total_model_requests"]
        calls = row["calls"]
        assert len(calls) == row["http"].get("200", 0)
        for kind in ("input", "output"):
            total = sum(call[kind] for call in calls)
            assert total == row["http_" + kind] == row[kind + "_tokens"]
        rate = Decimal("0.0000025") if row["model"] == LUNA else Decimal("0.000025")
        for call in calls:
            assert min(call["input"], call["output"], call["latency_ms"]) > 0
            assert Decimal(call["estimated_credits"]) == (call["input"] + 5 * call["output"]) * rate
