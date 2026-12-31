"""Replay H24 from tool calls and typed finals, without model or database access."""

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from evaluations.skills.ablation import work_h24 as h24
from work_management_ai.agents.orchestrator.tool_loop_contracts import ModelFinalResponse
from work_management_ai.model_gateway.contracts import ModelUsage
from work_management_ai.model_gateway.errors import (
    ModelInvalidOutputError,
    ModelRequestRejectedError,
)
from work_management_ai.model_gateway.mock import MockModelGateway
from work_management_ai.model_gateway.tool_contracts import ToolModelRequest, ToolModelResponse
from work_management_ai.runtime.tool_pipeline import ToolPolicyError

MODEL = "openrouter:deepseek/deepseek-v4.1-flash-1214"
RECORDS = Path(__file__).resolve().parents[1] / "evaluations/skills/work-h24-flow.jsonl"
TRIALS = [json.loads(line) for line in RECORDS.read_text().splitlines()]


class Replay:
    def __init__(self, steps: list[dict[str, Any]]) -> None:
        self.pending = list(steps)
        self.first_work: dict[str, Any] | None = None

    async def generate_step[T: BaseModel](
        self, request: ToolModelRequest[T]
    ) -> ToolModelResponse[T]:
        if self.first_work is None and request.response_schema.__name__ == "ModelFinalResponse":
            for item in request.items:
                data = item.content
                if isinstance(data, dict) and data.get("agent_id") == "work_intelligence":
                    self.first_work = data
                    break
        step = self.pending.pop(0).copy()
        assert step.pop("stage") == request.response_schema.__name__
        if step.get("error") == "TOOL_TIMEOUT":
            # The real parent tool deadline cancelled an in-flight decision.
            raise ToolPolicyError("TOOL_TIMEOUT", stop_segment=True)
        if step.get("error") == "ModelRequestRejectedError":
            assert step["http_status"] == 400
            raise ModelRequestRejectedError("recorded HTTP 400")
        usage = ModelUsage(**step.pop("usage"))
        if step.get("error") == "ModelInvalidOutputError":
            raise ModelInvalidOutputError(
                "recorded invalid output",
                usage=usage,
                content_error=step["content_error"],
                schema_issues=tuple((field, rule) for field, rule in step["issues"]),
            )
        if isinstance(step.get("final"), dict):
            step["final"] = request.response_schema.model_validate_json(json.dumps(step["final"]))
        gateway = MockModelGateway(
            fixtures={request.invocation_key: step},
            usage_fixtures={request.invocation_key: usage},
            model_ref=MODEL,
        )
        return await gateway.generate_step(request)


@pytest.mark.asyncio
@pytest.mark.parametrize("row", TRIALS, ids=[f"{r['case']}-{r['trial']}" for r in TRIALS])
async def test_recorded_turn(row: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    if (row["case"], row["trial"]) == ("date", 1):
        # Replay the original depth repair and its timeout. T40's new decision
        # boundary is exercised below, since H24 recorded no subsequent synthesis.
        def historical_depth_check(*_: object) -> bool:
            return False

        monkeypatch.setattr(h24.WorkInvestigation, "_depth_covered", historical_depth_check)
    replay = Replay(row["steps"])
    actual = await h24.run_case(
        row["case"], replay, MODEL, work_timeout=row["handoff_seconds"] == 90
    )
    assert not replay.pending
    # Replay keeps the model's decisions fixed, including obsolete retries.
    # H25 changes the oversized task handoff, not those prerecorded answers.
    if row["case"] == "large":
        assert replay.first_work is not None
        coverage = replay.first_work["work_coverage"]
        counts = coverage.get("complete_project_assignment", coverage["visible_task_assignment"])
        assert (counts["assigned"], counts["unassigned"], counts["unknown"]) == (59, 1, 0)
        tasks = replay.first_work["typed_output"]["evidence"]
        (missing,) = [task for task in tasks if task["fields"].get("is_assigned") is False]
        assert missing["reference_id"] and missing["fields"]["title"] == "Dựng màn hình quét mã QR"
        row = deepcopy(row)
        for child in row["children"]:
            if child["visible"] == 48:
                child.update(stop="WORK_INVESTIGATION_VERIFIED", visible=60, visible_unassigned=1)
                for page in child["pages"]:
                    page.update(shown=page["read"], omitted=0)
    assert actual == {
        k: v for k, v in row.items() if k not in {"trial", "steps", "seconds", "handoff_seconds"}
    }
    for child in row["children"]:
        assert child["visible"] <= child["observed"] <= h24.CASES[row["case"]].size
        assert child["scope_ok"]


@pytest.mark.asyncio
async def test_complete_project_read_supersedes_the_timed_out_depth_repair() -> None:
    row = next(r for r in TRIALS if (r["case"], r["trial"]) == ("date", 1))
    *recorded, timeout = row["steps"]
    assert timeout == {"stage": "InvestigationFinal", "error": "TOOL_TIMEOUT"}

    class SynthesisReached(Exception):
        pass

    class UntilSynthesis(Replay):
        async def generate_step[T: BaseModel](
            self, request: ToolModelRequest[T]
        ) -> ToolModelResponse[T]:
            if self.pending:
                return await super().generate_step(request)
            assert request.response_schema is ModelFinalResponse
            (work,) = [
                item.content
                for item in request.items
                if isinstance(item.content, dict)
                and item.content.get("agent_id") == "work_intelligence"
            ]
            assert work["stop_reason"] == "WORK_INVESTIGATION_VERIFIED"
            coverage = work["work_coverage"]
            assert isinstance(coverage, dict)
            assert coverage["limited_reads"] and "graph_continuations" not in coverage
            counts = coverage["visible_task_counts"]
            assert isinstance(counts, dict) and counts["done"] == 3
            assert coverage["completion_dates"] == "NOT_CHECKED_DUE_DATES_ONLY"
            raise SynthesisReached

    with pytest.raises(SynthesisReached):
        await h24.run_case("date", UntilSynthesis(recorded), MODEL)


@pytest.mark.parametrize("key", h24.CASES)
def test_synthetic_truth(key: str) -> None:
    turn = h24.Turn(key, Replay([]))
    tasks = turn.records.tasks
    assert len(tasks) == len({t.resource_id for t in tasks}) == h24.CASES[key].size
    assert turn.project.resource_id == turn.records.project.resource_id
    assert all(t.fields["project_id"] == str(turn.project.resource_id) for t in tasks)
    unassigned = [t.fields["title"] for t in tasks if not t.fields["is_assigned"]]
    assert unassigned == {"last": ["Kiểm tra quầy 24"], "large": ["Dựng màn hình quét mã QR"]}.get(
        key, []
    )
    if key == "date":
        done = [t for t in tasks if t.fields["status"] == "DONE"]
        assert len(done) == 3
        (rules,) = [t for t in done if t.fields["title"] == "Chốt quy tắc ghi nhận giao dịch"]
        assert rules.fields["due_date"] == "2026-12-08"
        assert "completed_at" not in rules.fields


def test_trials_cover_each_case_once_per_round() -> None:
    scheduled = {(key, trial) for key in h24.CASES for trial in range(1, 6)}
    scheduled.update(("date", trial) for trial in range(6, 9))
    assert {(r["case"], r["trial"]) for r in TRIALS} == scheduled
    assert all(r["handoff_seconds"] == (30 if r["trial"] <= 5 else 90) for r in TRIALS)
    assert len(TRIALS) == len(scheduled)


@pytest.mark.asyncio
async def test_unobserved_project_cannot_start_work() -> None:
    turn = h24.Turn("complete", Replay([]))
    _, delegation, _ = turn.responses()
    replay = Replay(
        [
            dict(
                stage="ModelFinalResponse",
                tool_calls=[delegation["tool_call"]],
                usage=dict(input_tokens=500, output_tokens=100),
            )
        ]
    )
    result = await h24.run_case("complete", replay, MODEL)
    assert not replay.pending
    assert result["children"] == []
    assert result["stop"] == "WORK_CONTEXT_CHANGED"
