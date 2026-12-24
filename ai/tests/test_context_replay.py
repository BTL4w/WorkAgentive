"""Offline fixture boundaries. The stub counter checks policy, not tokenizer accuracy."""

from typing import Any, cast

import pytest
from fixtures.context_replay import replay

from work_management_ai.agents.orchestrator.tool_loop_contracts import ModelFinalResponse
from work_management_ai.model_gateway.tool_contracts import ToolModelRequest
from work_management_ai.runtime.request_budget import RequestBudget
from work_management_ai.runtime.session_history import model_history_bytes


@pytest.mark.parametrize(
    ("case", "size", "count"), [("board24", 36777, 24), ("board23", 35391, 23)]
)
def test_observation_keeps_the_original_request(case: str, size: int, count: int) -> None:
    baseline, original = replay(case)
    assert baseline.initial and baseline.current
    assert baseline.initial.history_bytes == size < baseline.limits.max_bytes
    assert baseline.initial.reasons == ("input_bytes",)
    assert not baseline.current.reasons and baseline.current.capacity is None
    assert baseline.effective_limit_bytes == 24573
    assert model_history_bytes(original.items[1:]) <= baseline.effective_limit_bytes
    assert baseline.visible_work_rows["TASK"] == 10
    assert baseline.omitted_work_rows["DEPENDENCY"] > 0
    assert (
        sum(baseline.visible_work_rows.values()) + sum(baseline.omitted_work_rows.values()) == count
    )
    assert baseline.fit_ns >= 0 and baseline.fit_checks > 1
    captured: list[ToolModelRequest[ModelFinalResponse]] = []

    def measure(request: ToolModelRequest[ModelFinalResponse]) -> int:
        captured.append(request)
        return 12345

    policy = RequestBudget[ModelFinalResponse]("fixture", 65536, 8000, 500, measure)
    measured, full = replay(case, policy)
    assert measured.initial == measured.current and measured.dispatch
    assert measured.dispatch.input_tokens == 12345
    assert measured.visible_work_rows["DEPENDENCY"] == 11
    assert measured.omitted_work_rows == {}
    assert captured == [full, full]
    assert (
        full.items[0].role == "system"
        and full.model_dump()["tools"] == original.model_dump()["tools"]
    )
    assert full.model_policy == "native_tool_calling" and full.text_to_final
    assert not full.single_decision_repair
    calls = [i.call for i in full.items if i.call]
    assert [c.name for c in calls] == ["explore_projects", "delegate_agent", "delegate_agent"]
    work, risk = [
        cast(dict[str, Any], item.content) for item in full.items if item.kind == "tool_result"
    ][-2:]
    assert work["evidence_set_ref"] == calls[-1].arguments["evidence_set_ref"]
    assert risk["typed_output"]["state"] == "STALE"
    assert work["work_coverage"]["visible_task_counts"]["done"] == 3
    assert any(
        r["fields"].get("due_date") == "2026-12-22" for r in work["typed_output"]["evidence"]
    )
    assert "Dự án" not in baseline.model_dump_json()
    assert calls[0].call_id not in measured.model_dump_json()
    again, repeated = replay(case)
    assert repeated.model_dump_json() == original.model_dump_json()
    assert again.model_dump(exclude={"fit_ns"}) == baseline.model_dump(exclude={"fit_ns"})


def test_calibration_tracks_direction_missing_usage_and_provider_change() -> None:
    from fixtures.context_calibration import metrics

    assert metrics(
        [
            dict(estimate=51, actual=53, provider="a"),
            dict(estimate=44, actual=None, provider="a"),
            dict(estimate=23, actual=19, provider="b"),
        ]
    ) == dict(errors=[2, -4], missing=1, samples=3, max_under=2, p95_absolute=4, provider_changes=1)
    assert metrics([dict(estimate=50, actual=None, provider=None)])["max_under"] is None
