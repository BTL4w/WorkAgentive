"""Coverage and token accounting for Work 1.5 without provider traffic."""

import asyncio
import json
from itertools import pairwise
from typing import Any, cast
from unittest.mock import patch
from uuid import uuid4, uuid5

import pytest

from evaluations.skills.ablation.work_live import checkout
from work_management_ai.agents.orchestrator.work_projection import WorkEvidenceProjection
from work_management_ai.agents.work_intelligence.contracts import (
    WorkIntelligenceOutput,
    WorkReadCoverage,
)
from work_management_ai.agents.work_intelligence.evidence import context_reference
from work_management_ai.agents.work_intelligence.tool_loop import WorkInvestigation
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
    assert reach[longest[-1]]["predecessors"] == {"direct": 1, "indirect_only": 5, "total": 6}
    assert reach[longest[1]]["successors"] == {"direct": 1, "indirect_only": 5, "total": 6}
    assert reach[callback]["successors"] == {"direct": 2, "indirect_only": 3, "total": 5}
    assert reach[bypass[2]]["predecessors"] == {"direct": 1, "indirect_only": 1, "total": 2}
    assert joins[bypass[3]]["on_every_root_path"] == [bypass[0]]
    routes = {route["target"]: route for route in paths["root_paths"]}
    for target in (bypass[3], longest[-1]):
        assert routes[target]["total"] == 3
        assert routes[target]["paths_via_ancestor"][callback] == 2
    assert routes[longest[-1]]["paths_via_ancestor"][bypass[3]] == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("manifest", ["agent.v1_5.yaml", "agent.v1_6.yaml"])
async def test_single_question_can_stop_without_unrelated_reads(manifest: str) -> None:
    loop, reads = checkout("Liệt kê công việc", resource=manifest)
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
@pytest.mark.parametrize("failure", ["missing", "unread", "foreign", "later", "empty"])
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
    report = final("work__read_project_blockers") if failure == "missing" else final(name)
    if failure == "empty":
        report = final()
    model = gateway({"tool_call": call}, report, report)
    result = await loop.run(model)
    assert result.status == AgentRunStatus.FAILED and not result.evidence
    if failure == "foreign":
        assert not reads.requests
    else:
        expected = {
            "missing": "WORK_SOURCE_UNVERIFIED",
            "empty": "WORK_NO_SOURCES",
            "unread": "WORK_UNREAD_PAGE",
            "later": "WORK_PAGE_CHAIN_GAP",
        }
        assert result.stop_reason == "WORK_EVIDENCE_INCOMPLETE"
        assert result.verifier_results[0].safe_codes[1] == expected[failure]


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
async def test_terminal_page_and_covered_blocker_subset_do_not_spend_reads() -> None:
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
    assert "WORK_SCOPE_ALREADY_READ" in str(model.step_requests[3].items)
    assert [r.typed_input["status"] for r in reads.requests] == ["ALL"]
    assert loop.calls == 1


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
    result = await loop.run(gateway({"tool_calls": calls}, {"tool_calls": calls}))
    assert not reads.requests and result.tool_calls_used == 0
    assert result.status == AgentRunStatus.FAILED and result.stop_reason == "BUDGET_EXHAUSTED"
    stop = result.budget_stop
    assert stop and stop.code == "TOOL_BATCH"
    assert (stop.limit, stop.used, stop.remaining, stop.requested, stop.step) == (1, 0, 1, 2, 2)
    assert (stop.charged_input_tokens, stop.charged_output_tokens) == (7800, 9800)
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


@pytest.mark.asyncio
@pytest.mark.parametrize("repair", ["incomplete", "corrected", "unverified"])
async def test_partial_graph_after_complete_project_read(repair: str) -> None:
    loop, reads = checkout()
    project = str(reads.records.project.resource_id)
    tasks = "work__read_project_tasks"
    edges = "work__read_project_dependencies"
    graph = "work__read_dependency_graph"
    calls = [
        {"name": name, "call_id": name, "arguments": {"project_id": project}}
        for name in (tasks, edges)
    ]
    graph_call = {
        "name": graph,
        "call_id": "graph",
        "arguments": {
            "task_id": str(reads.records.tasks[0].resource_id),
            "direction": "BOTH",
            "max_depth": 6,
            "page": 1,
            "limit": 5,
        },
    }
    report = final(tasks, edges, graph)
    retry = report
    if repair == "corrected":
        retry = final(tasks, edges)
    if repair == "unverified":
        retry = final(tasks, edges, graph, "untrusted_source")
    model = gateway({"tool_calls": calls}, {"tool_call": graph_call}, report, retry)
    result = await loop.run(model)
    codes = result.verifier_results[0].safe_codes
    assert "WORK_UNREAD_PAGE" in str(model.step_requests[-1].items[-1].content)
    if repair == "unverified":
        assert result.status == AgentRunStatus.FAILED and not result.evidence
        assert codes == ("WORK_EVIDENCE_INCOMPLETE", "WORK_SOURCE_UNKNOWN")
        assert "untrusted_source" not in str(result.model_dump())
        return
    assert result.status == AgentRunStatus.COMPLETED
    if repair == "corrected":
        assert result.stop_reason == "WORK_INVESTIGATION_VERIFIED" and not codes
        return
    assert result.stop_reason == "WORK_VERIFIED_EVIDENCE_ONLY"
    assert codes == ("WORK_UNREAD_PAGE", "WORK_READ_DEPENDENCY_GRAPH")
    output = WorkIntelligenceOutput.model_validate(result.typed_output)
    assert not output.claims and output.limitations
    assert output.read_coverage[-1].next_page == 2
    assert {row.evidence_id for row in output.evidence} == {
        row.evidence_id for row in (*reads.records.tasks, *reads.records.edges)
    }
    payload = result.model_dump(mode="json")
    view = cast(dict[str, Any], WorkEvidenceProjection()("partial", payload, result.evidence))
    assert len(view["work_coverage"]["visible_project_paths"]["one_longest_path_by_edges"]) == 7
    with patch.object(loop, "authorize", side_effect=SpecialistLoopStop("WORK_CONTEXT_CHANGED")):
        denied = await loop.fallback("WORK_EVIDENCE_INCOMPLETE")
    assert denied.status == AgentRunStatus.FAILED and not denied.evidence
    assert denied.stop_reason == "WORK_CONTEXT_CHANGED"
    exhausted = await loop.fallback("BUDGET_EXHAUSTED")
    assert exhausted.status == AgentRunStatus.FAILED and not exhausted.evidence


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"resolution": "AMBIGUOUS"}, "WORK_SOURCE_AMBIGUOUS"),
        ({"resolution": "NOT_FOUND"}, "WORK_SOURCE_NOT_FOUND"),
        ({"depth_limited": True}, "WORK_DEPTH_LIMIT"),
        ({"page_limited": True}, "WORK_PAGE_LIMIT"),
        ({"next_page": 2}, "WORK_UNREAD_PAGE"),
        ({"filters": {"page": 2}, "next_page": 3}, "WORK_PAGE_CHAIN_GAP"),
        ({}, None),
    ],
)
def test_page_diagnostic_matches_coverage(changes: dict[str, object], reason: str | None) -> None:
    page = WorkReadCoverage.model_validate(
        {
            "tool": "work.read_dependency_graph",
            "filters": {"page": 1},
            "resolution": "UNIQUE",
            "read": 1,
            "shown": 1,
            "omitted": 0,
            **changes,
        }
    )
    assert page.coverage_gap([page]) == reason
    assert page.covered([page]) == (reason is None)


@pytest.mark.asyncio
@pytest.mark.parametrize("missing", ["work__read_project_blockers", "untrusted_source"])
async def test_complete_project_graph_survives_rejected_extra_source(missing: str) -> None:
    loop, reads = checkout()
    edges = "work__read_project_dependencies"
    call = {
        "name": edges,
        "call_id": "edges",
        "arguments": {"project_id": str(reads.records.project.resource_id)},
    }
    report = final(edges, missing)
    result = await loop.run(gateway({"tool_call": call}, report, report))
    assert result.stop_reason == "WORK_VERIFIED_EVIDENCE_ONLY"
    assert result.status == AgentRunStatus.COMPLETED
    expected = "WORK_SOURCE_UNKNOWN" if missing == "untrusted_source" else "WORK_SOURCE_UNVERIFIED"
    assert result.verifier_results[0].safe_codes == (expected,)
    output = WorkIntelligenceOutput.model_validate(result.typed_output)
    assert not output.claims and output.limitations
    assert {p.tool for p in output.read_coverage} == {"work.read_project_dependencies"}
    assert {r.evidence_id for r in output.evidence if r.resource_type == "DEPENDENCY"} == {
        row.evidence_id for row in reads.records.edges
    }
    assert missing not in str(result.model_dump())


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["work__read_project_tasks", "work__read_project_blockers"])
async def test_complete_scope_survives_missing_extra_source(name: str) -> None:
    loop, reads = checkout()
    call = {
        "name": name,
        "call_id": "first",
        "arguments": {"project_id": str(reads.records.project.resource_id)},
    }
    report = final(name, "work__read_project_dependencies")
    result = await loop.run(gateway({"tool_call": call}, report, report))
    assert result.stop_reason == "WORK_VERIFIED_EVIDENCE_ONLY"
    assert result.verifier_results[0].safe_codes == ("WORK_SOURCE_UNVERIFIED",)
    output = WorkIntelligenceOutput.model_validate(result.typed_output)
    assert output.evidence and output.limitations and not output.claims
    assert {p.tool.replace(".", "__") for p in output.read_coverage} == {name}
    assert not any(row.resource_type == "DEPENDENCY" for row in output.evidence)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "requested", "count"),
    [("ALL", "OPEN", 1), ("OPEN", "OPEN", 1), ("RESOLVED", "OPEN", 2), ("OPEN", "ALL", 2)],
)
async def test_project_blocker_coverage_respects_task_and_status(
    status: str, requested: str, count: int
) -> None:
    loop, reads = checkout()
    name = "work__read_project_blockers"
    first = {
        "name": name,
        "call_id": "first",
        "arguments": {"project_id": str(reads.records.project.resource_id), "status": status},
    }
    task = next(
        b.fields["task_id"] for b in reads.records.blockers if status in ("ALL", b.fields["status"])
    )
    second = {
        "name": "work__read_blockers",
        "call_id": "subset",
        "arguments": {"task_id": task, "status": requested},
    }
    result = await loop.run(gateway({"tool_call": first}, {"tool_call": second}, final(name)))
    assert result.status == AgentRunStatus.COMPLETED
    assert loop.calls == len(reads.requests) == count
    assert len(loop.pages) == count


def test_coverage_checks_entire_chain_for_same_filters_only() -> None:
    def page(number: int, more: int | None, status: str = "ALL") -> WorkReadCoverage:
        return WorkReadCoverage(
            tool="work.read_project_blockers",
            resolution="UNIQUE",
            filters={"project_id": "p", "page": number, "status": status},
            read=1,
            shown=1,
            omitted=0,
            next_page=more,
        )

    a, b, c = page(1, 2), page(2, 3), page(3, None)
    other = page(1, None, "OPEN")
    assert a.covered([a, b]) and not a.scope_covered([a, b])
    assert not c.scope_covered([b, c])
    assert other.scope_covered([other, a, b])
    assert a.scope_covered([c, b, a])


@pytest.mark.asyncio
async def test_complete_and_incomplete_scopes_of_same_tool_are_distinct() -> None:
    loop, reads = checkout()
    name = "work__read_project_tasks"
    project_id = str(reads.records.project.resource_id)
    calls = [
        {
            "name": name,
            "call_id": str(limit),
            "arguments": {"project_id": project_id, "limit": limit},
        }
        for limit in (5, 20)
    ]
    report = final(name)
    result = await loop.run(gateway({"tool_calls": calls}, report, report))
    assert result.stop_reason == "WORK_VERIFIED_EVIDENCE_ONLY"
    assert result.verifier_results[0].safe_codes == ("WORK_UNREAD_PAGE", "WORK_READ_PROJECT_TASKS")
    output = WorkIntelligenceOutput.model_validate(result.typed_output)
    assert len(output.evidence) == 10 and not output.claims
    assert {p.filters["limit"]: p.next_page for p in output.read_coverage} == {5: 2, 20: None}


@pytest.mark.asyncio
async def test_empty_page_cannot_support_recovery_for_missing_source() -> None:
    loop, reads = checkout()
    name = "work__read_project_tasks"
    call = {
        "name": name,
        "call_id": "empty",
        "arguments": {"project_id": str(reads.records.project.resource_id), "assigned_to_me": True},
    }
    report = final(name, "work__read_project_dependencies")
    result = await loop.run(gateway({"tool_call": call}, report, report))
    assert result.status == AgentRunStatus.FAILED and not result.evidence
    assert result.stop_reason == "WORK_EVIDENCE_INCOMPLETE"


@pytest.mark.asyncio
@pytest.mark.parametrize(("limit", "used", "requested"), [(8, 5, 4), (4, 3, 2)])
async def test_work_repairs_whole_batch_before_dispatch(
    limit: int, used: int, requested: int
) -> None:
    loop, reads = checkout("Kiểm tra lại điểm nghẽn và rủi ro tiến độ của dự án vừa đọc")
    loop.max_calls = limit
    project = str(reads.records.project.resource_id)
    tasks = "work__read_project_tasks"
    resource = "work__read_resource"
    blockers = "work__read_project_blockers"

    def task_read(index: int) -> dict[str, object]:
        return {
            "name": resource,
            "call_id": f"resource{index}",
            "arguments": {
                "resource_type": "TASK",
                "reference": str(reads.records.tasks[index].resource_id),
            },
        }

    chosen = {"name": blockers, "call_id": "chosen", "arguments": {"project_id": project}}
    prior = [task_read(i) for i in range(used - 1)]
    rejected = [task_read(i) for i in range(used, used + requested - 1)]
    rejected.append({**chosen, "call_id": "reject"})
    model = gateway(
        {"tool_call": {"name": tasks, "call_id": "project", "arguments": {"project_id": project}}},
        {"tool_calls": prior},
        {"tool_calls": rejected},
        {"tool_call": chosen},
        final(tasks, resource, blockers),
    )
    result = await loop.run(model)
    assert result.status == AgentRunStatus.COMPLETED
    assert result.tool_calls_used == len(reads.requests) == used + 1
    assert result.model_attempts_used == len(model.step_requests) == 5
    assert reads.requests[-1].tool_id == "work.read_project_blockers"
    assert reads.scope_ok
    output = WorkIntelligenceOutput.model_validate(result.typed_output)
    assert {row.evidence_id for row in output.evidence} == {
        row.evidence_id for row in (*reads.records.tasks, *reads.records.blockers)
    }
    assert any(row.fields.get("title") == "Kích hoạt sandbox ngân hàng" for row in output.evidence)
    repair = model.step_requests[3].items
    assert [item.call.call_id for item in repair if item.call] == [
        "project",
        *(item["call_id"] for item in prior),
    ]
    assert json.loads(str(repair[-3].content)) == {
        "status": "REJECTED",
        "safe_code": "TOOL_BATCH",
        "available_slots": limit - used,
        "requested_slots": requested,
        "verification_slots": 0,
        "dispatched": 0,
        "proposed_calls": requested,
        "unique_new_calls": requested,
    }


@pytest.mark.asyncio
async def test_work_risk_verification_prevents_partial_batch_dispatch() -> None:
    loop, reads = checkout()
    loop.max_calls = 3
    tasks = "work__read_project_tasks"
    risk = {
        "name": "risk__read",
        "call_id": "risk",
        "arguments": {"task_reference": str(reads.records.tasks[0].resource_id)},
    }
    blockers = {
        "name": "work__read_project_blockers",
        "call_id": "extra",
        "arguments": {"project_id": str(reads.records.project.resource_id)},
    }
    model = gateway(
        {"tool_call": {**blockers, "name": tasks, "call_id": "tasks"}},
        {"tool_calls": [blockers, risk, {**risk, "call_id": "duplicate"}]},
        {"tool_call": {**risk, "call_id": "retry"}},
        final(tasks, "risk__read"),
    )
    result = await loop.run(model)
    assert result.status == AgentRunStatus.COMPLETED
    assert [r.tool_id for r in reads.requests] == [
        "work.read_project_tasks",
        "risk.read",
        "risk.read",
    ]
    feedback = json.loads(str(model.step_requests[2].items[-3].content))
    assert (
        feedback["proposed_calls"],
        feedback["unique_new_calls"],
        feedback["verification_slots"],
    ) == (3, 2, 1)
    assert not model.step_requests[3].tools


@pytest.mark.asyncio
@pytest.mark.parametrize("goal", [False, True])
async def test_oversized_requested_handoff_fails_before_publication(goal: bool) -> None:
    loop, reads = checkout(resource="agent.v1_7.yaml") if goal else checkout()
    tasks = "work__read_project_tasks"
    args = {"project_id": str(reads.records.project.resource_id)}
    model = gateway(
        {"tool_calls": [goal_call(tasks, "tasks", args, None, "START")]}
        if goal
        else {"tool_call": {"name": tasks, "call_id": "tasks", "arguments": args}},
        {
            "final": {
                **cast(dict[str, object], final(tasks)["final"]),
                "requested_handoff": {
                    "target_capability": "risk.explain",
                    "objective": "Explain risk",
                },
            }
        },
    )
    with patch(
        "work_management_ai.runtime.delegation.work_records_fit", return_value=False
    ) as fits:
        result = await loop.run(model)
    fits.assert_called_once()
    assert result.stop_reason == "TOOL_OUTPUT_LIMIT"
    assert result.status == AgentRunStatus.FAILED and not result.evidence
    assert result.budget_stop is None and result.requested_handoff is None
    assert len(model.step_requests) == 2 and len(reads.requests) == 1


@pytest.mark.asyncio
async def test_work_ledger_denial_is_not_batch_repair() -> None:
    from work_management_ai.runtime.run_budget import BudgetError

    loop, reads = checkout()
    model = gateway(
        {
            "tool_call": {
                "name": "work__read_project_tasks",
                "call_id": "tasks",
                "arguments": {"project_id": str(reads.records.project.resource_id)},
            }
        }
    )
    with patch.object(reads, "execute", side_effect=BudgetError("TOOL_ATTEMPT_ALREADY_RESERVED")):
        result = await loop.run(model)
    assert result.status == AgentRunStatus.FAILED
    assert result.budget_stop and result.budget_stop.code == "TOOL_RESERVATION_DENIED"
    assert len(model.step_requests) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("duplicate", [True, False])
async def test_repair_with_existing_verified_scope(duplicate: bool) -> None:
    loop, reads = checkout()
    loop.max_calls = 4
    tasks = "work__read_project_tasks"
    risk = "risk__read"
    task = str(reads.records.tasks[0].resource_id)
    project = str(reads.records.project.resource_id)
    read = {"name": risk, "call_id": "initial", "arguments": {"task_reference": task}}
    first = {"name": tasks, "arguments": {"project_id": project}, "call_id": "project"}
    model = gateway(
        {"tool_call": first},
        {"tool_call": read},
        {
            "tool_calls": [
                {"name": name, "call_id": name, "arguments": {"project_id": project}}
                for name in ("work__read_project_blockers", "work__read_project_dependencies")
            ]
        },
        {"tool_call": {**first, "call_id": "again"}} if duplicate else final(tasks, risk),
    )
    result = await loop.run(model)
    assert len(model.step_requests) == 4
    feedback = json.loads(str(model.step_requests[3].items[-3].content))
    assert feedback["available_slots"] == 1
    if duplicate:
        assert result.status == AgentRunStatus.FAILED and result.stop_reason == "NO_PROGRESS"
        assert not result.evidence and len(reads.requests) == 2
    else:
        assert result.status == AgentRunStatus.COMPLETED
        assert [r.tool_id for r in reads.requests] == [
            "work.read_project_tasks",
            "risk.read",
            "risk.read",
        ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("manifest", "grant"),
    [
        ("agent.v1_5.yaml", 8),
        ("agent.v1_6.yaml", 8),
        ("agent.v1_6.yaml", 9),
        ("agent.v1_6.yaml", 11),
    ],
)
async def test_work_expands_after_progress_only_within_held_grant(
    manifest: str, grant: int
) -> None:
    loop, reads = checkout("Kiểm tra tiếp điểm nghẽn của dự án", resource=manifest)
    loop.max_calls = grant
    project = str(reads.records.project.resource_id)
    tasks, edges, blockers = (
        "work__read_project_tasks",
        "work__read_project_dependencies",
        "work__read_project_blockers",
    )
    resource = "work__read_resource"

    def project_call(name: str) -> dict[str, object]:
        return {"name": name, "call_id": name, "arguments": {"project_id": project}}

    def detail(i: int) -> dict[str, object]:
        return {
            "name": resource,
            "call_id": f"t{i}",
            "arguments": {
                "resource_type": "TASK",
                "reference": str(reads.records.tasks[i].resource_id),
            },
        }

    proposal = [detail(i) for i in range(3, 6)] + [project_call(blockers)]
    steps: list[dict[str, object]] = [
        {"tool_call": project_call(tasks)},
        {"tool_calls": [detail(0), detail(1), detail(2), project_call(edges)]},
        {"tool_calls": proposal},
    ]
    if grant == 8:
        steps.append({"tool_call": project_call(blockers)})
    model = gateway(*steps, final(tasks, edges, resource, blockers))
    result = await loop.run(model)
    assert result.status == AgentRunStatus.COMPLETED and reads.scope_ok
    assert len(reads.requests) == result.tool_calls_used == (6 if grant == 8 else 9)
    assert result.model_attempts_used == (5 if grant == 8 else 4)
    assert loop.read_window == (8 if grant == 8 else 9)
    assert ("TOOL_BATCH" in str(model.step_requests[3].items)) == (grant == 8)
    assert {x.evidence_id for x in reads.records.blockers} <= loop.evidence.keys()


@pytest.mark.asyncio
@pytest.mark.parametrize("manifest", ["agent.v1_5.yaml", "agent.v1_6.yaml"])
async def test_work_local_denials_do_not_spend_remaining_ledger_reads(manifest: str) -> None:
    loop, reads = checkout(resource=manifest)
    loop.max_calls = 4
    project = str(reads.records.project.resource_id)
    tasks = "work__read_project_tasks"
    edges = "work__read_project_dependencies"
    blockers = "work__read_project_blockers"
    steps: list[dict[str, object]] = [
        {
            "tool_calls": [
                {"name": tasks, "call_id": "t", "arguments": {"project_id": project}},
                *[
                    {
                        "name": "work__read_resource",
                        "call_id": str(i),
                        "arguments": {
                            "resource_type": "ACCEPTANCE_CRITERION",
                            "reference": f"unknown{i}",
                        },
                    }
                    for i in range(2)
                ],
            ]
        },
        {
            "tool_calls": [
                {"name": n, "call_id": n, "arguments": {"project_id": project}}
                for n in (edges, blockers)
            ]
        },
    ]
    if not loop.policy:
        steps.append(
            {"tool_call": {"name": edges, "call_id": "retry", "arguments": {"project_id": project}}}
        )
    model = gateway(*steps, final(tasks, edges, blockers) if loop.policy else final(tasks, edges))
    result = await loop.run(model)
    assert result.status == AgentRunStatus.COMPLETED
    if not loop.policy:
        assert (
            loop.staged_reads == 4
            and result.tool_calls_used == 2
            and result.model_attempts_used == 4
        )
        return
    assert loop.staged_reads == 5 and len(reads.requests) == result.tool_calls_used == 3
    assert result.model_attempts_used == 3


@pytest.mark.asyncio
async def test_work_alternating_repeated_scopes_stop_without_new_reads() -> None:
    loop, reads = checkout(resource="agent.v1_6.yaml")
    project = str(reads.records.project.resource_id)
    names = ("work__read_project_tasks", "work__read_project_dependencies")
    steps: list[dict[str, object]] = [
        {
            "tool_call": {
                "name": names[i % 2],
                "call_id": str(i),
                "arguments": {"project_id": project},
            }
        }
        for i in range(4)
    ]
    model = gateway(*steps)
    result = await loop.run(model)
    assert result.status == AgentRunStatus.FAILED and result.stop_reason == "NO_PROGRESS"
    assert len(reads.requests) == 2 and not result.evidence
    assert "no evidence or coverage" in str(model.step_requests[3].items)


@pytest.mark.asyncio
@pytest.mark.parametrize("revoked", [False, True])
async def test_group_risk_verification_charges_each_item_and_fails_closed(revoked: bool) -> None:
    from uuid import UUID

    from work_management_ai.runtime.contracts import ActorReference, ToolExecutorPort

    loop, reads = checkout(resource="agent.v1_6.yaml")
    loop.max_calls = 5
    tasks = "work__read_project_tasks"
    ids = [task.resource_id for task in reads.records.tasks[:2]]
    batches: list[int] = []

    async def check(actor: ActorReference, pins: dict[UUID, tuple[int, str]]) -> ToolExecutorPort:
        assert actor == reads.actor and set(pins) == set(ids)
        assert all(version == 1 and len(fp) == 64 for version, fp in pins.values())
        batches.append(len(pins))
        if revoked:
            raise ValueError("revoked")
        return reads

    loop.risk_checks = check
    model = gateway(
        {
            "tool_call": {
                "name": tasks,
                "call_id": "tasks",
                "arguments": {"project_id": str(reads.records.project.resource_id)},
            }
        },
        {
            "tool_calls": [
                {
                    "name": "risk__read",
                    "call_id": str(i),
                    "arguments": {"task_reference": str(task)},
                }
                for i, task in enumerate(ids)
            ]
        },
        final(tasks, "risk__read"),
    )
    result = await loop.run(model)
    assert batches == [2] and result.tool_calls_used == 5
    assert not model.step_requests[-1].tools
    if revoked:
        assert result.status == AgentRunStatus.FAILED and not result.evidence
        assert result.stop_reason == "WORK_CONTEXT_CHANGED"
    else:
        assert result.status == AgentRunStatus.COMPLETED and len(reads.requests) == 5


@pytest.mark.asyncio
@pytest.mark.parametrize(("manifest", "count"), [("agent.v1_5.yaml", 3), ("agent.v1_6.yaml", 5)])
async def test_risk_coverage_under_same_run_limit(manifest: str, count: int) -> None:
    loop, reads = checkout("Đối chiếu điểm đã lưu của năm việc đầu", resource=manifest)
    # One handoff is already charged against the shared pool of twelve.
    loop.max_calls = min(loop.max_calls, 11)
    tasks = "work__read_project_tasks"
    risk = "risk__read"

    def score(index: int, attempt: int) -> dict[str, object]:
        return {
            "name": risk,
            "call_id": f"risk-{attempt}-{index}",
            "arguments": {"task_reference": str(reads.records.tasks[index].resource_id)},
        }

    model = gateway(
        {
            "tool_call": {
                "name": tasks,
                "call_id": "tasks",
                "arguments": {"project_id": str(reads.records.project.resource_id)},
            }
        },
        {"tool_calls": [score(i, 1) for i in range(4)]},
        {"tool_calls": [score(i, 2) for i in (range(3) if count == 3 else range(4, 5))]},
        final(tasks, risk),
    )
    result = await loop.run(model)
    assert result.status == AgentRunStatus.COMPLETED and reads.scope_ok
    assert result.model_attempts_used == 4 and result.tool_calls_used == 1 + 2 * count
    records = WorkIntelligenceOutput.model_validate(result.typed_output).evidence
    contexts = [x for x in records if x.resource_type == "RISK_CONTEXT"]
    assert {x.resource_id for x in contexts} == {t.resource_id for t in reads.records.tasks[:count]}
    # These synthetic tasks have no stored score. More reads cannot create one.
    assert all(x.fields["state"] == "UNAVAILABLE" and x.fields["score"] is None for x in contexts)


@pytest.mark.asyncio
async def test_following_graph_pages_with_known_rows_is_progress() -> None:
    loop, reads = checkout(resource="agent.v1_6.yaml")
    tasks = "work__read_project_tasks"
    edges = "work__read_project_dependencies"
    graph = "work__read_dependency_graph"
    project = str(reads.records.project.resource_id)
    steps: list[dict[str, object]] = [
        {
            "tool_calls": [
                {"name": name, "call_id": name, "arguments": {"project_id": project}}
                for name in (tasks, edges)
            ]
        }
    ]
    for page in (1, 2, 3):
        steps.append(
            {
                "tool_call": {
                    "name": graph,
                    "call_id": str(page),
                    "arguments": {
                        "task_id": str(reads.records.tasks[0].resource_id),
                        "direction": "BOTH",
                        "max_depth": 6,
                        "page": page,
                        "limit": 5,
                    },
                }
            }
        )
    result = await loop.run(gateway(*steps, final(tasks, edges, graph)))
    assert result.status == AgentRunStatus.COMPLETED and loop.stalled_batches == 0
    assert [q.page for q in reads.graph_queries] == [1, 2, 3]


def goal_call(
    name: str,
    identifier: str,
    args: dict[str, str],
    source: str | None,
    assessment: str = "ADVANCED",
) -> dict[str, object]:
    return {
        "name": name,
        "call_id": identifier,
        "arguments": {
            **args,
            "investigation": {
                "assessment": assessment,
                "source_call_id": source,
                "unresolved": "Which tasks lack a verified risk score?",
                "expected_gain": f"Check risk coverage for {identifier}",
            },
        },
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario", ["progress", "full", "invented", "unrelated", "limited"])
async def test_goal_reads_soft_limit_and_verified_extension(scenario: str) -> None:
    loop, reads = checkout(resource="agent.v1_7.yaml")
    loop.max_calls = 20 if scenario == "limited" else 23
    tasks = "work__read_project_tasks"
    edges = "work__read_project_dependencies"
    risk = "risk__read"
    project = {"project_id": str(reads.records.project.resource_id)}
    sources = (
        (tasks, edges, "work__read_project_blockers") if scenario == "full" else (tasks, edges)
    )
    steps: list[dict[str, object]] = [
        {"tool_calls": [goal_call(t, t, project, None, "START") for t in sources]}
    ]
    for batch, group in enumerate(((0, 1), (2, 3), (4, 5), (6, 7, 8), (9,)), 1):
        source: str | None = f"R{batch}.1"
        assessment = "ADVANCED"
        if group == (9,):
            if scenario == "limited":
                break
            if scenario == "invented":
                source = "unknown"
            if scenario == "unrelated":
                source = None
                assessment = "NO_GAIN"
        steps.append(
            {
                "tool_calls": [
                    goal_call(
                        risk,
                        f"r{i}",
                        {"task_reference": str(reads.records.tasks[i].resource_id)},
                        source,
                        assessment,
                    )
                    for i in group
                ]
            }
        )
    model = gateway(*steps, final(*sources, risk))
    result = await loop.run(model)
    if scenario in ("invented", "unrelated"):
        assert result.stop_reason == (
            "WORK_SOURCE_INVALID" if scenario == "invented" else "NO_PROGRESS"
        ), result.stop_reason
        assert len(reads.requests) == 11 and not result.evidence
    else:
        assert result.status == AgentRunStatus.COMPLETED, result.stop_reason
        assert result.tool_calls_used == {"limited": 20, "progress": 22, "full": 23}[scenario]
        output = WorkIntelligenceOutput.model_validate(result.typed_output)
        expected = reads.records.tasks[:9] if scenario == "limited" else reads.records.tasks
        assert {r.resource_id for r in output.evidence if r.resource_type == "RISK_CONTEXT"} == {
            t.resource_id for t in expected
        }
        assert result.model_attempts_used == len(steps) + 1
        assert not model.step_requests[-1].tools
    assert all("investigation" not in read.typed_input for read in reads.requests)


@pytest.mark.asyncio
@pytest.mark.parametrize("duplicate", [True, False])
async def test_goal_reads_stop_when_explanations_change_without_goal_progress(
    duplicate: bool,
) -> None:
    loop, reads = checkout(resource="agent.v1_7.yaml")
    tasks = "work__read_project_tasks"
    project = {"project_id": str(reads.records.project.resource_id)}
    steps = [goal_call(tasks, "a", project, None, "START")]
    if duplicate:
        steps.extend(goal_call(tasks, i, project, "a") for i in ("b", "c"))
    else:
        steps.append(goal_call("work__read_project_dependencies", "b", project, None, "NO_GAIN"))
        steps.append(goal_call("work__read_project_blockers", "c", project, None, "NO_GAIN"))
    responses: list[dict[str, object]] = [{"tool_call": c} for c in steps]
    result = await loop.run(gateway(*responses))
    assert result.stop_reason == "NO_PROGRESS", result.stop_reason
    assert len(reads.requests) == (1 if duplicate else 2)
    assert not result.evidence


def test_goal_reads_run_budget_bounds() -> None:
    from pydantic import ValidationError

    from work_management_ai.runtime.tool_loop_contracts import ToolLoopLimits

    assert ToolLoopLimits().total_tool_calls == 12
    assert ToolLoopLimits(total_tool_calls=24).total_tool_calls == 24
    with pytest.raises(ValidationError):
        ToolLoopLimits(total_tool_calls=25)


@pytest.mark.asyncio
async def test_goal_reads_can_finish_after_one_useful_read() -> None:
    loop, reads = checkout(resource="agent.v1_7.yaml")
    tasks = "work__read_project_tasks"
    project = {"project_id": str(reads.records.project.resource_id)}
    model = gateway({"tool_call": goal_call(tasks, "tasks", project, None, "START")}, final(tasks))
    result = await loop.run(model)
    assert result.status == AgentRunStatus.COMPLETED
    assert (result.model_attempts_used, result.tool_calls_used) == (2, 1)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("assessment", "source"),
    [("ADVANCED", "provider-id"), ("ADVANCED", None), ("ADVANCED", "R1.3"), ("START", None)],
)
async def test_goal_reads_repair_invalid_reference_before_dispatch(
    assessment: str, source: str | None
) -> None:
    loop, reads = checkout(resource="agent.v1_7.yaml")
    tasks, edges, blockers = (
        "work__read_project_tasks",
        "work__read_project_dependencies",
        "work__read_project_blockers",
    )
    project = {"project_id": str(reads.records.project.resource_id)}
    model = gateway(
        {"tool_call": goal_call(tasks, "provider-id", project, None, "START")},
        {
            "tool_calls": [
                goal_call(edges, "rejected-edge", project, "R1.1"),
                goal_call(blockers, "rejected-blocker", project, source, assessment),
            ]
        },
        {
            "tool_calls": [
                goal_call(edges, "edge", project, "R1.1"),
                goal_call(blockers, "blocker", project, "R1.1"),
            ]
        },
        final(tasks, edges, blockers),
    )
    result = await loop.run(model)
    assert result.status == AgentRunStatus.COMPLETED, result.stop_reason
    assert (result.model_attempts_used, result.tool_calls_used) == (4, 3)
    assert sorted(x.call_id for x in reads.requests) == sorted(
        str(uuid5(loop.run_id, name)) for name in ("provider-id", "edge", "blocker")
    )
    assert loop.latest_sources == {"R2.1": "edge", "R2.2": "blocker"}
    repair = model.step_requests[2]
    assert "WORK_SOURCE_INVALID" in str(repair.items)
    assert "Allowed source_ref values: R1.1." in str(repair.items)
    assert "rejected-edge" not in str(repair.items)
    results = [item.content for item in repair.items if item.kind == "tool_result"]
    assert len(results) == 1 and isinstance(results[0], dict) and results[0]["source_ref"] == "R1.1"
    assert all("investigation" not in x.typed_input for x in reads.requests)


@pytest.mark.asyncio
async def test_goal_reads_expire_previous_refs_and_stop_after_one_repair() -> None:
    loop, reads = checkout(resource="agent.v1_7.yaml")
    project = {"project_id": str(reads.records.project.resource_id)}
    tasks, edges, blockers = (
        "work__read_project_tasks",
        "work__read_project_dependencies",
        "work__read_project_blockers",
    )
    model = gateway(
        {"tool_call": goal_call(tasks, "a", project, None, "START")},
        {"tool_call": goal_call(edges, "b", project, "R1.1")},
        {"tool_call": goal_call(blockers, "c", project, "R1.1")},
        {"tool_call": goal_call(blockers, "d", project, "R1.1")},
        final(tasks, edges),
    )
    result = await loop.run(model)
    assert result.stop_reason == result.safe_error_code == "WORK_SOURCE_INVALID"
    assert result.status == AgentRunStatus.FAILED and not result.evidence
    assert [x.tool_id for x in reads.requests] == [
        "work.read_project_tasks",
        "work.read_project_dependencies",
    ]
    assert len(model.step_requests) == 4
    assert "Allowed source_ref values: R2.1." in str(model.step_requests[-1].items)


@pytest.mark.asyncio
@pytest.mark.parametrize("mixed", [False, True])
async def test_goal_reads_local_denial_never_creates_a_source(mixed: bool) -> None:
    loop, reads = checkout(resource="agent.v1_7.yaml")
    tasks, edges = "work__read_project_tasks", "work__read_project_dependencies"
    project = {"project_id": str(reads.records.project.resource_id)}
    denied = goal_call(
        "work__read_resource",
        "x",
        {"resource_type": "ACCEPTANCE_CRITERION", "reference": "unknown"},
        None,
        "START",
    )
    first = [denied]
    if mixed:
        first.append(goal_call(tasks, "a", project, None, "START"))
    model = gateway(
        {"tool_calls": first},
        {"tool_call": goal_call(edges, "bad", project, "R1.1")},
        {
            "tool_call": goal_call(
                edges, "b", project, "R1.2" if mixed else None, "ADVANCED" if mixed else "START"
            )
        },
        final(tasks, edges) if mixed else final(edges),
    )
    result = await loop.run(model)
    assert result.status == AgentRunStatus.COMPLETED, result.stop_reason
    assert [x.tool_id for x in reads.requests] == (
        ["work.read_project_tasks", "work.read_project_dependencies"]
        if mixed
        else ["work.read_project_dependencies"]
    )
    assert "R1.1" not in str(model.step_requests[2].items)
    expected = "Allowed source_ref values: R1.2." if mixed else "No successful reads yet."
    assert expected in str(model.step_requests[2].items)


@pytest.mark.asyncio
async def test_goal_reads_revoked_before_repair_cannot_reuse_sources() -> None:
    loop, reads = checkout(resource="agent.v1_7.yaml")
    tasks, edges = "work__read_project_tasks", "work__read_project_dependencies"
    project = {"project_id": str(reads.records.project.resource_id)}
    model = gateway(
        {"tool_call": goal_call(tasks, "a", project, None, "START")},
        {"tool_call": goal_call(edges, "bad", project, "unknown")},
        {"tool_call": goal_call(edges, "b", project, "R1.1")},
    )

    class Revoked:
        async def verify(self, handoff: Any) -> None:
            if len(model.step_requests) >= 2:
                raise ValueError("revoked")
            await reads.verify(handoff)

    loop.goal_access = Revoked()
    result = await loop.run(model)
    assert result.stop_reason == "WORK_CONTEXT_CHANGED"
    assert not result.evidence and len(model.step_requests) == 2
    assert [x.tool_id for x in reads.requests] == ["work.read_project_tasks"]


@pytest.mark.asyncio
async def test_goal_reads_source_repair_shares_batch_repair_budget() -> None:
    loop, reads = checkout(resource="agent.v1_7.yaml")
    loop.max_calls = 2
    tasks, edges, blockers = (
        "work__read_project_tasks",
        "work__read_project_dependencies",
        "work__read_project_blockers",
    )
    project = {"project_id": str(reads.records.project.resource_id)}
    model = gateway(
        {"tool_call": goal_call(tasks, "a", project, None, "START")},
        {
            "tool_calls": [
                goal_call(edges, "b", project, "R1.1"),
                goal_call(blockers, "c", project, "R1.1"),
            ]
        },
        {"tool_call": goal_call(edges, "d", project, "R1.2")},
        {"tool_call": goal_call(edges, "e", project, "R1.1")},
    )
    result = await loop.run(model)
    assert result.stop_reason == "WORK_SOURCE_INVALID" and not result.evidence
    assert len(model.step_requests) == 3 and "TOOL_BATCH" in str(model.step_requests[2].items)
    assert len(reads.requests) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario", ["repair", "repeat", "risk_over_budget", "invalid_source"])
async def test_goal_reads_response_call_limit_before_risk_reservations(scenario: str) -> None:
    loop, reads = checkout(resource="agent.v1_7.yaml")
    # The first read uses one slot. Four risk reads need eight further slots.
    loop.max_calls = 8 if scenario == "risk_over_budget" else 9
    tasks = "work__read_project_tasks"
    risk = "risk__read"
    project = {"project_id": str(reads.records.project.resource_id)}

    def group(prefix: str, count: int, source: str = "R1.1") -> dict[str, object]:
        return {
            "tool_calls": [
                goal_call(
                    risk,
                    f"{prefix}-{i}",
                    {"task_reference": str(reads.records.tasks[i].resource_id)},
                    source,
                )
                for i in range(count)
            ]
        }

    model = gateway(
        {"tool_call": goal_call(tasks, "tasks", project, None, "START")},
        group("oversized", 5),
        group(
            "retry",
            5 if scenario == "repeat" else 4,
            "R1.2" if scenario == "invalid_source" else "R1.1",
        ),
        final(tasks, risk),
    )
    result = await loop.run(model)
    repair = model.step_requests[2]
    assert "oversized-" not in str(repair.items)
    assert "Allowed source_ref values: R1.1." in str(repair.items)
    assert "Select at most 4" in str(repair.items)
    assert any(
        isinstance(item.content, str)
        and '"dispatched": 0' in item.content
        and '"proposed_calls": 5' in item.content
        for item in repair.items
    )
    assert loop.input_used == 3900 * len(model.step_requests)
    assert loop.output_used == 4900 * len(model.step_requests)
    if scenario == "repair":
        assert result.status == AgentRunStatus.COMPLETED, result.stop_reason
        assert result.tool_calls_used == len(reads.requests) == 9
        assert len(model.step_requests) == 4
        assert "TOOL_BATCH_LIMIT" not in str(model.step_requests[-1].items)
        assert loop.latest_sources == {f"R2.{i + 1}": f"retry-{i}" for i in range(4)}
    elif scenario == "risk_over_budget":
        assert result.stop_reason == "WORK_VERIFIED_EVIDENCE_ONLY"
        assert result.verifier_results[0].safe_codes == ("TOOL_BATCH",)
        assert len(model.step_requests) == 3
        assert [r.tool_id for r in reads.requests] == ["work.read_project_tasks"]
        output = WorkIntelligenceOutput.model_validate(result.typed_output)
        assert output.limitations and not output.claims
        assert not any(row.resource_type == "RISK_CONTEXT" for row in output.evidence)
    else:
        assert result.status == AgentRunStatus.FAILED and not result.evidence
        assert len(model.step_requests) == 3
        assert [r.tool_id for r in reads.requests] == ["work.read_project_tasks"]
        assert (
            result.stop_reason
            == {
                "repeat": "TOOL_BATCH_LIMIT",
                "invalid_source": "WORK_SOURCE_INVALID",
            }[scenario]
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("revoked", [False, True])
async def test_goal_reads_finish_from_reserved_risk_checks_after_batch_stop(revoked: bool) -> None:
    """Replay effe5b68: 4 project reads, 7 risks and 7 checks leave 4 of 22."""
    from uuid import UUID

    from work_management_ai.runtime.contracts import ActorReference, ToolExecutorPort

    loop, reads = checkout(resource="agent.v1_7.yaml")
    loop.max_calls = 22
    project = str(reads.records.project.resource_id)
    ids = [task.resource_id for task in reads.records.tasks[:10]]
    checked: list[UUID] = []

    async def check(actor: ActorReference, pins: dict[UUID, tuple[int, str]]) -> ToolExecutorPort:
        assert actor == reads.actor
        checked.extend(pins)
        if revoked:
            raise ValueError("revoked")
        return reads

    loop.risk_checks = check
    first = [
        goal_call(name, name, {"project_id": project}, None, "START")
        for name in (
            "work__read_project_tasks",
            "work__read_project_dependencies",
            "work__read_project_blockers",
        )
    ]
    first.append(
        goal_call(
            "work__read_resource",
            "project",
            {"resource_type": "PROJECT", "reference": project},
            None,
            "START",
        )
    )

    def risk_batch(prefix: str, indices: range, source: str) -> dict[str, object]:
        return {
            "tool_calls": [
                goal_call("risk__read", f"{prefix}-{i}", {"task_reference": str(ids[i])}, source)
                for i in indices
            ]
        }

    model = gateway(
        {"tool_calls": first},
        risk_batch("oversized", range(5), "R1.1"),
        risk_batch("a", range(4), "R1.1"),
        risk_batch("b", range(4, 7), "R2.1"),
        risk_batch("rejected", range(7, 10), "R3.1"),
    )
    result = await loop.run(model)
    assert len(model.step_requests) == 5
    prompt = str(model.step_requests[-1].items)
    assert "available slots: 4" in prompt
    assert "reserved for Risk verification: 7" in prompt
    assert "At most 2 new Risk reads" in prompt
    assert set(checked) == set(ids[:7]) and len(checked) == 7
    assert result.tool_calls_used == 18
    if revoked:
        assert result.stop_reason == "WORK_CONTEXT_CHANGED" and not result.evidence
        assert result.status == AgentRunStatus.FAILED
        return
    assert len(reads.requests) == 18
    assert result.stop_reason == "WORK_VERIFIED_EVIDENCE_ONLY"
    assert result.verifier_results[0].safe_codes == ("TOOL_BATCH",)
    output = WorkIntelligenceOutput.model_validate(result.typed_output)
    assert not output.claims and output.read_coverage
    risks = [row for row in output.evidence if row.resource_type == "RISK_CONTEXT"]
    assert {row.resource_id for row in risks} == set(ids[:7])
    assert all("limitations" in row.fields for row in risks)
    view = cast(
        dict[str, Any],
        WorkEvidenceProjection()("partial", result.model_dump(mode="json"), result.evidence),
    )
    assert "7 bản ghi Risk" in str(view["typed_output"]["limitations"])
    visible_tasks = {
        row["resource_id"]: row["risk_context_in_call"]
        for row in view["typed_output"]["evidence"]
        if row["resource_type"] == "TASK"
    }
    assert visible_tasks == {str(task): i < 7 for i, task in enumerate(ids)}
    assert "rejected-" not in str(view)


@pytest.mark.asyncio
async def test_goal_reads_exhausted_first_batch_has_no_partial_answer() -> None:
    loop, reads = checkout(resource="agent.v1_7.yaml")
    loop.max_calls = 1
    project = {"project_id": str(reads.records.project.resource_id)}

    def batch(prefix: str) -> dict[str, object]:
        return {
            "tool_calls": [
                goal_call(name, prefix + name, project, None, "START")
                for name in ("work__read_project_tasks", "work__read_project_dependencies")
            ]
        }

    result = await loop.run(gateway(batch("first"), batch("retry")))
    assert result.status == AgentRunStatus.FAILED and not result.evidence
    assert result.stop_reason == "BUDGET_EXHAUSTED"
    assert result.budget_stop and result.budget_stop.code == "TOOL_BATCH"
    assert not reads.requests


@pytest.mark.asyncio
@pytest.mark.parametrize("overflow", ["bytes", "rows", "no_fit"])
async def test_goal_reads_compact_final_evidence_once(overflow: str) -> None:
    from work_management_ai.agents.work_intelligence.contracts import EvidenceItem
    from work_management_ai.runtime.contracts import ContextReference
    from work_management_ai.runtime.delegation import work_records_fit

    loop, reads = checkout(resource="agent.v1_7.yaml")
    tasks, risk = "work__read_project_tasks", "risk__read"
    project = {"project_id": str(reads.records.project.resource_id)}
    task = {"task_reference": str(reads.records.tasks[0].resource_id)}
    model = gateway(
        {"tool_calls": [goal_call(tasks, tasks, project, None, "START")]},
        {"tool_calls": [goal_call(risk, "r", task, "R1.1")]},
        final(tasks, risk),
    )
    observe = loop.observe

    def large(item: EvidenceItem, reference: ContextReference) -> None:
        if item.resource_type == "RISK_CONTEXT":
            fields = {**item.fields, "facts": ["x" * 33000], "limitations": ["stale"]}
            item = item.model_copy(update={"fields": fields})
        observe(item, reference)

    with (
        patch.object(loop, "observe", side_effect=large),
        patch(
            "work_management_ai.agents.work_intelligence.tool_loop.WORK_EVIDENCE_LIMIT",
            2 if overflow == "rows" else 64,
        ),
        patch(
            "work_management_ai.runtime.delegation.work_records_fit",
            side_effect=None if overflow == "no_fit" else work_records_fit,
            return_value=False,
        ),
    ):
        result = await loop.run(model)
    assert len(reads.requests) == 3
    if overflow == "no_fit":
        assert result.status == AgentRunStatus.FAILED and not result.evidence
        assert result.stop_reason == "TOOL_OUTPUT_LIMIT"
        return
    assert result.stop_reason == "WORK_VERIFIED_EVIDENCE_ONLY"
    assert result.verifier_results[0].safe_codes == ("TOOL_OUTPUT_LIMIT",)
    assert work_records_fit(loop.run_id, result)
    output = WorkIntelligenceOutput.model_validate(result.typed_output)
    assert not output.claims and output.read_coverage
    assert len(result.evidence) == len(output.evidence)
    if overflow == "rows":
        assert len(output.evidence) == 2
        assert any(page.omitted for page in output.read_coverage)
    (row,) = (r for r in output.evidence if r.resource_type == "RISK_CONTEXT")
    assert row.fields == {
        "score": None,
        "state": "UNAVAILABLE",
        "scope": "MANAGER",
        "limitations": ["stale"],
        "no_stored_assessment": True,
    }
    assert "facts" in loop.evidence[row.evidence_id].fields


@pytest.mark.asyncio
async def test_work_set_prompt_uses_target_ids_without_private_bindings() -> None:
    loop, reads = checkout(resource="agent.v1_7.yaml")
    handle = uuid4()
    loop.handoff = loop.handoff.model_copy(update={"evidence_set_ref": handle})
    tasks = "work__read_project_tasks"
    project = {"project_id": str(reads.records.project.resource_id)}
    model = gateway({"tool_calls": [goal_call(tasks, tasks, project, None, "START")]}, final(tasks))
    await loop.run(model)
    target = reads.project_ref
    content = json.loads(str(loop.prompt[1].content))
    assert content["evidence_set_ref"] == str(handle)
    assert content["context_references"] == [
        {
            "resource_type": target.resource_type,
            "resource_id": str(target.resource_id),
            "version": target.version,
        }
    ]
    assert str(target.reference_id) not in str(model.step_requests[0].items)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "scenario", ["graph", "blockers", "unknown", "wrong_kind", "ambiguous", "legacy", "stale"]
)
async def test_work_set_task_id_repair(scenario: str, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("INFO", logger="work_management_ai.agents.work_intelligence.tool_loop")
    first, reads = checkout(resource="agent.v1_7.yaml")
    project = {"project_id": str(reads.project_ref.resource_id)}
    tools = ("work__read_project_tasks", "work__read_project_blockers")
    calls = [goal_call(t, t, project, None, "START") for t in tools]
    prior = await first.run(gateway({"tool_calls": calls}, final(*tools)))
    assert prior.status == AgentRunStatus.COMPLETED
    reads.requests.clear()
    refs = prior.evidence
    task = next(ref for ref in refs if ref.resource_type == "TASK")
    blocker = next(ref for ref in refs if ref.resource_type == "BLOCKER")
    if scenario == "ambiguous":
        refs = (*refs, task)
    if scenario == "stale":
        refs = (task.model_copy(update={"version": 99}), blocker)
    handoff = first.handoff.model_copy(
        update={
            "context_references": refs,
            "evidence_set_ref": None if scenario == "legacy" else uuid4(),
        }
    )
    loop = WorkInvestigation(handoff, first.manifest, reads, first.actor_resolver, reads)
    proposed = {"unknown": uuid4(), "wrong_kind": blocker.reference_id}.get(
        scenario, task.reference_id
    )
    graph = scenario != "blockers"
    tool = "work__read_dependency_graph" if graph else "work__read_blockers"

    def request(identifier: str, target: str) -> dict[str, object]:
        args = {"task_id": target}
        if graph:
            args["direction"] = "UPSTREAM"
        return {"tool_call": goal_call(tool, identifier, args, None, "START")}

    retry = scenario in {"graph", "blockers"}
    steps = [request("bad", str(proposed))]
    if retry:
        steps.append(request("corrected", str(task.resource_id)))
    model = gateway(*steps, final(tool))
    result = await loop.run(model)
    if scenario == "stale":
        assert result.stop_reason == "WORK_CONTEXT_CHANGED" and not reads.requests
        return
    events = [m for m in caplog.messages if m.startswith(f"Work read run={loop.run_id} ")]
    assert len(events) == (2 if retry else 1)
    for identifier in (proposed, task.resource_id, task.reference_id, handoff.evidence_set_ref):
        assert str(identifier) not in str(events)
    assert "expected_gain" not in str(events)
    if retry:
        assert "code=WORK_TASK_ID_REQUIRED reference_matches=1 resource_matches=0" in events[0]
        assert "code=SUCCEEDED reference_matches=0 resource_matches=1" in events[1]
        assert any("proposed=1 new=1 charged=0" in m for m in caplog.messages)
    else:
        assert "code=WORK_CONTEXT_CHANGED" in events[0]
    items = model.step_requests[1].items
    feedback = next(i.content for i in items if i.kind == "tool_result" and i.call_id == "bad")
    assert all(not i.call.arguments for i in items if i.call)
    if not retry:
        assert feedback == {"status": "REJECTED", "safe_code": "WORK_CONTEXT_CHANGED"}
        assert not reads.requests
        return
    assert feedback == {
        "status": "REJECTED",
        "safe_code": "WORK_TASK_ID_REQUIRED",
        "task_id": str(task.resource_id),
    }
    assert str(task.reference_id) not in str(items)
    assert len(reads.requests) == result.tool_calls_used == 1
    assert reads.requests[0].typed_input["task_id"] == str(task.resource_id)
    assert result.status == AgentRunStatus.COMPLETED


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "scenario", ["complete", "no_gain", "missing_page", "filtered", "revoked", "no_fit"]
)
async def test_work_set_after_project_investigation_stalls(
    scenario: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO", logger="work_management_ai.agents.work_intelligence.tool_loop")
    loop, reads = checkout(resource="agent.v1_7.yaml")
    project = {"project_id": str(reads.project_ref.resource_id)}
    tasks = "work__read_project_tasks"
    edges = "work__read_project_dependencies"
    blockers = "work__read_project_blockers"
    calls = [goal_call(t, t, project, None, "START") for t in (tasks, edges, blockers)]
    if scenario == "missing_page":
        cast(dict[str, object], calls[0]["arguments"])["limit"] = 5
    if scenario == "filtered":
        cast(dict[str, object], calls[2]["arguments"])["status"] = "OPEN"
    if scenario == "no_gain":
        followups = [
            goal_call(
                "work__read_resource",
                "project",
                {"resource_type": "PROJECT", "reference": project["project_id"]},
                None,
                "NO_GAIN",
            ),
            goal_call(blockers, "next", {**project, "status": "OPEN"}, None, "NO_GAIN"),
        ]
    else:
        followups = [{**calls[0], "call_id": name} for name in ("repeat1", "repeat2")]
    steps: list[dict[str, object]] = [{"tool_call": call} for call in followups]
    model = gateway({"tool_calls": calls}, *steps)
    verify = reads.verify

    async def check_access(handoff: Any) -> None:
        if scenario == "revoked" and loop.stalled_batches == 2:
            raise ValueError("WORK_CONTEXT_CHANGED")
        await verify(handoff)

    from work_management_ai.runtime.delegation import work_records_fit

    with (
        patch.object(reads, "verify", side_effect=check_access),
        patch(
            "work_management_ai.runtime.delegation.work_records_fit",
            side_effect=None if scenario == "no_fit" else work_records_fit,
            return_value=False,
        ),
    ):
        result = await loop.run(model)
    if scenario == "no_gain":
        assert "code=NO_PROGRESS proposed=1 dispatched=0" in caplog.text
    expected_calls = 4 if scenario == "no_gain" else 3
    assert result.tool_calls_used == len(reads.requests) == expected_calls
    assert result.model_attempts_used == len(model.step_requests) == 3
    if scenario not in {"complete", "no_gain"}:
        assert result.status == AgentRunStatus.FAILED and not result.evidence
        assert result.stop_reason == {
            "revoked": "WORK_CONTEXT_CHANGED",
            "no_fit": "TOOL_OUTPUT_LIMIT",
        }.get(scenario, "NO_PROGRESS")
        return
    assert result.stop_reason == "WORK_VERIFIED_EVIDENCE_ONLY"
    assert result.status == AgentRunStatus.COMPLETED
    assert result.verifier_results[0].passed
    assert result.verifier_results[0].safe_codes == ("NO_PROGRESS",)
    output = WorkIntelligenceOutput.model_validate(result.typed_output)
    assert not output.claims and output.limitations
    assert len(output.read_coverage) == 3
    assert all(page.covered(output.read_coverage) for page in output.read_coverage)
    assert {row.evidence_id for row in output.evidence} == set(reads.delivered)
    assert len(output.evidence) == (24 if scenario == "no_gain" else 23)
    assert result.evidence == tuple(context_reference(row, reads.actor) for row in output.evidence)


@pytest.mark.asyncio
@pytest.mark.parametrize("denied", [False, True])
async def test_goal_reads_switch_to_risk_uses_current_batch_sources(denied: bool) -> None:
    """Replay the invalid START on transition to Risk in live run 48441fdb."""
    loop, reads = checkout(resource="agent.v1_7.yaml")
    project = {"project_id": str(reads.project_ref.resource_id)}
    tasks, blockers, risk = "work__read_project_tasks", "work__read_project_blockers", "risk__read"
    first = [goal_call(t, t, project, None, "START") for t in (tasks, blockers)]
    target = {"task_reference": str(reads.records.tasks[0].resource_id)}
    steps: list[dict[str, object]] = [{"tool_calls": first}]
    if denied:
        # Project ALL already covers this narrower query. No new source is created.
        steps.append(
            {"tool_call": goal_call(blockers, "covered", {**project, "status": "OPEN"}, "R1.2")}
        )
    steps.extend(
        [
            {"tool_call": goal_call(risk, "bad", target, None, "START")},
            {
                "tool_call": goal_call(
                    risk,
                    "retry",
                    target,
                    None if denied else "R1.1",
                    "NO_GAIN" if denied else "ADVANCED",
                )
            },
            final(tasks, blockers, risk),
        ]
    )
    model = gateway(*steps)
    result = await loop.run(model)
    assert result.status == AgentRunStatus.COMPLETED, result.stop_reason
    assert len(reads.requests) == result.tool_calls_used == 4
    assert reads.requests[2].call_id == str(uuid5(loop.run_id, "retry"))
    assert all("investigation" not in req.typed_input for req in reads.requests)
    assert "WORK_SOURCE_INVALID" in str(model.step_requests[-2].items)
    output = WorkIntelligenceOutput.model_validate(result.typed_output)
    assert [row.resource_id for row in output.evidence if row.resource_type == "RISK_CONTEXT"] == [
        reads.records.tasks[0].resource_id
    ]

    def options(step: int) -> dict[str, object]:
        schema = next(t for t in model.step_requests[step].tools if t.wire_name == risk)
        params = cast(dict[str, Any], schema.parameters)
        update = params["properties"]["investigation"]
        pairs: dict[str, object] = {}
        for branch in update.get("anyOf", [update]):
            fields = branch["properties"]
            (assessment,) = fields["assessment"]["enum"]
            pairs[assessment] = fields["source_call_id"]
        return pairs

    null = {"type": "null"}
    assert options(0) == {"START": null}
    after_read = {"ADVANCED": {"type": "string", "enum": ["R1.1", "R1.2"]}, "NO_GAIN": null}
    assert options(1) == after_read
    assert options(-3) == options(-2) == ({"NO_GAIN": null} if denied else after_read)
    assert options(-1) == {
        "ADVANCED": {"type": "string", "enum": ["R3.1" if denied else "R2.1"]},
        "NO_GAIN": null,
    }


@pytest.mark.asyncio
async def test_set_summary_distinguishes_full_project_from_two_unread_graph_pages() -> None:
    from work_management_ai.runtime.evidence_sets import EvidenceSummary

    loop, reads = checkout(resource="agent.v1_7.yaml")
    tasks = "work__read_project_tasks"
    edges = "work__read_project_dependencies"
    graph = "work__read_dependency_graph"
    project = {"project_id": str(reads.project_ref.resource_id)}
    first = [goal_call(tool, tool, project, None, "START") for tool in (tasks, edges)]
    targets = sorted(reads.records.tasks, key=lambda row: str(row.fields["due_date"]))[-2:]
    upstream = [
        goal_call(
            graph,
            f"upstream-{i}",
            {"task_id": str(task.resource_id), "direction": "UPSTREAM"},
            "R1.1",
        )
        for i, task in enumerate(targets)
    ]
    result = await loop.run(
        gateway({"tool_calls": first}, {"tool_calls": upstream}, final(tasks, edges))
    )
    assert result.status == AgentRunStatus.COMPLETED
    output = WorkIntelligenceOutput.model_validate(result.typed_output)
    summary = EvidenceSummary.from_work(output)
    assert summary.published_by_type == {"TASK": 10, "DEPENDENCY": 11}
    complete = [output.read_coverage[i - 1].tool for i in summary.complete_scope_reads]
    assert sorted(complete) == ["work.read_project_dependencies", "work.read_project_tasks"]
    assert [
        p.next_page for p in output.read_coverage if p.tool == "work.read_dependency_graph"
    ] == [2, 2]
    view = cast(
        dict[str, Any],
        WorkEvidenceProjection()("project", result.model_dump(mode="json"), result.evidence),
    )
    assert len(view["work_coverage"]["graph_continuations"]) == 2
    assert "visible_project_paths" in view["work_coverage"]


@pytest.mark.parametrize("count", [10, 24])
def test_goal_work_coverage_round_trips_every_read(count: int) -> None:
    loop, reads = checkout(resource="agent.v1_7.yaml")
    assert loop.manifest.runtime.max_tool_calls == 24
    task = reads.records.tasks[0]
    loop.references[task.evidence_id] = context_reference(task, loop.handoff.actor)
    for number in range(1, count + 1):
        page = WorkReadCoverage(
            tool="work.read_project_tasks",
            filters={"project_id": str(reads.project_ref.resource_id), "page": number},
            read=1,
            shown=1,
            omitted=0,
            resolution="UNIQUE",
            next_page=number + 1 if number < count else None,
        )
        loop.pages.append((page, (task.evidence_id,) if number == 1 else (f"hidden-{number}",)))
    output = WorkIntelligenceOutput.model_validate(
        {
            "question_kind": "EVIDENCE",
            "claims": [],
            "evidence": [task],
            "needs_clarification": False,
        }
    )
    result = loop.result(output, AgentRunStatus.COMPLETED, "WORK_INVESTIGATION_VERIFIED")
    published = WorkIntelligenceOutput.model_validate(result.typed_output)
    assert len(published.read_coverage) == count
    assert published.read_coverage[0].scope_covered(published.read_coverage)
    assert sum(p.omitted for p in published.read_coverage) == count - 1
    if count == 24:
        loop.pages.append(loop.pages[-1])
        with pytest.raises(SpecialistLoopStop) as error:
            loop.result(output, AgentRunStatus.COMPLETED, "WORK_INVESTIGATION_VERIFIED")
        assert error.value.safe_code == "TOOL_OUTPUT_INVALID"


@pytest.mark.asyncio
@pytest.mark.parametrize("search", [True, False], ids=["search_tasks", "read_resource"])
async def test_direct_work_project_exposes_resource_only_and_rechecks_retry(
    search: bool, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO", logger="work_management_ai.agents.work_intelligence.tool_loop")
    loop, reads = checkout(resource="agent.v1_7.yaml")
    ref = reads.project_ref
    assert ref.reference_id != ref.resource_id
    other = uuid4()
    brief = loop.handoff.brief.model_copy(
        update={
            "objective": f"Inspect project {ref.reference_id} for task {other}",
            "constraints": (f"Only {str(ref.reference_id).upper()}",),
            "expected_result": f"Status ({ref.reference_id}) for {ref.resource_id}",
        }
    )
    loop.handoff = loop.handoff.model_copy(update={"brief": brief})
    tool = "work__search_tasks" if search else "work__read_resource"
    field = "project_id" if search else "reference"

    def request(call_id: str, identifier: str) -> dict[str, object]:
        args = {"title": "sandbox"} if search else {"resource_type": "PROJECT"}
        args[field] = identifier
        return {"tool_call": goal_call(tool, call_id, args, None, "START")}

    model = gateway(
        request("binding", str(ref.reference_id)),
        request("corrected", str(ref.resource_id)),
        final(tool),
    )
    result = await loop.run(model)
    assert result.status == AgentRunStatus.COMPLETED
    context = json.loads(str(loop.prompt[1].content))
    assert "evidence_set_ref" not in context
    assert context["brief"] == {
        "objective": f"Inspect project context_references[0].resource_id for task {other}",
        "constraints": ["Only context_references[0].resource_id"],
        "expected_result": f"Status (context_references[0].resource_id) for {ref.resource_id}",
    }
    assert str(ref.reference_id) in loop.handoff.brief.objective
    assert context["context_references"] == [
        {
            "resource_type": ref.resource_type,
            "resource_id": str(ref.resource_id),
            "version": ref.version,
        }
    ]
    assert loop.handoff.context_references == (ref,)
    assert all(str(ref.reference_id) not in str(step.items) for step in model.step_requests)
    feedback = next(i.content for i in model.step_requests[1].items if i.call_id == "binding")
    assert feedback == {"status": "REJECTED", "safe_code": "WORK_CONTEXT_CHANGED"}
    assert [r.typed_input[field] for r in reads.requests] == [str(ref.resource_id)]
    events = [m for m in caplog.messages if m.startswith(f"Work read run={loop.run_id} ")]
    assert len(events) == 1
    assert "code=WORK_CONTEXT_CHANGED reference_matches=1 resource_matches=0" in events[0]
    assert str(ref.resource_id) not in events[0] and str(ref.reference_id) not in events[0]


def test_work_brief_projection_never_resolves_ambiguous_or_unrelated_ids() -> None:
    from work_management_ai.agents.work_intelligence.tool_loop import (
        _work_brief_view,  # pyright: ignore[reportPrivateUsage]
    )

    loop, reads = checkout(resource="agent.v1_7.yaml")
    ref = reads.project_ref
    second = ref.model_copy(update={"reference_id": uuid4(), "resource_id": uuid4()})
    duplicate = ref.model_copy(update={"resource_id": uuid4()})
    collision = ref.model_copy(update={"reference_id": ref.resource_id})
    brief = loop.handoff.brief.model_copy(
        update={
            "objective": f"{ref.reference_id} / {second.reference_id} / {ref.resource_id}",
            "constraints": (f"prefix{second.reference_id}suffix",),
        }
    )
    handoff = loop.handoff.model_copy(
        update={"brief": brief, "context_references": (ref, second, duplicate, collision)}
    )
    view = _work_brief_view(handoff)
    assert view["objective"] == (
        f"[ambiguous reference] / context_references[1].resource_id / {ref.resource_id}"
    )
    assert view["constraints"] == list(brief.constraints)
    legacy = handoff.model_copy(update={"target_agent_version": "1.6.0"})
    assert _work_brief_view(legacy) == brief.model_dump(mode="json")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("failed_read", "complete"), [(False, False), (True, False), (False, True)]
)
async def test_visible_task_risk_coverage_under_live_budget(
    failed_read: bool, complete: bool
) -> None:
    from work_management_ai.agents.orchestrator.work_scores import score_table
    from work_management_ai.runtime.contracts import ToolExecutionRequest, ToolExecutionResult

    loop, reads = checkout(resource="agent.v1_7.yaml")
    loop.max_calls = 22
    tasks, risk = "work__read_project_tasks", "risk__read"
    ids = [str(row.resource_id) for row in reads.records.tasks]
    project = {"project_id": str(reads.project_ref.resource_id)}
    execute = reads.execute

    async def mixed(request: ToolExecutionRequest) -> ToolExecutionResult:
        if request.tool_id != "risk.read":
            return await execute(request)
        if "task_ids" in request.typed_input:
            response = await execute(request)
            for row in cast(list[dict[str, Any]], response.typed_output["scores"]):
                apply_state(ids.index(row["task_id"]), row)
            return response
        index = ids.index(str(request.typed_input["task_reference"]))
        if failed_read and index == 7:
            return ToolExecutionResult(status="REJECTED", typed_output={}, safe_error_code="DENIED")
        response = await execute(request)
        apply_state(index, response.typed_output)
        return response

    def apply_state(index: int, row: dict[str, Any]) -> None:
        state = ("READY", "STALE", "PENDING", "UNAVAILABLE", "READY")[index % 5]
        if index == 8 and "risk_assessment_id" in row:
            row["risk_assessment_id"] = str(uuid4())
        # Stale and unauthorized scores must not cross the Work boundary.
        row.update(
            state=state,
            score="0" if index % 5 == 0 else None if index % 5 == 4 else "71",
            scope="OWN_WORK" if index == 5 else "MANAGER",
        )

    steps: list[dict[str, object]] = [
        {"tool_call": goal_call(tasks, "tasks", project, None, "START")}
    ]
    for step, indices in enumerate((range(4), range(4, 8), range(8, 9 if failed_read else 10)), 1):
        steps.append(
            {
                "tool_calls": [
                    goal_call(risk, f"r{i}", {"task_reference": ids[i]}, f"R{step}.1")
                    for i in indices
                ]
            }
        )
    report = all_task_risks() if complete else final(tasks, risk)
    candidate = report["final"]
    assert isinstance(candidate, dict)
    candidate["limitations"] = ["x" * 601]
    model = gateway(*(steps[:2] if complete else steps), report)
    with patch.object(reads, "execute", side_effect=mixed):
        result = await loop.run(model)
    assert result.status == AgentRunStatus.COMPLETED, result.stop_reason
    assert "x" * 601 not in str(result.typed_output)
    assert result.tool_calls_used == (16 if complete else 18 if failed_read else 21)
    guidance = str(model.step_requests[2].items[-1].content)
    assert "Unread assessments: 6" in guidance
    assert "A single group can cover 6" in guidance
    assert "Next eligible task_reference" not in guidance
    view = cast(
        dict[str, Any],
        WorkEvidenceProjection()("work", result.model_dump(mode="json"), result.evidence),
    )
    assert view["work_coverage"]["visible_task_risk"] == {
        "tasks": 10,
        "ready_with_score": 1,
        "checked_without_score": 7 if failed_read else 9,
        "unchecked": 2 if failed_read else 0,
    }
    rows = view["typed_output"]["evidence"]
    assert {
        r["resource_id"]
        for r in rows
        if r["resource_type"] == "TASK" and not r["risk_context_in_call"]
    } == ({ids[7], ids[9]} if failed_read else set())
    assert {
        r["resource_id"]: r["fields"]["score"]
        for r in rows
        if r["resource_type"] == "RISK_CONTEXT" and r["fields"]["score"] is not None
    } == {ids[0]: "0"}
    assert {r["resource_id"] for r in rows if r["fields"].get("no_stored_assessment") is True} == {
        ids[3]
    }
    table = score_table({"work": view}, result.evidence, "en")
    assert table and table.count("No stored assessment") == 1
    assert table.count("Score restricted") == 1
    assert table.count("Not checked") == (2 if failed_read else 0)
    assert table.count("| 0 |") == 1


def all_task_risks() -> dict[str, object]:
    report = final("work__read_project_tasks", "risk__read")
    candidate = report["final"]
    assert isinstance(candidate, dict)
    candidate["check_all_task_risks"] = True
    return report


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario", ["partial", "revoked", "spare", "filtered"])
async def test_verify_partial_project_before_final_only_step(scenario: str) -> None:
    from work_management_ai.runtime.contracts import ToolExecutionRequest, ToolExecutionResult

    loop, reads = checkout(resource="agent.v1_7.yaml")
    # Three project reads plus nine individual assessments and their checks.
    loop.max_calls = 22 if scenario == "spare" else 21
    project = {"project_id": str(reads.project_ref.resource_id)}
    tasks, edges, blockers = (
        "work__read_project_tasks",
        "work__read_project_dependencies",
        "work__read_project_blockers",
    )
    calls = [goal_call(t, t, project, None, "START") for t in (tasks, edges, blockers)]
    if scenario == "filtered":
        cast(dict[str, object], calls[2]["arguments"])["status"] = "OPEN"
    steps: list[dict[str, object]] = [{"tool_calls": calls}]
    ids = [str(row.resource_id) for row in reads.records.tasks]
    for start in range(0, 9, 4):
        steps.append(
            {
                "tool_calls": [
                    goal_call("risk__read", f"r{i}", {"task_reference": ids[i]}, f"R{len(steps)}.1")
                    for i in range(start, min(start + 4, 9))
                ]
            }
        )
    model = gateway(*steps, final(tasks, edges, blockers, "risk__read"))
    execute = reads.execute

    async def controlled(request: ToolExecutionRequest) -> ToolExecutionResult:
        if scenario == "revoked" and request.typed_input.get("expected_fingerprint"):
            return ToolExecutionResult(status="REJECTED", typed_output={}, safe_error_code="DENIED")
        return await execute(request)

    with patch.object(reads, "execute", side_effect=controlled):
        result = await loop.run(model)
    if scenario in ("spare", "filtered"):
        assert len(model.step_requests) == 5
        assert result.stop_reason == "WORK_INVESTIGATION_VERIFIED"
        return
    assert len(model.step_requests) == 4
    if scenario == "revoked":
        assert result.status == AgentRunStatus.FAILED and not result.evidence
        assert result.stop_reason == "WORK_CONTEXT_CHANGED"
        return
    assert result.stop_reason == "WORK_VERIFIED_EVIDENCE_ONLY"
    assert result.tool_calls_used == 21
    assert result.verifier_results[0].safe_codes == ("WORK_RISK_INCOMPLETE",)
    output = WorkIntelligenceOutput.model_validate(result.typed_output)
    assert output.limitations and not output.claims
    assert {
        str(r.resource_id) for r in output.evidence if r.resource_type == "RISK_CONTEXT"
    } == set(ids[:9])
    assert {str(r.resource_id) for r in output.evidence if r.resource_type == "TASK"} == set(ids)


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario", ["all", "pages", "short", "revoked", "disabled"])
async def test_project_score_scope_declared_on_task_list(scenario: str) -> None:
    from work_management_ai.runtime.contracts import ToolExecutionRequest, ToolExecutionResult

    loop, reads = checkout(resource="agent.v1_7.yaml")
    loop.max_calls = 12 if scenario == "short" else 22
    project = {"project_id": str(reads.project_ref.resource_id)}
    tasks, edges = "work__read_project_tasks", "work__read_project_dependencies"
    first = goal_call(tasks, "first", project, None, "START")
    args = cast(dict[str, object], first["arguments"])
    args["check_all_task_risks"] = scenario != "disabled"
    steps: list[dict[str, object]] = [
        {"tool_calls": [first, goal_call(edges, "edges", project, None, "START")]}
    ]
    if scenario == "pages":
        args["limit"] = 5
        second = goal_call(tasks, "second", project, "R1.1")
        cast(dict[str, object], second["arguments"]).update(page=2, limit=5)
        steps.append({"tool_call": second})
    # The final decision need not restate the scope chosen on the first page.
    model = gateway(*steps, final(tasks, edges))
    execute = reads.execute

    async def controlled(request: ToolExecutionRequest) -> ToolExecutionResult:
        if scenario == "revoked" and request.typed_input.get("expected_fingerprint"):
            return ToolExecutionResult(status="REJECTED", typed_output={}, safe_error_code="DENIED")
        return await execute(request)

    with patch.object(reads, "execute", side_effect=controlled):
        result = await loop.run(model)
    assert len(model.step_requests) == len(steps) + 1
    assert all("check_all_task_risks" not in req.typed_input for req in reads.requests)
    risk = [req.typed_input for req in reads.requests if req.tool_id == "risk.read"]
    if scenario == "disabled":
        assert not risk and result.stop_reason == "WORK_INVESTIGATION_VERIFIED"
        return
    assert not any(
        t.reference == "risk.read@1" for req in model.step_requests[1:] for t in req.tools
    )
    expected = 9 if scenario == "short" else 10
    ids = [str(r.resource_id) for r in reads.records.tasks][:expected]
    assert risk[0] == {"task_ids": ids}
    assert result.tool_calls_used <= loop.max_calls
    if scenario == "revoked":
        assert result.stop_reason == "WORK_CONTEXT_CHANGED" and not result.evidence
        return
    assert sorted(
        str(r["task_reference"]) for r in risk[1:] if r.get("expected_fingerprint")
    ) == sorted(ids)
    assert len(risk) == 1 + expected
    if scenario == "short":
        assert "WORK_RISK_INCOMPLETE" in result.verifier_results[0].safe_codes
    else:
        assert result.stop_reason == "WORK_INVESTIGATION_VERIFIED"
    if scenario == "all":
        assert "available slots: 9" in str(model.step_requests[-1].items[-1].content)


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario", ["complete", "unavailable", "revoked", "expired", "batch"])
async def test_project_score_reservation_survives_unproductive_followups(scenario: str) -> None:
    """B STALE 3 stopped before the requested batch despite complete project pages."""
    from types import SimpleNamespace

    from work_management_ai.runtime.contracts import ToolExecutionRequest, ToolExecutionResult

    loop, reads = checkout(resource="agent.v1_7.yaml")
    loop.max_calls = 15 if scenario == "batch" else 22
    project = {"project_id": str(reads.project_ref.resource_id)}
    sources = (
        "work__read_project_tasks",
        "work__read_project_dependencies",
        "work__read_project_blockers",
    )
    calls = [goal_call(name, name, project, None, "START") for name in sources]
    cast(dict[str, object], calls[0]["arguments"])["check_all_task_risks"] = True
    ids = [str(row.resource_id) for row in reads.records.tasks]
    steps: list[dict[str, object]]
    if scenario == "batch":
        # Only one exploratory slot remains. Both proposals must be rejected.
        steps = [
            {
                "tool_calls": [
                    goal_call(
                        "work__read_resource",
                        f"task-{step}-{i}",
                        {"resource_type": "TASK", "reference": key},
                        "R1.1",
                    )
                    for i, key in enumerate(ids[:2])
                ]
            }
            for step in range(2)
        ]
    else:
        steps = [{"tool_call": {**calls[0], "call_id": f"repeat-{i}"}} for i in range(2)]
    model = gateway({"tool_calls": calls}, *steps)
    execute = reads.execute

    async def controlled(request: ToolExecutionRequest) -> ToolExecutionResult:
        if scenario == "unavailable" and "task_ids" in request.typed_input:
            return ToolExecutionResult(status="REJECTED", typed_output={}, safe_error_code="DENIED")
        if scenario == "revoked" and request.typed_input.get("expected_fingerprint"):
            return ToolExecutionResult(status="REJECTED", typed_output={}, safe_error_code="DENIED")
        return await execute(request)

    with (
        patch.object(reads, "execute", side_effect=controlled),
        patch(
            "work_management_ai.agents.work_intelligence.tool_loop.current_candidate_budget",
            side_effect=lambda: (
                SimpleNamespace(investigation_deadline=0)
                if scenario == "expired" and loop.stalled_batches == 2
                else None
            ),
        ),
    ):
        result = await loop.run(model)
    assert result.model_attempts_used == 3
    assert result.tool_calls_used <= loop.max_calls
    if scenario in ("revoked", "expired"):
        assert not result.evidence and result.status == AgentRunStatus.FAILED
        if scenario == "expired":
            assert result.stop_reason == "BUDGET_EXHAUSTED" and len(reads.requests) == 3
        else:
            assert result.stop_reason == "WORK_CONTEXT_CHANGED"
        return
    assert result.stop_reason == "WORK_VERIFIED_EVIDENCE_ONLY"
    codes = result.verifier_results[0].safe_codes
    assert codes[0] == ("TOOL_BATCH" if scenario == "batch" else "NO_PROGRESS")
    assert ("WORK_RISK_INCOMPLETE" in codes) == (scenario == "unavailable")
    if scenario == "unavailable":
        assert result.tool_calls_used == 4
        assert all(ref.resource_type != "RISK_CONTEXT" for ref in result.evidence)
        return
    assert result.tool_calls_used == len(reads.requests) == 4 + len(ids)
    assert reads.requests[3].typed_input == {"task_ids": ids}
    assert {
        str(req.typed_input["task_reference"])
        for req in reads.requests[4:]
        if req.typed_input.get("expected_fingerprint")
    } == set(ids)
    output = WorkIntelligenceOutput.model_validate(result.typed_output)
    assert output.limitations and not output.claims
    assert {
        str(row.resource_id) for row in output.evidence if row.resource_type == "RISK_CONTEXT"
    } == set(ids)


@pytest.mark.asyncio
@pytest.mark.parametrize("previous", [0, 6, 9])
async def test_complete_project_risks_within_existing_allowance(previous: int) -> None:
    from uuid import UUID

    from work_management_ai.runtime.contracts import ActorReference, ToolExecutorPort

    loop, reads = checkout(resource="agent.v1_7.yaml")
    verified: list[UUID] = []

    async def verify(actor: ActorReference, pins: dict[UUID, tuple[int, str]]) -> ToolExecutorPort:
        assert actor == reads.actor
        verified.extend(pins)
        return reads

    loop.risk_checks = verify
    loop.max_calls = 22
    project = {"project_id": str(reads.project_ref.resource_id)}
    steps: list[dict[str, object]] = [
        {
            "tool_calls": [
                goal_call("work__read_project_tasks", "tasks", project, None, "START"),
                goal_call("work__read_project_blockers", "blockers", project, None, "START"),
            ]
        }
    ]
    ids = [str(row.resource_id) for row in reads.records.tasks]
    for start in range(0, previous, 4):
        steps.append(
            {
                "tool_calls": [
                    goal_call(
                        "risk__read", f"risk{i}", {"task_reference": ids[i]}, f"R{len(steps)}.1"
                    )
                    for i in range(start, min(start + 4, previous))
                ]
            }
        )
    model = gateway(*steps, all_task_risks())
    result = await loop.run(model)
    assert result.stop_reason == "WORK_INVESTIGATION_VERIFIED"
    assert result.tool_calls_used == 2 + previous + 1 + 10
    assert sorted(map(str, verified)) == sorted(ids)
    assert len(model.step_requests) == len(steps) + 1
    risks = [r for r in reads.requests if r.tool_id == "risk.read"]
    initial = [r.typed_input for r in risks if not r.typed_input.get("expected_fingerprint")]
    assert [r["task_reference"] for r in initial[:previous]] == ids[:previous]
    if previous == 9:
        assert initial[-1] == {"task_reference": ids[-1]}
    else:
        assert initial[-1] == {"task_ids": ids[previous:]}
    assert sorted(
        str(r.typed_input["task_reference"])
        for r in risks
        if r.typed_input.get("expected_fingerprint")
    ) == sorted(ids)
    view = cast(
        dict[str, Any],
        WorkEvidenceProjection()("work", result.model_dump(mode="json"), result.evidence),
    )
    coverage = view["work_coverage"]["visible_task_risk"]
    assert coverage["tasks"] == 10 and coverage["unchecked"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario", ["short", "denied", "changed", "revoked"])
async def test_project_risk_completion_fails_closed_or_reports_partial(scenario: str) -> None:
    from work_management_ai.runtime.contracts import ToolExecutionRequest, ToolExecutionResult

    loop, reads = checkout(resource="agent.v1_7.yaml")
    loop.max_calls = 11 if scenario == "short" else 21
    project = {"project_id": str(reads.project_ref.resource_id)}
    task = str(reads.records.tasks[0].resource_id)
    first = goal_call("work__read_project_tasks", "tasks", project, None, "START")
    steps: list[dict[str, object]] = [{"tool_call": first}]
    if scenario == "denied":
        steps.append(
            {
                "tool_calls": [
                    goal_call("risk__read", "denied", {"task_reference": task}, "R1.1"),
                    goal_call(
                        "risk__read",
                        "allowed",
                        {"task_reference": str(reads.records.tasks[1].resource_id)},
                        "R1.1",
                    ),
                ]
            }
        )
    execute = reads.execute
    attempted: list[str] = []

    async def controlled(request: ToolExecutionRequest) -> ToolExecutionResult:
        if request.tool_id == "risk.read":
            if "task_ids" in request.typed_input:
                attempted.extend(cast(list[str], request.typed_input["task_ids"]))
                result = await execute(request)
                if scenario == "changed":
                    cast(list[dict[str, Any]], result.typed_output["scores"])[0]["task_id"] = str(
                        reads.records.tasks[1].resource_id
                    )
                return result
            target = str(request.typed_input["task_reference"])
            verifying = bool(request.typed_input.get("expected_fingerprint"))
            if not verifying:
                attempted.append(target)
            if (scenario == "denied" and target == task) or (scenario == "revoked" and verifying):
                return ToolExecutionResult(
                    status="REJECTED", typed_output={}, safe_error_code="DENIED"
                )
        return await execute(request)

    with patch.object(reads, "execute", side_effect=controlled):
        result = await loop.run(gateway(*steps, all_task_risks()))
    assert len(set(attempted)) == len(attempted)
    assert result.tool_calls_used <= loop.max_calls
    if scenario in ("changed", "revoked"):
        assert result.status == AgentRunStatus.FAILED
        assert result.stop_reason == "WORK_CONTEXT_CHANGED" and not result.evidence
        return
    assert result.stop_reason == "WORK_VERIFIED_EVIDENCE_ONLY"
    assert "WORK_RISK_INCOMPLETE" in result.verifier_results[0].safe_codes
    assert result.tool_calls_used == (11 if scenario == "short" else 13)
    view = cast(
        dict[str, Any],
        WorkEvidenceProjection()("work", result.model_dump(mode="json"), result.evidence),
    )
    assert view["work_coverage"]["visible_task_risk"] == {
        "tasks": 10,
        "ready_with_score": 0,
        "checked_without_score": 9,
        "unchecked": 1,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("complete", [True, False])
async def test_project_risks_require_complete_pages_and_explicit_request(complete: bool) -> None:
    loop, reads = checkout(resource="agent.v1_7.yaml")
    task_list = "work__read_project_tasks"
    project = {"project_id": str(reads.project_ref.resource_id)}
    page1 = goal_call(task_list, "page1", project, None, "START")
    page2 = goal_call(task_list, "page2", project, "R1.1")
    for index, call in enumerate((page1, page2), 1):
        args = cast(dict[str, object], call["arguments"])
        args.update(limit=5, page=index)
    model = gateway(
        {"tool_call": page1},
        {"tool_call": page2},
        all_task_risks() if complete else final(task_list),
    )
    result = await loop.run(model)
    assert result.stop_reason == "WORK_INVESTIGATION_VERIFIED"
    assert result.tool_calls_used == (13 if complete else 2)
    assert [
        "check_all_task_risks" in req.response_schema.model_fields for req in model.step_requests
    ] == [True, False, True]
    assert any(r.tool_id == "risk.read" for r in reads.requests) == complete


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "scenario", ["task_pin", "evidence_set", "filtered", "final_only", "legacy"]
)
async def test_no_project_wide_risk_request_outside_scope(scenario: str) -> None:
    loop, reads = checkout(
        resource="agent.v1_6.yaml" if scenario == "legacy" else "agent.v1_7.yaml"
    )
    if scenario == "task_pin":
        task = context_reference(reads.records.tasks[0], reads.actor)
        reads._observed[task.reference_id] = task  # pyright: ignore[reportPrivateUsage]
        loop.handoff = loop.handoff.model_copy(
            update={"context_references": (reads.project_ref, task)}
        )
    if scenario == "evidence_set":
        loop.handoff = loop.handoff.model_copy(update={"evidence_set_ref": uuid4()})
    if scenario == "final_only":
        loop.max_steps = 2
    tasks = "work__read_project_tasks"
    project = {"project_id": str(reads.project_ref.resource_id)}
    args: dict[str, object] = goal_call(tasks, "list", project, None, "START")
    if scenario == "filtered":
        cast(dict[str, object], args["arguments"])["assigned_to_me"] = True
    if scenario == "legacy":
        args["arguments"] = project
    model = gateway({"tool_call": args}, final(tasks))
    result = await loop.run(model)
    assert result.stop_reason == "WORK_INVESTIGATION_VERIFIED"
    assert len(model.step_requests) == 2
    assert "check_all_task_risks" not in model.step_requests[-1].response_schema.model_fields
    contract = next(
        t.input_contract
        for t in model.step_requests[0].tools
        if t.reference == "work.read_project_tasks@1"
    )
    assert contract is not None
    if scenario in ("task_pin", "legacy", "evidence_set"):
        assert "check_all_task_risks" not in model.step_requests[0].response_schema.model_fields
        assert "check_all_task_risks" not in contract.model_fields
    else:
        from pydantic import ValidationError

        assert "check_all_task_risks" in contract.model_fields
        query = cast(dict[str, object], args["arguments"])
        contract.model_validate(query)
        with pytest.raises(ValidationError):
            contract.model_validate(
                {**query, "check_all_task_risks": True if scenario == "filtered" else "true"}
            )
    assert [r.tool_id for r in reads.requests] == ["work.read_project_tasks"]


@pytest.mark.asyncio
async def test_requested_project_scores_require_every_page_even_if_final_omits_tasks() -> None:
    loop, reads = checkout(resource="agent.v1_7.yaml")
    project = {"project_id": str(reads.project_ref.resource_id)}
    first = goal_call("work__read_project_tasks", "first", project, None, "START")
    cast(dict[str, object], first["arguments"]).update(limit=5, check_all_task_risks=True)
    report = final()
    model = gateway({"tool_call": first}, report, report)
    result = await loop.run(model)
    assert result.stop_reason == "WORK_EVIDENCE_INCOMPLETE"
    assert "WORK_UNREAD_PAGE" in result.verifier_results[0].safe_codes
    assert [r.tool_id for r in reads.requests] == ["work.read_project_tasks"]


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["clarify", "MY_TASKS", "NEXT_TASK"])
async def test_pending_project_scores_need_a_compatible_final_outcome(outcome: str) -> None:
    loop, reads = checkout(resource="agent.v1_7.yaml")
    tasks = "work__read_project_tasks"
    first = goal_call(
        tasks, "first", {"project_id": str(reads.project_ref.resource_id)}, None, "START"
    )
    cast(dict[str, object], first["arguments"])["check_all_task_risks"] = True
    report = final(tasks)
    fields = cast(dict[str, object], report["final"])
    if outcome == "clarify":
        fields["clarification_question"] = "Which tasks?"
    else:
        fields["question_kind"] = outcome
    result = await loop.run(gateway({"tool_call": first}, report, report))
    assert [r.tool_id for r in reads.requests] == ["work.read_project_tasks"]
    if outcome == "clarify":
        assert result.status == AgentRunStatus.AWAITING_INPUT
    else:
        assert result.stop_reason == "WORK_FINAL_OUTCOME_INVALID"


@pytest.mark.asyncio
@pytest.mark.parametrize("extra_reads", [0, 3, 4])
async def test_project_score_decision_before_optional_reads(extra_reads: int) -> None:
    """Replay the live allowance with a direct decision or the existing late decision."""
    loop, reads = checkout(resource="agent.v1_7.yaml")
    loop.max_calls = 22
    project = str(reads.project_ref.resource_id)
    steps: list[dict[str, object]] = []
    if extra_reads:
        group = [
            goal_call(f"work__read_project_{name}", name, {"project_id": project}, None, "START")
            for name in ("tasks", "dependencies", "blockers")
        ]
        if extra_reads == 4:
            group.append(
                goal_call(
                    "work__read_resource",
                    "project",
                    {"resource_type": "PROJECT", "reference": project},
                    None,
                    "START",
                )
            )
        steps.append({"tool_calls": group})
    model = gateway(*steps, all_task_risks())
    result = await loop.run(model)
    expected = 10
    assert result.stop_reason == "WORK_INVESTIGATION_VERIFIED"
    assert result.status == AgentRunStatus.COMPLETED
    assert len(model.step_requests) == 1 + len(steps)
    assert result.tool_calls_used == (extra_reads or 1) + 1 + expected
    assert reads.scope_ok
    if not extra_reads:
        assert reads.requests[0].tool_id == "work.read_project_tasks"
        assert reads.requests[0].typed_input["project_id"] == project
    ids = [str(t.resource_id) for t in reads.records.tasks]
    risks = [r.typed_input for r in reads.requests if r.tool_id == "risk.read"]
    assert risks[0] == {"task_ids": ids}
    assert sorted(
        str(r["task_reference"]) for r in risks[1:] if r.get("expected_fingerprint")
    ) == sorted(ids)
    schema = next(t for t in model.step_requests[0].tools if t.wire_name == "risk__read")
    assert "task_reference" in str(schema.parameters) and "task_ids" not in str(schema.parameters)
    view = cast(
        dict[str, Any],
        WorkEvidenceProjection()("work", result.model_dump(mode="json"), result.evidence),
    )
    assert view["work_coverage"]["visible_task_risk"]["unchecked"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario", ["empty", "more", "foreign", "denied", "short"])
async def test_direct_scores_use_only_complete_authorized_task_pages(scenario: str) -> None:
    from work_management_ai.runtime.contracts import ToolExecutionRequest, ToolExecutionResult

    loop, reads = checkout(resource="agent.v1_7.yaml")
    loop.max_calls = 11 if scenario == "short" else 22
    execute = reads.execute

    async def page(request: ToolExecutionRequest) -> ToolExecutionResult:
        result = await execute(request)
        if request.tool_id == "work.read_project_tasks":
            if scenario == "denied":
                return ToolExecutionResult(
                    status="REJECTED", typed_output={}, safe_error_code="DENIED"
                )
            if scenario == "empty":
                result.typed_output["evidence"] = []
            if scenario == "more":
                result.typed_output["next_page"] = 2
            if scenario == "foreign":
                rows = cast(list[dict[str, Any]], result.typed_output["evidence"])
                rows[0]["fields"]["project_id"] = str(uuid4())
        return result

    with patch.object(reads, "execute", side_effect=page):
        result = await loop.run(gateway(all_task_risks()))
    if scenario == "short":
        assert result.tool_calls_used == 11
        assert result.stop_reason == "WORK_VERIFIED_EVIDENCE_ONLY"
        assert "WORK_RISK_INCOMPLETE" in result.verifier_results[0].safe_codes
        return
    assert [r.tool_id for r in reads.requests] == ["work.read_project_tasks"]
    if scenario == "more":
        assert result.stop_reason == "WORK_VERIFIED_EVIDENCE_ONLY"
        assert "WORK_RISK_INCOMPLETE" in result.verifier_results[0].safe_codes
    elif scenario == "empty":
        assert result.stop_reason == "WORK_INVESTIGATION_VERIFIED"
        assert not result.evidence
    else:
        assert result.stop_reason == "WORK_CONTEXT_CHANGED" and not result.evidence


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid", ["extra_source", "not_exhaustive", "clarify", "mine", "next"])
async def test_invalid_direct_score_decisions_do_not_dispatch(invalid: str) -> None:
    loop, reads = checkout(resource="agent.v1_7.yaml")
    decision = all_task_risks()
    fields = cast(dict[str, object], decision["final"])
    if invalid == "extra_source":
        fields["sources"] = ["work__read_project_tasks", "risk__read", "work__read_resource"]
    elif invalid == "not_exhaustive":
        fields["exhaustive"] = False
    elif invalid == "clarify":
        fields["clarification_question"] = "Which project?"
    elif invalid == "mine":
        fields["question_kind"] = "MY_TASKS"
    else:
        fields["question_kind"] = "NEXT_TASK"
    result = await loop.run(gateway(decision, decision))
    assert result.status == AgentRunStatus.FAILED
    assert not reads.requests and not result.evidence


@pytest.mark.asyncio
async def test_direct_project_scores_keep_values_and_recheck_access() -> None:
    from work_management_ai.runtime.contracts import ToolExecutionRequest, ToolExecutionResult

    loop, reads = checkout(resource="agent.v1_7.yaml")
    loop.max_calls = 22
    scores = {str(row.resource_id): str(i) for i, row in enumerate(reads.records.tasks)}
    execute = reads.execute

    async def ready(request: ToolExecutionRequest) -> ToolExecutionResult:
        result = await execute(request)
        if "task_ids" in request.typed_input:
            for row in cast(list[dict[str, Any]], result.typed_output["scores"]):
                row.update(state="READY", score=scores[row["task_id"]])
        elif request.tool_id == "risk.read":
            target = str(request.typed_input["task_reference"])
            result.typed_output.update(state="READY", score=scores[target])
        return result

    only = gateway(all_task_risks())
    with patch.object(reads, "execute", side_effect=ready):
        result = await loop.run(only)
    assert len(only.step_requests) == 1
    assert result.stop_reason == "WORK_INVESTIGATION_VERIFIED"
    assert result.tool_calls_used == 12
    assert {
        row["resource_id"]: row["fields"]["score"]
        for row in cast(list[dict[str, Any]], result.typed_output["evidence"])
        if row["resource_type"] == "RISK_CONTEXT"
    } == scores


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "scenario", ["denied", "missing", "version", "foreign", "malformed", "score"]
)
async def test_score_group_never_publishes_unverified_rows(scenario: str) -> None:
    from work_management_ai.runtime.contracts import ToolExecutionRequest, ToolExecutionResult

    loop, reads = checkout(resource="agent.v1_7.yaml")
    execute = reads.execute

    async def changed(request: ToolExecutionRequest) -> ToolExecutionResult:
        result = await execute(request)
        if "task_ids" not in request.typed_input:
            return result
        rows = cast(list[dict[str, Any]], result.typed_output["scores"])
        if scenario == "denied":
            return ToolExecutionResult(status="REJECTED", typed_output={}, safe_error_code="DENIED")
        if scenario == "missing":
            rows.pop()
        elif scenario == "version":
            rows[-1]["task_version"] += 1
        elif scenario == "foreign":
            foreign = reads.project_ref.model_copy(update={"organization_id": uuid4()})
            return result.model_copy(update={"evidence": (foreign,)})
        elif scenario == "malformed":
            rows[-1]["fingerprint"] = "invalid"
        else:
            rows[0].update(state="READY", score="88")
        return result

    with patch.object(reads, "execute", side_effect=changed):
        result = await loop.run(gateway(all_task_risks()))
    assert sum("task_ids" in r.typed_input for r in reads.requests) == 1
    assert not any(ref.resource_type == "RISK_CONTEXT" for ref in result.evidence)
    if scenario == "denied":
        assert result.tool_calls_used == 2
        assert "WORK_RISK_INCOMPLETE" in result.verifier_results[0].safe_codes
    else:
        assert result.status == AgentRunStatus.FAILED
        assert result.stop_reason == (
            "WORK_TOOL_OUTPUT_INVALID" if scenario == "malformed" else "WORK_CONTEXT_CHANGED"
        )


def test_score_group_contract_limits_and_single_read_compatibility() -> None:
    from pydantic import ValidationError

    from work_management_ai.tools.risk.contracts import (
        RiskReadInput,
        RiskScoreBatchInput,
        RiskToolInput,
    )

    ids = [str(uuid4()) for _ in range(21)]
    single = {"task_reference": ids[0], "expected_fingerprint": None}
    assert RiskReadInput.model_validate(single).model_dump(mode="json") == single
    assert isinstance(
        RiskReadInput.model_validate({"task_ids": ids[:20]}).root, RiskScoreBatchInput
    )
    for invalid in ([], ids[:1], ids, [ids[0], ids[0]], ["not-an-id", ids[1]]):
        with pytest.raises(ValidationError):
            RiskReadInput.model_validate({"task_ids": invalid})
    with pytest.raises(ValidationError):
        RiskReadInput.model_validate({**single, "task_ids": ids[:2]})
    with pytest.raises(ValidationError):
        RiskToolInput.model_validate({"task_ids": ids[:2]})


@pytest.mark.asyncio
@pytest.mark.parametrize("count", [1, 2, 20, 21])
async def test_direct_score_page_boundaries(count: int) -> None:
    from dataclasses import replace

    loop, reads = checkout(resource="agent.v1_7.yaml")
    loop.max_calls = 22
    original = reads.records.tasks[0]
    keys = [uuid4() for _ in range(count)]
    tasks = tuple(
        original.model_copy(update={"resource_id": key, "evidence_id": f"TASK:{key}:1"})
        for key in keys
    )
    reads.records = replace(reads.records, tasks=tasks)
    reads.tasks = {row.resource_id: row for row in tasks}
    result = await loop.run(gateway(all_task_risks()))
    if count > 20:
        assert result.tool_calls_used == 1
        assert "WORK_RISK_INCOMPLETE" in result.verifier_results[0].safe_codes
        return
    assert result.stop_reason == "WORK_INVESTIGATION_VERIFIED"
    assert result.tool_calls_used == count + 2
    assert reads.requests[1].typed_input == (
        {"task_reference": str(keys[0])} if count == 1 else {"task_ids": list(map(str, keys))}
    )
    assert {r.resource_id for r in result.evidence if r.resource_type == "RISK_CONTEXT"} == set(
        keys
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case",
    [
        "redundant",
        "revoked",
        "deadline",
        "partial",
        "normal",
        "expired",
        "during_verify",
        "depth",
        "duplicate",
    ],
)
async def test_downstream_followup_after_checkout_review(case: str) -> None:
    """Replay the read boundary of the 29 December follow-up with no network."""
    loop, reads = checkout(
        "Ưu tiên số 1 trễ thêm 5 ngày thì ảnh hưởng việc nào?", "agent.v1_7.yaml"
    )
    project = str(reads.project_ref.resource_id)
    title = "Kích hoạt sandbox ngân hàng"
    root = str(next(row.resource_id for row in reads.records.tasks if row.fields["title"] == title))
    if case == "duplicate":
        targets = [row for row in reads.records.tasks if row.fields["status"] == "TO_DO"]
        targets[0].fields["title"] = targets[1].fields["title"]
    search = goal_call(
        "work__search_tasks", "find", {"project_id": project, "title": title}, None, "START"
    )
    deps = goal_call(
        "work__read_project_dependencies", "edges", {"project_id": project}, None, "START"
    )
    graph = "work__read_dependency_graph"

    def page(number: int) -> dict[str, object]:
        call = goal_call(
            graph, f"g{number}", {"task_id": root, "direction": "DOWNSTREAM"}, f"R{number}.1"
        )
        cast(dict[str, object], call["arguments"]).update(
            page=number, limit=5, max_depth=1 if case == "depth" else 6
        )
        return {"tool_call": call}

    recall = goal_call(
        "work__recall_evidence",
        "prior",
        {
            "scope_type": "PROJECT",
            "scope_id": project,
            "resource_type": "DEPENDENCY",
        },
        "R3.1",
    )
    steps: list[dict[str, object]] = [
        {
            "tool_calls": [search]
            if case in ("partial", "normal", "depth", "duplicate")
            else [search, deps]
        },
        page(1),
    ]
    if case not in ("partial", "depth"):
        steps.append(page(2))
    if case in ("normal", "duplicate"):
        steps.append(final(graph, "work__search_tasks"))
    elif case in ("redundant", "revoked", "during_verify"):
        steps.append({"tool_call": recall})
    model = gateway(*steps)
    verify = reads.verify

    clock = asyncio.get_running_loop()
    now = clock.time
    elapsed = 0.0

    async def recheck(handoff: Any) -> None:
        nonlocal elapsed
        steps_seen = len(model.step_requests)
        if case == "during_verify" and steps_seen == 4:
            elapsed = loop.handoff.budget.timeout_seconds + 1
        if case == "revoked" and steps_seen == 4:
            raise ValueError("WORK_CONTEXT_CHANGED")
        if (case in ("deadline", "expired") and steps_seen == 3) or (
            case in ("partial", "depth") and steps_seen == 2
        ):
            elapsed = loop.handoff.budget.timeout_seconds - (4 if case != "expired" else -1)
        await verify(handoff)

    with (
        patch.object(reads, "verify", side_effect=recheck),
        patch.object(clock, "time", lambda: now() + elapsed),
    ):
        result = await loop.run(model)
    assert not any(r.tool_id == "work.recall_evidence" for r in reads.requests)
    if case in ("revoked", "expired", "during_verify"):
        assert result.status == AgentRunStatus.FAILED and not result.evidence
        return
    assert result.status == AgentRunStatus.COMPLETED, result.stop_reason
    assert len(model.step_requests) == len(steps)
    assert result.stop_reason == (
        "WORK_INVESTIGATION_VERIFIED"
        if case in ("normal", "duplicate")
        else "WORK_VERIFIED_EVIDENCE_ONLY"
    )
    payload = result.model_dump(mode="json")
    payload["typed_output"]["local_date"] = "2026-12-29"
    projection = WorkEvidenceProjection.for_prompt("orchestrator-tool-loop.v24")
    view = cast(dict[str, Any], projection("follow-up", payload, result.evidence))
    summary = view["work_coverage"]
    if case == "partial":
        assert summary["unread_next_pages"] and "downstream_by_task" not in summary
        return
    if case in ("depth", "duplicate"):
        assert "downstream_by_task" not in summary
        if case == "depth":
            assert summary["limited_reads"]
        return
    impact = summary["downstream_by_task"]
    assert impact["root"] == title
    assert impact["direct"] == ["Tích hợp callback thanh toán"]
    assert len(impact["indirect_only"]) == 5
    assert set(impact["indirect_only"]) == {
        "Kiểm thử giao dịch QR đầu cuối",
        "Xuất bảng đối soát theo ngày",
        "Hiển thị lịch sử thanh toán cho thu ngân",
        "Nghiệm thu thanh toán QR",
        "Triển khai thử tại 5 cửa hàng",
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case",
    [
        "timeout",
        "bad_final",
        "both",
        "reordered",
        "revoked",
        "tight",
        "too_large",
        "malformed_and_empty",
    ],
)
async def test_checkout_priority_in_same_conversation(case: str) -> None:
    """Script model choices, exercising actual history, Work, projection and review."""
    from datetime import UTC, datetime

    from evaluations.skills.ablation.parallel_t34 import graph_gateway
    from evaluations.skills.ablation.work_h24 import Turn
    from work_management_ai.agents.orchestrator.tool_loop_contracts import PublishedResponse
    from work_management_ai.evaluation.tool_loop_harness import make_harness
    from work_management_ai.model_gateway.errors import ModelInvalidOutputError
    from work_management_ai.runtime.contracts import ContextReference, TextResponseBlock
    from work_management_ai.runtime.session_history import PriorTurn
    from work_management_ai.runtime.tool_loop_contracts import RunScope

    turn = Turn("complete", MockModelGateway(fixtures={}))
    actor = turn.base.handoff.actor
    first, second = "Kích hoạt sandbox ngân hàng", "Tích hợp callback thanh toán"
    if case == "reordered":
        first, second = second, first
    prior_text = f"Ưu tiên xử lý ở Sao Mai Checkout\n1. {first}\n2. {second}"
    if case in ("tight", "too_large"):
        prior_text += " a" * (7600 if case == "tight" else 10500)
    question = "Nếu ưu tiên số 1 trễ thêm 5 ngày, việc nào có thể bị ảnh hưởng? Kiểm tra lại."
    scope = RunScope(
        organization_id=actor.organization_id,
        membership_id=actor.membership_id,
        conversation_id=uuid4(),
        turn_id=uuid4(),
        orchestration_run_id=uuid4(),
    )
    project = ContextReference(
        reference_id=uuid4(),
        organization_id=scope.organization_id,
        resource_type="PROJECT",
        resource_id=turn.project.resource_id,
        version=1,
        observed_at=datetime(2026, 12, 29, 12, tzinfo=UTC),
        fingerprint="a" * 64,
    )
    if case != "revoked":
        turn.allowed.append(project)
    target = next(t for t in turn.records.tasks if t.fields["title"] == first)
    timeout = case in ("timeout", "both")
    malformed = case == "malformed_and_empty"
    work_model = graph_gateway(
        project.resource_id, target.resource_id, first, timeout=timeout, malformed=malformed
    )
    turn.gateway = work_model
    delegation = turn.responses()[1]
    delegation["tool_call"]["arguments"].update(
        objective=f"Kiểm tra tác động hạ nguồn của {first}.",
        context_ref_ids=[str(project.reference_id)],
        expected_result="Các việc trực tiếp và gián tiếp",
        constraints=["Chỉ đọc"],
    )
    draft = "Chưa thể kiểm tra." if case == "revoked" else "Mọi việc chắc chắn lùi 5 ngày."
    direct = ["Tích hợp callback thanh toán"]
    indirect = [
        "Kiểm thử giao dịch QR đầu cuối",
        "Xuất bảng đối soát theo ngày",
        "Hiển thị lịch sử thanh toán cho thu ngân",
        "Nghiệm thu thanh toán QR",
        "Triển khai thử tại 5 cửa hàng",
    ]
    if case == "reordered":
        direct, indirect = indirect[:2], indirect[2:]
    corrected = (
        f"Trực tiếp gồm {', '.join(direct)}. Gián tiếp gồm {', '.join(indirect)}. "
        "Chưa đủ dữ liệu để kết luận độ trễ của từng việc."
    )
    responses: list[object] = [delegation]
    if case in ("both", "bad_final", "malformed_and_empty"):
        responses.append(
            ModelInvalidOutputError("private", schema_issues=(("text", "empty_visible_answer"),))
        )
    responses.append({"final": draft})
    if case != "revoked":
        responses.append(
            {
                "final": {
                    "score_section": None,
                    "corrections": [
                        {
                            "issue": "CAUSE",
                            "call_id": delegation["tool_call"]["call_id"],
                            "quote": draft,
                            "replacement": corrected,
                        }
                    ],
                }
            }
        )
    orch, value, scope, lease, model, store, *_ = make_harness(
        responses=tuple(responses),
        message=question,
        scope=scope,
        prompt_version="orchestrator-tool-loop.v24",
        backends=turn.backends,
        use_packaged_manifest=True,
    )
    if case in ("tight", "too_large"):
        orch.history_limits = orch.history_limits.model_copy(update={"max_bytes": 24000})
    earlier = scope.model_copy(update={"turn_id": uuid4(), "orchestration_run_id": uuid4()})
    request = await store.put_payload(
        earlier,
        {"role": "user", "text": "Rà soát Sao Mai Checkout và chọn việc ưu tiên."},
        classification="RAW_CONTEXT",
        kind="OBJECTIVE",
        lease=lease,
    )
    response = await store.put_payload(
        earlier,
        {
            "role": "assistant",
            "text": prior_text,
            "verified_publication": {"output": {"blocks": [{"kind": "text", "text": prior_text}]}},
            "references": [project.model_dump(mode="json")],
        },
        classification="RAW_CONTEXT",
        kind="MODEL_OUTPUT",
        lease=lease,
    )
    result = await orch.run_segment(
        value,
        scope=scope,
        lease=lease,
        checkpoint=None,
        prior_turns=(PriorTurn(scope=earlier, request_ref=request, response_ref=response),),
    )
    assert isinstance(result, PublishedResponse)
    assert first in str(model.step_requests[0].items)
    assert len(turn.children) == (0 if case == "revoked" else 1)
    if case == "revoked":
        assert not work_model.step_requests and first not in str(result.output.blocks)
        return
    if case in ("tight", "too_large"):
        synthesis = model.step_requests[1]
        previous = [item.content for item in synthesis.items if item.role == "assistant"]
        if case == "tight":
            assert any(prior_text in str(v) for v in previous)
            assert "dependency_table" in str(synthesis.items)
        else:
            assert not previous
    child = turn.children[0]
    assert child["stop"] == (
        "WORK_VERIFIED_EVIDENCE_ONLY" if timeout or malformed else "WORK_INVESTIGATION_VERIFIED"
    )
    assert child["scope_ok"] and child["tools"] == [
        "work.search_tasks",
        "work.read_dependency_graph",
        "work.read_dependency_graph",
    ]
    (review,) = [r for r in model.step_requests if r.response_schema.__name__.endswith("Review")]
    (obs,) = json.loads(str(review.items[-1].content))["observations"].values()
    impact = obs["work_coverage"]["downstream_by_task"]
    assert impact["root"] == first
    assert impact["direct"] == sorted(direct)
    assert impact["indirect_only"] == sorted(indirect)
    assert "downstream_by_task" in str(review.items[0].content)
    assert "downstream_by_task" in str(model.step_requests[1].items[0].content)
    assert str(target.resource_id) in str(obs["typed_output"]["read_coverage"])
    assert result.output.blocks == (TextResponseBlock(text=corrected),)
    model.assert_complete()
