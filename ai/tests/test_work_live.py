"""Coverage and token accounting for Work 1.5 without provider traffic."""

from itertools import pairwise
from typing import Any, cast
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
    assert ("Tích hợp callback thanh toán", bypass[2]) in edges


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
    with pytest.raises(SpecialistLoopStop, match="WORK_MODEL_BUDGET_EXHAUSTED"):
        await loop.record_model_step((1, 1), ModelUsage(1, 0))


@pytest.mark.asyncio
async def test_legacy_budget_keeps_separate_caps() -> None:
    loop, _ = checkout(resource="agent.v1_3_1.yaml")
    assert loop.remaining_tokens() == (24000, 4000)
    with pytest.raises(SpecialistLoopStop, match="WORK_MODEL_BUDGET_EXHAUSTED"):
        await loop.record_model_step((10000, 8000), ModelUsage(1, 4001))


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
