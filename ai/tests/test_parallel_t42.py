"""Audit the recorded A/B/C pilot without invoking a model or reading private payloads."""

import json
from decimal import Decimal
from hashlib import sha256
from itertools import product
from pathlib import Path

import pytest

from evaluations.skills.ablation import parallel_t41 as t41

DATA = Path(__file__).parents[1] / "evaluations/skills"


def test_paired_application_receipts() -> None:
    rows = [
        json.loads(line)
        for name in ("parallel-agent-t42.jsonl", "parallel-agent-t42-final.jsonl")
        for line in (DATA / name).read_text().splitlines()
    ]
    keys = {(r["stage"], r["mode"], r["case"]): r for r in rows}
    assert len(rows) == len(keys) == len({r["run"] for r in rows}) == 45
    assert len({r["conversation"] for r in rows}) == 36
    for stage, mode in product(("before", "after", "final"), "ABC"):
        group = [keys[stage, mode, case] for case in range(1, 6)]
        assert group[2]["conversation"] == group[3]["conversation"]
        for r in group:
            assert r["prompt"] == (
                "orchestrator-tool-loop.v21" if mode == "A" else "orchestrator-tool-loop.v24"
            )
            assert r["job_attempts"] == 1 and r["open_reservations"] == 0
            assert r["pair"] == (mode in "BC" and r["case"] == 1)
            assert bool(r["overlap_s"]) == (mode == "C" and r["case"] == 1)
            assert r["grade"] in ("pass", "partial", "clarification", "fail")
            assert (r["grade"] == "fail") == (r["stop"] != "ANSWERED")
            assert r["http"] == {"200": r["receipts"]}
            # One baseline Work timeout has a settled request but no provider receipt.
            missing = int((stage, mode, r["case"]) == ("before", "A", 4))
            assert r["total_model_requests"] == r["receipts"] + missing
            phases = r["phases"].values()
            assert sum(p["receipts"] for p in phases) == r["receipts"]
            assert sum(Decimal(p["usd"]) for p in phases) == Decimal(r["usd"])
            for key in ("input", "output"):
                assert sum(p[key] for p in phases) == r["http_" + key] == r[key + "_tokens"]
            assert r["repeated_reads"] == len(r["repeated_tools"])

    # These are local edit failures after a structured decision, not missing calls.
    assert {
        (r["mode"], r["case"]): r["review_rejections"] for r in rows if r.get("review_rejections")
    } == {("B", 1): ["quote"], ("B", 3): ["quote"], ("C", 1): ["overlap"]}
    assert keys["final", "B", 2]["stop"] == "HISTORY_LIMIT"
    assert keys["final", "A", 1]["native_errors"] == {
        "6": "TOOL_ARGUMENTS_INVALID",
        "7": "empty_visible_answer",
    }


@pytest.mark.asyncio
async def test_standalone_decisions_against_the_original_synthetic_draft() -> None:
    remaining = set(t41.CASES)
    for line in (DATA / "parallel-agent-t41-agy.jsonl").read_text().splitlines():
        record = json.loads(line)
        case = record["case"]
        remaining.remove(case)
        review = await t41.prepare(case)
        args = t41.command(case, review)
        assert record["model"] == t41.helium.MODEL
        assert (
            sha256(json.dumps(args, ensure_ascii=False).encode()).hexdigest()
            == record["command_sha256"]
        )
        decision = review.schema.model_validate(record["decision"])
        if case == "joins":
            assert record["error"] == "WORK_REVIEW_UNBOUND_EDIT"
            with pytest.raises(ValueError, match=record["error"]):
                review.apply(decision)
        else:
            assert review.apply(decision).blocks[0].text == record["answer"]
    assert not remaining


@pytest.mark.asyncio
async def test_recorded_span_repairs_revalidate_against_the_original_draft() -> None:
    from collections import Counter

    from evaluations.skills.ablation import parallel_t42 as t42

    review = await t41.prepare("counts")
    trials: Counter[str] = Counter()
    for line in (DATA / "parallel-agent-t42-agy.jsonl").read_text().splitlines():
        record = json.loads(line)
        case = record["case"]
        trials[case] += 1
        args = t42.command(case, review)
        assert record["model"] == t41.helium.MODEL
        assert (
            sha256(json.dumps(args, ensure_ascii=False).encode()).hexdigest()
            == record["command_sha256"]
        )
        decision = review.schema.model_validate(record["decision"])
        result = review.apply(decision)
        assert result.blocks != review.draft.blocks
        assert result.blocks[0].text == record["answer"]
    assert trials == {"quote": 2, "overlap": 2}
