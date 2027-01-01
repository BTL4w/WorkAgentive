"""Replay the accounting and experiment layout without calling a provider."""

import json
from decimal import Decimal
from itertools import product
from pathlib import Path

from work_management_ai.model_gateway.codex_proxy import LUNA, TERRA

DATA = Path(__file__).parents[1] / "evaluations/skills/parallel-agent-t46.jsonl"


def test_worker_trials_and_diagnostic_receipts() -> None:
    rows = [json.loads(line) for line in DATA.read_text().splitlines()]
    expected = {
        (trial, model, case)
        for trial, cases in (
            (1, "12345"),
            (2, "21"),
            (3, "13425"),
            (4, "2"),
            (5, "34"),
            (6, "12345"),
            (7, "12345"),
        )
        for model in ((LUNA,) if trial == 5 else (LUNA, TERRA))
        for case in map(int, cases)
    }
    assert len(rows) == len({r["run"] for r in rows}) == len(expected)
    assert {(r["trial"], r["model"], r["case"]) for r in rows} == expected
    for trial, model in product((1, 3, 5, 6, 7), (LUNA, TERRA)):
        if trial == 5 and model == TERRA:
            continue
        cases = {r["case"]: r for r in rows if r["trial"] == trial and r["model"] == model}
        assert cases[3]["conversation"] == cases[4]["conversation"]
        assert len({r["conversation"] for r in cases.values()}) == len(cases) - 1
    for row in rows:
        assert row["provider"] == "codex_proxy" and row["session_key"] == "isolated"
        assert row["prompt"] == "orchestrator-tool-loop.v24"
        assert row["grade"] in {"pass", "partial", "clarify", "fail"}
        assert row["job"] == "COMPLETED" and row["open_reservations"] == 0
        assert row["usd"] is None and row["wall_s"] > 0
        if row["trial"] >= 6:
            assert row["proxy_wait_s"] >= 0
        if row["grade"] != "fail":
            assert row["published"] and row["stop"] == "ANSWERED"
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
