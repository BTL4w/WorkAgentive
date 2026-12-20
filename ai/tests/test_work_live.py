"""Coverage and token accounting for Work 1.5 without provider traffic."""

from itertools import pairwise
from typing import Any, cast
from unittest.mock import patch
from uuid import uuid4

import pytest

from evaluations.skills.ablation.work_live import checkout
from work_management_ai.agents.orchestrator.work_projection import WorkEvidenceProjection
from work_management_ai.agents.work_intelligence.contracts import WorkIntelligenceOutput
from work_management_ai.model_gateway.contracts import ModelUsage
from work_management_ai.model_gateway.mock import MockModelGateway
from work_management_ai.runtime.contracts import AgentRunStatus
from work_management_ai.runtime.specialist_tool_loop import SpecialistLoopStop


def final(*sources: str) -> dict[str, object]:
    return {
        "final": {
            "question_kind": "EVIDENCE",
            "sources": sources,
            "exhaustive": True,
            "limitations": [],
            "requested_handoff": None,
            "clarification_question": None,
        }
    }


def gateway(*steps: dict[str, object]) -> MockModelGateway:
    fixtures = {f"work_intelligence.vi.step:{i}": step for i, step in enumerate(steps, 1)}
    return MockModelGateway(
        fixtures=fixtures, usage_fixtures={k: ModelUsage(3900, 4900) for k in fixtures}
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("reverse", [True, False])
async def test_project_evidence_is_independent_of_order(reverse: bool) -> None:
    loop, reads = checkout()
    project = str(reads.records.project.resource_id)
    sources = [
        "work__read_project_tasks",
        "work__read_project_blockers",
        "work__read_project_dependencies",
    ]
    if reverse:
        sources.reverse()
    calls = [
        {"name": name, "call_id": str(i), "arguments": {"project_id": project, "page": 1}}
        for i, name in enumerate(sources)
    ]
    model = gateway({"tool_calls": calls}, final(*sources))
    result = await loop.run(model)
    assert result.status == AgentRunStatus.COMPLETED
    output = WorkIntelligenceOutput.model_validate(result.typed_output)
    assert set(row.evidence_id for row in output.evidence) == {
        row.evidence_id
        for row in (*reads.records.tasks, *reads.records.edges, *reads.records.blockers)
    }
    assert loop.output_used == 9800 and loop.input_used == 7800
    assert all(req.max_output_tokens == 8000 for req in model.step_requests)
    assert reads.scope_ok

    # Replay on the date of the original demo regardless of the test clock.
    payload = result.model_dump(mode="json")
    payload["typed_output"]["local_date"] = "2026-12-20"
    view = cast(dict[str, Any], WorkEvidenceProjection()("demo", payload, result.evidence))
    rows = view["typed_output"]["evidence"]
    overdue = {
        row["fields"]["title"]: row["days_overdue"]
        for row in rows
        if row.get("days_overdue", 0) > 0
    }
    assert len(overdue) == 6 and overdue["Nghiệm thu thanh toán QR"] == 2
    edges = {
        (edge["predecessor_title"], edge["successor_title"])
        for row in rows
        if (edge := row.get("observed_direct_edge"))
    }
    bypass = (
        "Chốt quy tắc ghi nhận giao dịch",
        "Viết bộ kiểm thử với máy chủ giả lập",
        "Kiểm thử giao dịch QR đầu cuối",
        "Nghiệm thu thanh toán QR",
    )
    assert all(pair in edges for pair in pairwise(bypass))
    callback = "Tích hợp callback thanh toán"
    assert (callback, bypass[2]) in edges
    summary = view["work_coverage"]
    assert summary["visible_task_counts"] == {
        "total": 10,
        "done": 3,
        "unfinished": 7,
        "overdue": 6,
        "unfinished_not_overdue": 1,
    }
    assert summary["stored_scores"] == "NOT_CHECKED_IN_THIS_CALL"
    assert summary["completion_dates"] == "NOT_CHECKED_DUE_DATES_ONLY"
    assert summary["formal_acceptance_criteria"] == "NOT_VERIFIED_IN_THIS_CALL"
    paths = summary["visible_project_paths"]
    joins = {j["target"]: j for j in paths["joins"]}
    assert joins[bypass[3]]["root_path_count"] == 3
    assert callback in joins[bypass[2]]["required_predecessors"]
    assert callback in joins[bypass[3]]["ancestors_bypassed_by_some_paths"]
    assert bypass[0] not in joins[bypass[3]]["ancestors_bypassed_by_some_paths"]
    longest = paths["one_longest_path_by_edges"]
    assert len(longest) == 7 and "Xuất bảng đối soát theo ngày" in longest
    assert all(pair in edges for pair in pairwise(longest))
    reach = {r["task"]: r for r in paths["unfinished_reachability"]}
    assert len(reach) == 7
    assert reach[longest[-1]]["unfinished_ancestors"] == 6
    assert reach[longest[1]]["unfinished_descendants"] == 6
    assert reach[longest[1]]["unfinished_direct_successors"] == 1
    assert reach[callback]["unfinished_direct_successors"] == 2
    assert reach[callback]["unfinished_descendants"] == 5
    assert reach[bypass[2]]["unfinished_ancestors"] == 2


@pytest.mark.asyncio
async def test_single_question_can_stop_without_unrelated_reads() -> None:
    loop, reads = checkout("Liệt kê công việc")
    name = "work__read_project_tasks"
    call = {
        "name": name,
        "call_id": "read",
        "arguments": {"project_id": str(reads.records.project.resource_id), "limit": 20},
    }
    model = gateway({"tool_call": call}, final(name))
    result = await loop.run(model)
    assert result.status == AgentRunStatus.COMPLETED and result.tool_calls_used == 1
    assert "work__read_resource" in {t.wire_name for t in model.step_requests[1].tools}


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["missing", "unread", "foreign", "later"])
async def test_incomplete_scope_does_not_complete(failure: str) -> None:
    loop, reads = checkout()
    name = "work__read_project_tasks"
    call = {
        "name": name,
        "call_id": "read",
        "arguments": {
            "project_id": str(
                uuid4() if failure == "foreign" else reads.records.project.resource_id
            ),
            "page": 2 if failure == "later" else 1,
            "limit": 5 if failure in ("unread", "later") else 20,
        },
    }
    report = final(name, "work__read_project_blockers") if failure == "missing" else final(name)
    model = gateway({"tool_call": call}, report, report)
    result = await loop.run(model)
    assert result.status == AgentRunStatus.FAILED and not result.evidence
    if failure == "foreign":
        assert not reads.requests


@pytest.mark.asyncio
async def test_actual_usage_and_unreported_reservations_share_a_hard_limit() -> None:
    loop, _ = checkout()
    await loop.record_model_step((20000, 8000), ModelUsage(12000, 6200))
    await loop.record_model_step((20000, 8000), None)
    assert loop.input_used + loop.output_used == 46200
    await loop.record_model_step((465799, 1), ModelUsage(465799, 1))
    assert loop.input_used + loop.output_used == 512000
    with pytest.raises(SpecialistLoopStop, match="WORK_MODEL_BUDGET_EXHAUSTED") as error:
        await loop.record_model_step((1, 1), ModelUsage(1, 0))
    stop = error.value.budget_stop
    assert stop and stop.code == "TOTAL_TOKENS"
    assert (stop.used, stop.limit, stop.remaining) == (512001, 512000, 0)


@pytest.mark.asyncio
async def test_legacy_budget_keeps_separate_caps() -> None:
    loop, _ = checkout(resource="agent.v1_3_1.yaml")
    assert loop.remaining_tokens() == (24000, 4000)
    with pytest.raises(SpecialistLoopStop, match="WORK_MODEL_BUDGET_EXHAUSTED") as error:
        await loop.record_model_step((10000, 8000), ModelUsage(1, 4001))
    assert error.value.budget_stop and error.value.budget_stop.code == "OUTPUT_TOKENS"


@pytest.mark.parametrize("tool", ["work.read_project_dependencies", "work.read_project_blockers"])
def test_project_reads_require_bound_or_observed_project(tool: str) -> None:
    loop, reads = checkout()
    project = str(reads.records.project.resource_id)
    loop.project_scope.clear()
    assert not loop.target_in_scope(tool, {"project_id": project})
    loop.observed_projects.add(project)
    assert loop.target_in_scope(tool, {"project_id": project})
    assert not loop.target_in_scope(tool, {"project_id": str(uuid4())})


@pytest.mark.asyncio
async def test_output_shrinks_to_balance_after_input_reservation() -> None:
    loop, _ = checkout()
    await loop.run(gateway(final("work__read_project_tasks")))
    request = await loop.prepare_step(1, (), (), None)
    bound, _ = await loop.reserve_model_step(1, 1, request)
    loop.input_used = 512000 - loop.output_used - bound - 421
    reduced = await loop.prepare_step(1, (), (), None)
    assert reduced.max_output_tokens == 421


@pytest.mark.asyncio
async def test_unverified_specialist_notes_cannot_certify_absence() -> None:
    loop, reads = checkout()
    name = "work__read_project_tasks"
    call = {
        "name": name,
        "call_id": "tasks",
        "arguments": {"project_id": str(reads.records.project.resource_id), "limit": 20},
    }
    report = final(name)
    candidate = report["final"]
    assert isinstance(candidate, dict)
    candidate["limitations"] = ["No stored scores", "All tasks unassigned"]
    result = await loop.run(gateway({"tool_call": call}, report))
    assert result.stop_reason == "WORK_INVESTIGATION_VERIFIED"
    assert "No stored scores" not in str(result.typed_output)
    assert "All tasks unassigned" not in str(result.typed_output)
    assert result.typed_output["local_date"]


@pytest.mark.asyncio
async def test_terminal_page_rejects_only_same_filters_without_spending_read() -> None:
    loop, reads = checkout()
    project = str(reads.records.project.resource_id)
    name = "work__read_project_blockers"

    def read(call_id: str, page: int, status: str) -> dict[str, object]:
        return {
            "tool_call": {
                "name": name,
                "call_id": call_id,
                "arguments": {"project_id": project, "page": page, "status": status},
            }
        }

    model = gateway(
        read("first", 1, "ALL"), read("extra", 2, "ALL"), read("open", 1, "OPEN"), final(name)
    )
    result = await loop.run(model)
    assert result.status == AgentRunStatus.COMPLETED
    assert "WORK_END_OF_PAGES" in str(model.step_requests[2].items)
    assert [r.typed_input["status"] for r in reads.requests] == ["ALL", "OPEN"]
    assert loop.calls == 2


@pytest.mark.asyncio
async def test_criterion_lookup_rejects_task_reference_before_dispatch() -> None:
    loop, reads = checkout()
    name = "work__read_project_tasks"
    model = gateway(
        {
            "tool_call": {
                "name": name,
                "call_id": "first",
                "arguments": {"project_id": str(reads.records.project.resource_id), "limit": 20},
            }
        },
        {
            "tool_calls": [
                {
                    "name": "work__read_resource",
                    "call_id": str(i),
                    "arguments": {"resource_type": "ACCEPTANCE_CRITERION", "reference": ref},
                }
                for i, ref in enumerate(("Task title", str(reads.records.tasks[0].resource_id)))
            ]
        },
        final(name),
    )
    result = await loop.run(model)
    assert result.status == AgentRunStatus.COMPLETED
    assert str(model.step_requests[2].items).count("WORK_CRITERION_ID_REQUIRED") == 2
    assert len(reads.requests) == 1


@pytest.mark.asyncio
async def test_work_budget_records_effective_tool_limit_without_changing_wire_result() -> None:
    loop, reads = checkout()
    loop.max_calls = 1
    calls = [
        {
            "name": name,
            "call_id": str(i),
            "arguments": {"project_id": str(reads.records.project.resource_id)},
        }
        for i, name in enumerate(("work__read_project_tasks", "work__read_project_blockers"))
    ]
    result = await loop.run(gateway({"tool_calls": calls}))
    assert result.status == AgentRunStatus.FAILED and result.stop_reason == "BUDGET_EXHAUSTED"
    stop = result.budget_stop
    assert stop and stop.code == "TOOL_BATCH"
    assert (stop.limit, stop.used, stop.remaining, stop.requested, stop.step) == (1, 0, 1, 2, 1)
    assert (stop.charged_input_tokens, stop.charged_output_tokens) == (3900, 4900)
    assert stop.model_attempt_limit == loop.max_steps and stop.tool_call_limit == 1
    assert "budget_stop" not in result.model_dump(mode="json")


@pytest.mark.asyncio
async def test_request_output_overage_is_distinct_from_pooled_limit() -> None:
    loop, _ = checkout()
    with pytest.raises(SpecialistLoopStop) as error:
        await loop.record_model_step((100, 80), ModelUsage(100, 81))
    stop = error.value.budget_stop
    assert stop and stop.code == "REQUEST_OUTPUT_TOKENS" and stop.used == 81
    assert stop.remaining == 0 and stop.limit == 80


@pytest.mark.asyncio
async def test_work_denial_does_not_copy_gateway_error_text() -> None:
    from work_management_ai.runtime.run_budget import BudgetError

    loop, _ = checkout()
    model = gateway(final("work__read_project_tasks"))

    with patch.object(model, "generate_step", side_effect=BudgetError("private provider details")):
        result = await loop.run(model)
    assert result.budget_stop and result.budget_stop.code == "MODEL_RESERVATION_DENIED"
    assert result.budget_stop.remaining is None
    assert result.budget_stop.estimated_token_charges == 1
    assert "private provider details" not in str(result)


@pytest.mark.asyncio
async def test_attempt_limit_and_input_reservation_are_distinct() -> None:
    loop, _ = checkout()
    await loop.run(gateway(final("work__read_project_tasks")))
    request = await loop.prepare_step(1, (), (), None)
    loop.attempts = loop.max_steps
    with pytest.raises(SpecialistLoopStop) as exhausted:
        await loop.reserve_model_step(1, 2, request)
    stop = exhausted.value.budget_stop
    assert stop and stop.code == "MODEL_ATTEMPTS" and stop.remaining == 0
    legacy, _ = checkout(resource="agent.v1_3_1.yaml")
    legacy.input_used = legacy.handoff.budget.max_input_tokens - 10
    with pytest.raises(SpecialistLoopStop) as denied:
        await legacy.reserve_model_step(1, 1, request)
    stop = denied.value.budget_stop
    assert stop and stop.code == "INPUT_TOKENS" and stop.remaining == 10
    assert stop.requested and stop.requested > 10 and legacy.attempts == 0
