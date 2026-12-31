"""Offline checks for the isolated Codex progress experiment."""

import json
from itertools import product
from pathlib import Path
from typing import Any

import pytest

from evaluations.skills.ablation import codex_progress as probe
from work_management_ai.model_gateway.tool_contracts import ToolCall

RECEIPTS = Path(__file__).parents[1] / "evaluations/skills/codex-progress.jsonl"
EXPECTED = {
    "ab": (75, 60, 15),
    "cd": (40, 70, 30),
    "ba": (60, 75, 15),
}


@pytest.mark.asyncio
async def test_recorded_trials() -> None:
    rows = [json.loads(line) for line in RECEIPTS.read_text().splitlines()]
    luna, terra, sol = probe.MODELS
    expected: set[tuple[str, str, str]] = set(product((luna, terra), EXPECTED, ("native", "plan")))
    expected.update((model, "none", "plan") for model in (luna, terra))
    expected.update((sol, "ab", mode) for mode in ("native", "plan"))
    errors = {(sol, "ab", "native", "request_failed"), (sol, "cd", "plan", "serverOverloaded")}
    rechecks = {(luna, "ba", "plan")}
    for row in rows:
        case, mode = row["case"], row["mode"]
        key = (row["model"], case, mode)
        if "error" in row:
            errors.remove((*key, row["error"]))
            continue
        if row.get("phase") == "recheck":
            rechecks.remove(key)
        else:
            expected.remove(key)
        projects = probe.CASES[case][1]
        assert sorted(row["reads"]) == sorted(projects)
        usage = row["usage"]
        assert usage["totalTokens"] == usage["inputTokens"] + usage["outputTokens"]
        assert row["seconds"] > 0
        if mode == "plan":
            assert row["steps"] == 1
            plan = probe.Plan.model_validate({"reads": [{"project": p} for p in row["reads"]]})
            results = await probe.execute(plan, probe.Fixture())
            assert [r.call_id for r in results.values()] == [
                f"read-{i}" for i in range(len(projects))
            ]
            if results:
                assert probe.compare(results).model_dump() == row["answer"]
        else:
            assert row["steps"] in (2, 3)
        if not projects:
            assert row["answer"] is None
        else:
            a, b, gap = EXPECTED[case]
            if mode == "plan":
                assert row["answer"] == {
                    "percentages": dict(zip(projects, (a, b), strict=True)),
                    "gap_points": gap,
                }
            else:
                assert row["answer"] == {"first_pct": a, "second_pct": b, "gap_points": gap}
    assert not expected and not errors and not rechecks


@pytest.mark.asyncio
async def test_project_identity_independent_of_result_order() -> None:
    results = await probe.execute(
        probe.Plan(reads=[probe.Read(project="B"), probe.Read(project="A")]), probe.Fixture()
    )
    reversed_results = dict(reversed(list(results.items())))
    assert probe.compare(reversed_results) == probe.compare(results)
    assert probe.compare(results).percentages == {"B": 60, "A": 75}


@pytest.mark.parametrize(
    "reads",
    [
        [{"project": "A"}, {"project": "A"}],
        [{"project": "X"}],
        [{"project": "A", "actor": "admin"}],
        [{"project": "A"}, {"project": "B"}, {"project": "C"}],
    ],
)
@pytest.mark.asyncio
async def test_bad_plan(reads: list[dict[str, str]]) -> None:
    fixture = probe.Fixture()
    with pytest.raises(ValueError):
        await probe.execute(probe.Plan.model_validate({"reads": reads}), fixture)
    assert fixture.events == []


@pytest.mark.asyncio
async def test_native_boundaries() -> None:
    fixture = probe.Fixture()
    with pytest.raises(ValueError):
        await fixture.read(ToolCall(call_id="x", name="write", arguments={"project": "A"}))
    for p in ("A", "B"):
        call = ToolCall(call_id=p, name="get_progress", arguments={"project": p})
        assert (await fixture.read(call)).call_id == p
        with pytest.raises(ValueError):
            await fixture.read(call)
    with pytest.raises(ValueError):
        await fixture.read(ToolCall(call_id="c", name="get_progress", arguments={"project": "C"}))


def test_reject_fallback_or_loss_of_isolation() -> None:
    route: dict[str, Any] = dict(
        model=probe.MODELS[0],
        modelProvider="openai",
        isolatedDynamicTools=True,
        serviceTier="default",
    )
    probe.check_route(route, probe.MODELS[0])
    for change in (
        {"model": probe.MODELS[1]},
        {"modelProvider": "other"},
        {"isolatedDynamicTools": False},
        {"serviceTier": "fast"},
    ):
        with pytest.raises(ValueError):
            probe.check_route({**route, **change}, probe.MODELS[0])


@pytest.mark.asyncio
async def test_concurrent_fixture_reads() -> None:
    source = probe.Fixture()
    plan = probe.Plan(reads=[probe.Read(project="A"), probe.Read(project="B")])
    result = await probe.execute(plan, source)
    # Even at zero delay each task yields. A sequential loop would finish A before starting B.
    labels = [label for label, _ in source.events]
    assert set(labels[:2]) == {"start:A", "start:B"}
    assert set(labels[2:]) == {"end:A", "end:B"}
    assert probe.compare(result).percentages == {"A": 75, "B": 60}


def test_recorded_concurrency() -> None:
    records = RECEIPTS.with_name("codex-progress-parallel.jsonl")
    expected = set(product(EXPECTED, ("native", "batch", "plan")))
    for row in map(json.loads, records.read_text().splitlines()):
        case, mode = row["case"], row["mode"]
        expected.remove((case, mode))
        assert row["model"] == "gpt-6-luna" and row["delay_ms"] == 500
        assert sorted(row["reads"]) == sorted(probe.CASES[case][1])
        first, second = row["reads"]
        times = dict(row["events"])
        assert len(times) == len(row["events"])
        overlap = min(times[f"end:{k}"] for k in row["reads"]) - max(
            times[f"start:{k}"] for k in row["reads"]
        )
        assert (overlap > 0) == (mode != "native")
        calls = [label for label in times if label.startswith("call:")]
        assert len(calls) == {"native": 2, "batch": 1, "plan": 0}[mode]
        assert row["steps"] == len(calls) + 1
        if mode == "native":
            assert times[f"reply:{first}"] < times[f"call:{second}"]
        if mode == "batch":
            assert times[f"reply:{first},{second}"] >= max(times[f"end:{k}"] for k in row["reads"])
        a, b, gap = EXPECTED[case]
        if mode == "plan":
            assert row["answer"] == {
                "percentages": dict(zip(probe.CASES[case][1], (a, b), strict=True)),
                "gap_points": gap,
            }
        else:
            assert row["answer"] == {"first_pct": a, "second_pct": b, "gap_points": gap}
    assert not expected
