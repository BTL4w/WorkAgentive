"""Offline fixture boundaries. The stub counter checks policy, not tokenizer accuracy."""

from copy import deepcopy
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
    assert baseline.visible_work_rows["DEPENDENCY"] == 11
    assert not baseline.omitted_work_rows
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


def _unpack(table: dict[str, Any]) -> list[dict[str, Any]]:
    return [dict(zip(table["columns"], row, strict=True)) for row in table["rows"]]


@pytest.mark.parametrize("case", ["board23", "board24"])
def test_tables_round_trip_authoritative_values_and_source_ids(case: str) -> None:
    full: list[ToolModelRequest[ModelFinalResponse]] = []
    report, sent = replay(case, capture_full=full)
    assert report.fit_checks <= 5 and report.current and report.initial
    assert report.current.evidence_refs == report.initial.evidence_refs
    assert sent.items[1] == full[0].items[1]

    def results(req: ToolModelRequest[ModelFinalResponse]) -> list[dict[str, Any]]:
        return [cast(dict[str, Any], i.content) for i in req.items if i.kind == "tool_result"][-2:]

    work, risk = results(sent)
    source, risk_source = results(full[0])
    coverage = work["work_coverage"]
    data = work["typed_output"]
    assert work["evidence_set_ref"] == source["evidence_set_ref"]
    assert work["evidence_set_summary"] == source["evidence_set_summary"]
    assert data["read_coverage"] == source["typed_output"]["read_coverage"]
    tasks = _unpack(data["task_table"])
    edges = _unpack(data["dependency_table"])
    ids = {t["local_task"]: t["resource_id"] for t in tasks}
    assert len(ids) == len(tasks) == 10 and len(edges) == 11
    assert any(t["fields"].get("due_date") == "2026-12-22" for t in tasks)
    for task in tasks:
        task["resource_type"] = "TASK"
        for k in ("project_id", "is_assigned"):
            if "visible_tasks_" + k in coverage:
                task["fields"][k] = coverage["visible_tasks_" + k]
    for edge in edges:
        edge["resource_type"] = "DEPENDENCY"
        edge["fields"] = dict(
            predecessor_task_id=ids[edge["predecessor_local_task"]],
            successor_task_id=ids[edge["successor_local_task"]],
        )
    rows = [*tasks, *edges, *data["evidence"]]
    blockers = [row["fields"] for row in rows if row["resource_type"] == "BLOCKER"]
    assert len(blockers) == 2 and sum(b["status"] == "OPEN" for b in blockers) == 1
    assert all(b["task_id"] in ids.values() for b in blockers)
    by_ref = {r["reference_id"]: r for r in rows}
    assert len(by_ref) == len(rows) == len(source["typed_output"]["evidence"])
    for original in source["typed_output"]["evidence"]:
        decoded = by_ref[original["reference_id"]]
        for key in ("resource_type", "resource_id", "resource_version", "observed_at", "fields"):
            assert decoded[key] == original[key]
    restored = deepcopy(risk)
    restored["artifact_refs"] = restored["evidence"]
    card = restored["typed_output"]
    assert card["state"] == "STALE"
    texts = {o["id"]: o["text"] for o in card["observations"]}
    for entry in card["explanation"]["observation_explanations"]:
        if entry.pop("text_from_observation", False):
            entry["text"] = texts[entry["observation_ids"][0]]
    assert restored == risk_source


def test_tighter_budget_reports_partial_evidence_or_stops() -> None:
    from work_management_ai.runtime import session_history

    report, req = replay("board24", history_bytes=22000)
    assert report.omitted_work_rows and report.fit_checks <= 17
    work = cast(dict[str, Any], req.items[-3].content)
    assert work["work_coverage"]["scope"] == "PARTIAL"
    assert work["work_coverage"]["omitted_by_type"] == report.omitted_work_rows
    assert (
        work["evidence_set_ref"]
        and work["evidence_set_summary"]["published_by_type"]["DEPENDENCY"] == 11
    )
    assert "visible_project_paths" not in work["work_coverage"]
    with pytest.raises(session_history._Stop, match="HISTORY_LIMIT"):  # pyright: ignore[reportPrivateUsage]
        replay("board24", history_bytes=100)


def test_non_monotonic_fit_prefers_more_verified_rows() -> None:
    # A medium-sized projection may include extra coverage statistics. A failed
    # midpoint must not rule out a larger view with a smaller encoding.
    def count(req: ToolModelRequest[ModelFinalResponse]) -> int:
        work = cast(dict[str, Any], req.items[-3].content)
        omitted = work["work_coverage"].get("omitted_from_model_view", 0)
        return 1000 if 0 < omitted <= 4 or omitted >= 15 else 60000

    policy = RequestBudget[ModelFinalResponse]("fixture", 65536, 8000, 500, count)
    report, _ = replay("board24", policy)
    assert 0 < sum(report.omitted_work_rows.values()) <= 4
    assert report.fit_checks <= 17 and report.dispatch and report.dispatch.fits
