"""Reconstruct T35 failure boundaries on synthetic Checkout. No provider calls."""

from typing import Any
from uuid import UUID

import pytest

from evaluations.skills.ablation import parallel_t34 as t34
from evaluations.skills.ablation.work_live import checkout
from work_management_ai.agents.work_intelligence.contracts import (
    WorkReadCoverage,
    pending_graph_pages,
)
from work_management_ai.model_gateway.contracts import ModelUsage
from work_management_ai.model_gateway.errors import ModelInvalidOutputError
from work_management_ai.model_gateway.mock import MockModelGateway


def read(name: str, step: int, **args: object) -> dict[str, object]:
    return {
        "name": name,
        "call_id": f"call{step}_{name}",
        "arguments": {
            **args,
            "investigation": {
                "assessment": "START" if step == 1 else "ADVANCED",
                "source_call_id": None if step == 1 else f"R{step - 1}.1",
                "unresolved": "Which paths are verified?",
                "expected_gain": "Check remaining scope.",
            },
        },
    }


def page(
    number: int, *, depth: int = 2, more: bool = False, limited: bool = False
) -> WorkReadCoverage:
    return WorkReadCoverage(
        tool="work.read_dependency_graph",
        filters={
            "direction": "BOTH",
            "max_depth": depth,
            "task_id": str(UUID(int=1)),
            "limit": 5,
            "page": number,
        },
        resolution="UNIQUE",
        read=5,
        shown=5,
        omitted=0,
        next_page=number + 1 if more else None,
        depth_limited=limited,
    )


def test_deepen_only_after_finishing_the_existing_page_chain() -> None:
    first, last = page(1, more=True), page(2, limited=True)
    deep = page(1, depth=6)
    assert pending_graph_pages([first]) == [last.filters]
    assert pending_graph_pages([last, first]) == [deep.filters]
    assert pending_graph_pages([first, last, deep]) == []
    assert pending_graph_pages([last]) == []
    assert pending_graph_pages([last, page(1, depth=4), first]) == []
    assert pending_graph_pages([first, last, deep.model_copy(update={"depth_limited": True})]) == []
    assert (
        pending_graph_pages([page(1, limited=True).model_copy(update={"page_limited": True})]) == []
    )
    assert pending_graph_pages([first, last, page(1, depth=6, more=True)]) == [
        page(2, depth=6).filters
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case", ["graph", "project", "partial", "no_reads", "generic", "revoked", "mixed"]
)
async def test_work_after_two_invalid_native_calls(case: str) -> None:
    loop, reads = checkout(t34.CASES["coverage"][0], "agent.v1_7.yaml")
    project = reads.project_ref.resource_id
    key = "work_intelligence.vi.step:"
    fixtures: dict[str, object] = {}
    if case == "graph":
        root = next(t for t in reads.records.tasks if t.fields["title"] == t34.ROOT)
        fixtures[key + "1"] = {
            "tool_call": read("work__search_tasks", 1, project_id=str(project), title=t34.ROOT)
        }
        for n in (1, 2):
            fixtures[key + str(n + 1)] = {
                "tool_call": read(
                    "work__read_dependency_graph",
                    n + 1,
                    task_id=str(root.resource_id),
                    direction="DOWNSTREAM",
                    max_depth=6,
                    page=n,
                    limit=5,
                )
            }
    elif case != "no_reads":
        calls: list[dict[str, Any]] = []
        for tool in ("tasks", "dependencies", "blockers"):
            args: dict[str, object] = {"project_id": str(project)}
            if case == "partial" and tool == "tasks":
                args["limit"] = 1
            calls.append(read("work__read_project_" + tool, 1, **args))
        fixtures[key + "1"] = {"tool_calls": calls}
    start = len(fixtures) + 1
    for step in (start, start + 1):
        generic = case == "generic" or (case == "mixed" and step != start)
        fixtures[key + str(step)] = ModelInvalidOutputError(
            "PRIVATE_ERROR_BODY",
            reason=None if generic else "malformed_tool_call",
            usage=ModelUsage(1000, 8000),
        )
    model = MockModelGateway(fixtures=fixtures)
    if case == "revoked":

        class Revoked:
            async def verify(self, handoff: Any) -> None:
                if len(model.step_requests) >= start + 1:
                    raise ValueError("revoked")
                await reads.verify(handoff)

        loop.goal_access = Revoked()
    result = await loop.run(model)
    assert len(model.step_requests) == start + 1
    assert loop.output_used >= 16000
    assert len(reads.requests) == (0 if case == "no_reads" else 3)
    assert "PRIVATE_ERROR_BODY" not in str(model.step_requests[-1].items)
    if case in ("graph", "project"):
        assert result.stop_reason == "WORK_VERIFIED_EVIDENCE_ONLY"
        assert len(result.evidence) == (14 if case == "graph" else 23)
        assert result.typed_output["limitations"] and not result.typed_output["claims"]
        if case == "project":
            assert not model.step_requests[-1].tools
    else:
        assert not result.evidence
        assert result.stop_reason == (
            "WORK_CONTEXT_CHANGED" if case == "revoked" else "MODEL_INVALID_OUTPUT"
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case", ["both", "deeper", "only_shallow", "partial_deep", "project", "full_both"]
)
async def test_checkout_overlapping_graph_scopes(case: str) -> None:
    from typing import cast

    from work_management_ai.agents.orchestrator.tool_loop_contracts import ModelFinalResponse
    from work_management_ai.agents.orchestrator.work_projection import WorkEvidenceProjection
    from work_management_ai.agents.orchestrator.work_review import WorkReview
    from work_management_ai.model_gateway.tool_contracts import ToolItem
    from work_management_ai.runtime.delegation import work_delegation_output

    loop, reads = checkout(t34.CASES["coverage"][0], "agent.v1_7.yaml")
    requested = case != "only_shallow"
    loop.handoff = loop.handoff.model_copy(update={"dependency_paths": requested})
    project = str(reads.project_ref.resource_id)
    root = str(next(t.resource_id for t in reads.records.tasks if t.fields["title"] == t34.ROOT))
    graph = "work__read_dependency_graph"
    calls = [read("work__search_tasks", 1, project_id=project, title=t34.ROOT)]
    if case == "project":
        calls.extend(
            read("work__read_project_" + name, 1, project_id=project)
            for name in ("tasks", "dependencies")
        )
    steps: list[object] = [{"tool_calls": calls}]
    if case != "full_both":
        steps.append(
            {
                "tool_call": read(
                    graph,
                    2,
                    task_id=root,
                    direction="DOWNSTREAM" if case == "deeper" else "BOTH",
                    max_depth=1,
                    page=1,
                    limit=5,
                )
            }
        )
    if case not in ("project", "only_shallow"):
        last = {"partial_deep": 1, "full_both": 3}.get(case, 2)
        for n in range(1, last + 1):
            steps.append(
                {
                    "tool_call": read(
                        graph,
                        len(steps) + 1,
                        task_id=root,
                        direction="BOTH" if case == "full_both" else "DOWNSTREAM",
                        max_depth=6,
                        page=n,
                        limit=5,
                    )
                }
            )
    from work_management_ai.model_gateway.errors import ModelTimeoutError

    if case in ("deeper", "project"):
        steps.append(
            {
                "final": {
                    "question_kind": "EVIDENCE",
                    "sources": [graph, "work__search_tasks"],
                    "exhaustive": True,
                    "limitations": [],
                    "requested_handoff": None,
                    "clarification_question": None,
                }
            }
        )
    else:
        steps.append(ModelTimeoutError("timeout"))
    model = MockModelGateway(
        fixtures={f"work_intelligence.vi.step:{i}": v for i, v in enumerate(steps, 1)}
    )
    result = await loop.run(model)
    assert result.stop_reason == (
        "WORK_INVESTIGATION_VERIFIED"
        if case in ("deeper", "project")
        else "WORK_VERIFIED_EVIDENCE_ONLY"
    )
    hint = "Requested dependency paths are still unchecked"
    assert (hint in str(model.step_requests[0].items)) is requested
    assert (hint in str(model.step_requests[1].items)) is (requested and case != "project")
    assert hint not in str(model.step_requests[-1].items)
    output = work_delegation_output(UUID(int=36), result)
    payload = output.model_dump(mode="json")
    projection = WorkEvidenceProjection.for_prompt("orchestrator-tool-loop.v24")
    view = cast(dict[str, Any], projection("work", payload, output.evidence))
    summary = view["work_coverage"]
    assert bool(summary["limited_reads"]) is (case != "full_both")
    if case in ("only_shallow", "partial_deep"):
        assert "downstream_by_task" not in summary
        assert summary["graph_continuations"]
        return
    if case == "project":
        assert "graph_continuations" not in summary
        assert "visible_project_paths" in summary
    else:
        impact = summary["downstream_by_task"]
        assert impact["counts"] == {"direct": 1, "indirect_only": 5}
        callback = "Tích hợp callback thanh toán"
        qr = "Kiểm thử giao dịch QR đầu cuối"
        export = "Xuất bảng đối soát theo ngày"
        history = "Hiển thị lịch sử thanh toán cho thu ngân"
        acceptance = "Nghiệm thu thanh toán QR"
        pilot = "Triển khai thử tại 5 cửa hàng"
        assert impact["direct"] == [callback]
        assert set(impact["indirect_only"]) == {qr, export, history, acceptance, pilot}
        assert impact["direct_successors"] == {
            t34.ROOT: [callback],
            callback: [qr, export],
            export: [history],
            history: [acceptance],
            qr: [acceptance],
            acceptance: [pilot],
        }
        assert "edge_ids" not in str(view)
    items = (ToolItem(kind="tool_result", call_id="work", content=view),)
    for limit in (1, 5):
        compact, omitted = projection.reduce(items, limit)
        assert omitted
        review = WorkReview.prepare(ModelFinalResponse.from_markdown("Review draft"), compact)
        assert review is not None
        coverage = cast(dict[str, Any], review.observations["work"])["work_coverage"]
        if case == "project":
            assert (
                coverage["verified_joins_before_reduction"]
                == summary["visible_project_paths"]["joins"]
            )
        else:
            assert coverage["downstream_by_task"] == summary["downstream_by_task"]
    assert "edge_ids" not in str(model.step_requests[-1].items)
    if case in ("both", "full_both"):
        # Missing and foreign page bindings cannot certify a traversal.
        pages = payload["typed_output"]["read_coverage"]
        for item in pages:
            if item.get("edge_ids"):
                if case == "full_both":
                    bindings = item.pop("edge_ids")
                    missing = cast(dict[str, Any], projection("missing", payload, output.evidence))
                    assert "downstream_by_task" not in missing["work_coverage"]
                    item["edge_ids"] = bindings
                item["edge_ids"][0] = str(UUID(int=37))
                break
        bad = cast(dict[str, Any], projection("bad", payload, output.evidence))
        assert "downstream_by_task" not in bad["work_coverage"]


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["stale", "changed", "rejected", "malformed", "compact"])
async def test_checkout_graph_recovery_keeps_only_revalidated_risk(case: str) -> None:
    from typing import cast
    from unittest.mock import patch

    from work_management_ai.agents.orchestrator.work_projection import WorkEvidenceProjection
    from work_management_ai.agents.work_intelligence.contracts import WorkIntelligenceOutput
    from work_management_ai.model_gateway.errors import ModelTimeoutError
    from work_management_ai.runtime.contracts import ToolExecutionRequest, ToolExecutionResult
    from work_management_ai.runtime.delegation import work_delegation_output, work_records_fit

    loop, reads = checkout(t34.CASES["coverage"][0], "agent.v1_7.yaml")
    loop.handoff = loop.handoff.model_copy(update={"dependency_paths": True})
    task = next(t for t in reads.records.tasks if t.fields["title"] == t34.ROOT)
    root = str(task.resource_id)
    project = str(reads.project_ref.resource_id)
    expected = "0" * 64 if case == "rejected" else None
    steps: list[object] = [
        {"tool_call": read("work__search_tasks", 1, project_id=project, title=t34.ROOT)},
    ]
    for page_number in (1, 2, 3):
        step = page_number + 1
        calls = [
            read(
                "work__read_dependency_graph",
                step,
                task_id=root,
                direction="BOTH",
                max_depth=6,
                page=page_number,
                limit=5,
            )
        ]
        if page_number == 1:
            calls.extend(
                [
                    read("work__read_blockers", step, task_id=root),
                    read("risk__read", step, task_reference=root, expected_fingerprint=expected),
                ]
            )
        steps.append({"tool_calls": calls})
    if case == "malformed":
        steps.extend(
            ModelInvalidOutputError("invalid", reason="malformed_tool_call") for _ in range(2)
        )
    else:
        steps.append(ModelTimeoutError("timeout"))
    model = MockModelGateway(
        fixtures={f"work_intelligence.vi.step:{i}": v for i, v in enumerate(steps, 1)}
    )
    execute = reads.execute

    async def stale_read(request: ToolExecutionRequest) -> ToolExecutionResult:
        response = await execute(request)
        if request.tool_id == "risk.read" and response.status == "SUCCEEDED":
            response.typed_output.update(state="STALE", score="71", limitations=["CONTEXT_CHANGED"])
            if case == "changed" and request.typed_input.get("expected_fingerprint"):
                response.typed_output["fingerprint"] = "1" * 64
        return response

    with (
        patch.object(reads, "execute", side_effect=stale_read),
        patch(
            "work_management_ai.agents.work_intelligence.tool_loop.WORK_EVIDENCE_LIMIT",
            22 if case == "compact" else 64,
        ),
    ):
        result = await loop.run(model)
    risks = [r.typed_input for r in reads.requests if r.tool_id == "risk.read"]
    if case == "changed":
        assert result.stop_reason == "WORK_CONTEXT_CHANGED" and not result.evidence
        return
    assert result.stop_reason == "WORK_VERIFIED_EVIDENCE_ONLY"
    output = WorkIntelligenceOutput.model_validate(result.typed_output)
    assert work_records_fit(loop.run_id, result)
    handoff = work_delegation_output(loop.run_id, result)
    projection = WorkEvidenceProjection.for_prompt("orchestrator-tool-loop.v24")
    view = cast(
        dict[str, Any], projection("work", handoff.model_dump(mode="json"), handoff.evidence)
    )
    if case == "compact":
        assert "downstream_by_task" not in view["work_coverage"]
        assert len(output.evidence) <= 22
        assert any(page.omitted for page in output.read_coverage)
        assert any(
            item.resource_type == "TASK" and item.resource_id == task.resource_id
            for item in output.evidence
        )
    else:
        assert sum(item.resource_type == "DEPENDENCY" for item in output.evidence) == 11
        assert view["work_coverage"]["downstream_by_task"]["counts"] == {
            "direct": 1,
            "indirect_only": 5,
        }
    rows = [
        row for row in view["typed_output"]["evidence"] if row["resource_type"] == "RISK_CONTEXT"
    ]
    if case == "rejected":
        assert len(risks) == 1 and not rows
        assert "WORK_RISK_INCOMPLETE" in result.verifier_results[0].safe_codes
        return
    (row,) = rows
    assert (
        len(risks) == 2 and risks[-1]["expected_fingerprint"] == row["evidence_id"].split(":")[-1]
    )
    assert row["resource_id"] == root and row["fields"]["state"] == "STALE"
    assert row["fields"]["score"] is None and row["fields"]["limitations"] == ["CONTEXT_CHANGED"]
