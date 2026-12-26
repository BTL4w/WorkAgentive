"""Checkout synthesis and evidence preservation across the v16 through v18 prompts."""

from typing import Any, cast

import pytest
from fixtures.checkout_history import CASES, CheckoutTurn, observe_projection

from work_management_ai.agents.orchestrator.prompts.conversation_v1 import (
    CONCISE_PROMPT_VERSION,
    GROUNDED_PROMPT_VERSION,
    INVESTIGATION_PROMPT_VERSION,
)
from work_management_ai.agents.orchestrator.tool_loop_contracts import PublishedResponse
from work_management_ai.evaluation.tool_loop_harness import make_harness
from work_management_ai.runtime.contracts import AgentId


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "version", [INVESTIGATION_PROMPT_VERSION, GROUNDED_PROMPT_VERSION, CONCISE_PROMPT_VERSION]
)
@pytest.mark.parametrize("case", CASES)
async def test_checkout_history(version: str, case: str, monkeypatch: pytest.MonkeyPatch) -> None:
    turn = CheckoutTurn(case)
    orch, value, scope, lease, gateway, *_ = make_harness(
        responses=turn.responses(),
        message=turn.message,
        backends=turn.backends,
        prompt_version=version,
        use_packaged_manifest=True,
        specialists=(
            (AgentId.WORK_INTELLIGENCE, "Investigate work."),
            (AgentId.RISK, "Explain stored risk."),
        ),
    )
    check = observe_projection(monkeypatch, gateway, case)
    result = await orch.run_segment(value, scope=scope, checkpoint=None, lease=lease)
    assert isinstance(result, PublishedResponse)
    check()
    assert result.output.stop_reason == "ANSWER_READY"
    if case == "scores" and version != INVESTIGATION_PROMPT_VERSION:
        item = next(
            item
            for item in gateway.step_requests[-1].items
            if item.call_id and item.call_id.startswith("work") and item.kind == "tool_result"
        )
        compact = cast(dict[str, Any], item.content)
        graph = compact["work_coverage"]["visible_project_paths"]
        assert graph["direct_successors"]["Kích hoạt sandbox ngân hàng"] == [
            "Tích hợp callback thanh toán"
        ]
    if case == "work":
        work = cast(dict[str, Any], gateway.step_requests[-1].items[-1].content)
        coverage = work["work_coverage"]
        assert not coverage["unread_next_pages"]
        paths = coverage["visible_project_paths"]
        targets = {r["target"]: r for r in paths["root_paths"]}
        acceptance = targets["Nghiệm thu thanh toán QR"]
        assert acceptance["total"] == 3
        assert acceptance["paths_via_ancestor"]["Tích hợp callback thanh toán"] == 2
        rollout = targets["Triển khai thử tại 5 cửa hàng"]
        assert "Dựng màn hình quét mã QR" not in rollout["paths_via_ancestor"]
        if version == INVESTIGATION_PROMPT_VERSION:
            assert "on_every_root_path" not in rollout
        else:
            successors = paths["direct_successors"]
            assert successors["Kích hoạt sandbox ngân hàng"] == ["Tích hợp callback thanh toán"]
            assert successors["Dựng màn hình quét mã QR"] == []
            assert successors["Xuất bảng đối soát theo ngày"] == [
                "Hiển thị lịch sử thanh toán cho thu ngân"
            ]
            assert set(rollout["on_every_root_path"]) == {
                "Chốt quy tắc ghi nhận giao dịch",
                "Nghiệm thu thanh toán QR",
            }
        impact = {r["task"]: r["successors"] for r in paths["unfinished_reachability"]}
        assert impact["Kích hoạt sandbox ngân hàng"] == {
            "direct": 1,
            "indirect_only": 5,
            "total": 6,
        }
        assert impact["Tích hợp callback thanh toán"] == {
            "direct": 2,
            "indirect_only": 3,
            "total": 5,
        }


@pytest.mark.parametrize("changed", [False, True])
def test_risk_compaction_requires_exact_explanation_and_keeps_target(changed: bool) -> None:
    from copy import deepcopy
    from uuid import uuid4

    from work_management_ai.agents.orchestrator.work_projection import WorkEvidenceProjection
    from work_management_ai.model_gateway.tool_contracts import ToolItem
    from work_management_ai.runtime.contracts import ContextReference

    turn = CheckoutTurn("board24")
    org = uuid4()
    project = WorkEvidenceProjection()
    items: list[ToolItem] = []
    for agent, rows, data, reason in (
        ("risk", (turn.risk_item,), turn.risk.model_dump(mode="json"), "STORED_RATIONALE_FALLBACK"),
        (
            "work_intelligence",
            turn.work.evidence,
            turn.work.model_dump(mode="json"),
            "WORK_INVESTIGATION_VERIFIED",
        ),
    ):
        refs = tuple(
            ContextReference(
                organization_id=org,
                reference_id=turn.ref_id(r.resource_id, r.resource_type),
                resource_type=r.resource_type,
                resource_id=r.resource_id,
                observed_at=r.observed_at,
                version=r.resource_version,
            )
            for r in rows
        )
        if agent == "risk" and changed:
            data["explanation"]["observation_explanations"][0]["text"] = "Distinct evidence"
        source: dict[str, Any] = dict(
            agent_id=agent,
            status="COMPLETED",
            stop_reason=reason,
            evidence=[r.model_dump(mode="json") for r in refs],
            typed_output=data,
        )
        items.append(
            ToolItem(kind="tool_result", call_id=agent, content=project(agent, source, refs))
        )
    saved = deepcopy(items)
    (risk, work), dropped = project.reduce(tuple(items), 1)
    assert dropped and items == saved
    card = cast(dict[str, Any], risk.content)["typed_output"]
    explanation = card["explanation"]
    if changed:
        assert explanation["observation_explanations"][0]["text"] == "Distinct evidence"
    else:
        assert explanation["same_as_stored_observations_and_notes"]
    assert card["score"] == "72" and card["state"] == "READY"
    assert card["permitted_sources"] and card["observations"]
    assert any(
        r["resource_type"] == "TASK"
        and r["resource_id"] == card["task_id"]
        and r["resource_version"] == card["task_version"]
        for r in cast(dict[str, Any], work.content)["typed_output"]["evidence"]
    )


@pytest.mark.parametrize("reverse", [False, True])
def test_grounded_board_keeps_totals_and_deadlines(reverse: bool) -> None:
    from copy import deepcopy
    from uuid import uuid4

    from work_management_ai.agents.orchestrator.work_projection import WorkEvidenceProjection
    from work_management_ai.model_gateway.tool_contracts import ToolItem
    from work_management_ai.runtime.contracts import ContextReference

    turn = CheckoutTurn("board24")
    data = turn.work.model_dump(mode="json")
    data["local_date"] = "2026-12-24"
    if reverse:
        data["evidence"].reverse()
        next(r for r in data["evidence"] if r["resource_type"] == "TASK")["fields"][
            "is_assigned"
        ] = False
    org = uuid4()
    refs = tuple(
        ContextReference(
            organization_id=org,
            reference_id=uuid4(),
            resource_type=row["resource_type"],
            resource_id=row["resource_id"],
            observed_at=row["observed_at"],
            version=row["resource_version"],
        )
        for row in data["evidence"]
    )
    source: dict[str, Any] = dict(
        agent_id="work_intelligence",
        status="COMPLETED",
        stop_reason="WORK_INVESTIGATION_VERIFIED",
        evidence=[r.model_dump(mode="json") for r in refs],
        typed_output=data,
    )
    saved = deepcopy(source)
    project = WorkEvidenceProjection(grounded=True)
    item = ToolItem(kind="tool_result", call_id="work", content=project("work", source, refs))
    limit = sum(r.resource_type != "DEPENDENCY" for r in refs)
    (result,), dropped = project.reduce((item,), limit)
    assert len(dropped) == 11 and all(r.resource_type == "DEPENDENCY" for r in dropped)
    view = cast(dict[str, Any], result.content)
    coverage = view["work_coverage"]
    assert coverage["scope"] == "PARTIAL" and "visible_project_paths" not in coverage
    assert coverage["omitted_by_type"] == {"DEPENDENCY": 11}
    counts = coverage["visible_task_counts"]
    assert (counts["total"], counts["done"], counts["overdue"]) == (10, 3, 7)
    tasks = [r for r in view["typed_output"]["evidence"] if r["resource_type"] == "TASK"]
    assert {r["reference_id"] for r in tasks} == {
        str(r.reference_id) for r in refs if r.resource_type == "TASK"
    }
    assert any(row["fields"]["due_date"] == "2026-12-22" for row in tasks)
    assert source == saved

    if reverse:
        assert "visible_tasks_is_assigned" not in coverage
        assert sum(row["fields"]["is_assigned"] for row in tasks) == 9
    else:
        assert coverage["visible_tasks_is_assigned"] is True
        assert all("is_assigned" not in row["fields"] for row in tasks)
    (partial,), omitted = project.reduce((item,), 1)
    gap = cast(dict[str, Any], partial.content)["work_coverage"]
    assert gap["omitted_by_type"]["TASK"] == sum(r.resource_type == "TASK" for r in omitted) > 0
    assert "visible_task_counts" not in gap
    assert project.reduce((item,), limit) == ((result,), dropped)
