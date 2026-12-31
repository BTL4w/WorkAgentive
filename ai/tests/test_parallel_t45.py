"""Check native proxy receipts against worker usage without contacting a provider."""

import json
from decimal import Decimal
from itertools import product
from pathlib import Path

from work_management_ai.model_gateway.codex_proxy import LUNA, TERRA

DATA = Path(__file__).parents[1] / "evaluations/skills/parallel-agent-t45.jsonl"


def test_native_worker_usage() -> None:
    rows = [json.loads(line) for line in DATA.read_text().splitlines()]
    assert len(rows) == len({r["run"] for r in rows}) == 20
    for session_key, model in product(("derived", "isolated"), (LUNA, TERRA)):
        cases = [r for r in rows if (r["session_key"], r["model"]) == (session_key, model)]
        assert [r["case"] for r in cases] == [1, 2, 3, 4, 5]
        assert len({r["conversation"] for r in cases}) == 4
        assert cases[2]["conversation"] == cases[3]["conversation"]
        rate = Decimal("0.0000025") if model == LUNA else Decimal("0.000025")
        for row in cases:
            assert row["provider"] == "codex_proxy"
            assert row["prompt"] == "orchestrator-tool-loop.v24"
            assert row["grade"] in {"pass", "partial", "fail"}
            assert row["job"] == "COMPLETED" and row["open_reservations"] == 0
            assert row["usd"] is None
            assert row["wall_s"] > 0
            if row["grade"] != "fail":
                assert row["stop"] == "ANSWERED" and row["published"]
            calls = row["calls"]
            assert row["http"] == {"200": len(calls)}
            assert len(calls) == row["total_model_requests"]
            for kind in ("input", "output"):
                total = sum(c[kind] for c in calls)
                assert total == row["http_" + kind] == row[kind + "_tokens"]
            for c in calls:
                assert min(c["input"], c["output"], c["latency_ms"]) > 0
                assert Decimal(c["estimated_credits"]) == (c["input"] + 5 * c["output"]) * rate
