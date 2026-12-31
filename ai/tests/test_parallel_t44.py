"""Reconcile the development worker pilot with the redacted T44 gateway logs."""

import json
from decimal import Decimal
from pathlib import Path

DATA = Path(__file__).parents[1] / "evaluations/skills/parallel-agent-t44.jsonl"


def test_proxy_worker_receipts() -> None:
    rows = [json.loads(line) for line in DATA.read_text().splitlines()]
    assert [r["case"] for r in rows] == [1, 2, 3, 4, 5]
    assert len({r["run"] for r in rows}) == 5
    assert len({r["conversation"] for r in rows}) == 4
    assert rows[2]["conversation"] == rows[3]["conversation"]
    assert rows[0]["pair"] and rows[0]["overlap_s"] > 0
    assert "work.read_project_dependencies" in rows[3]["child_tools"]
    assert [r["grade"] for r in rows] == ["pass", "partial", "partial", "pass", "pass"]
    total = Decimal(0)
    for r in rows:
        assert (r["provider"], r["model"]) == ("codex_proxy", "gpt-6-luna")
        assert r["prompt"] == "orchestrator-tool-loop.v24"
        assert r["job"] == "COMPLETED" and r["stop"] == "ANSWERED" and r["published"]
        assert r["open_reservations"] == 0 and r["usd"] is None
        calls = r["calls"]
        assert len(calls) == r["total_model_requests"] == r["http"]["200"]
        for kind in ("input", "output"):
            assert sum(c[kind] for c in calls) == r["http_" + kind] == r[kind + "_tokens"]
        for c in calls:
            assert c["latency_ms"] > 0
            estimate = Decimal(c["estimated_credits"])
            assert estimate == (c["input"] + 5 * c["output"]) * Decimal("0.0000025")
            total += estimate
    assert total == Decimal("0.7262325")
