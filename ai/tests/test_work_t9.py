"""Sao Mai release checks at the model boundary, independent of prose quality."""

from typing import Any, cast
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from fixtures.checkout_history import NOW, PROJECT_REF, CheckoutTurn

from work_management_ai.agents.orchestrator.prompts.conversation_v1 import (
    CONCISE_PROMPT_VERSION,
    GROUNDED_PROMPT_VERSION,
    INVESTIGATION_PROMPT_VERSION,
    build_conversation_prompt,
)
from work_management_ai.agents.orchestrator.tool_loop_contracts import PublishedResponse
from work_management_ai.evaluation.tool_loop_harness import make_harness
from work_management_ai.runtime.contracts import AgentId, ContextReference
from work_management_ai.runtime.session_history import PriorTurn
from work_management_ai.runtime.tool_loop_contracts import RunScope, ToolLoopLimits

QUESTIONS = {
    1: "Tổng quan Sao Mai Checkout, các phụ thuộc và blocker hiện tại?",
    2: "So sánh ảnh hưởng trực tiếp và gián tiếp của sandbox và callback ở Sao Mai Checkout.",
    3: "Có phải mọi đường tới nghiệm thu Sao Mai Checkout đều đi qua callback?",
    4: "Ngân hàng có thể mất thêm 3 ngày cấp sandbox. Sao Mai Checkout nên làm gì?",
    5: "Ai chưa được giao việc? Nêu điểm đã lưu và ngày hoàn thành chắc chắn của Sao Mai Checkout.",
    6: "Có thể dùng giả lập thay sandbox để nghiệm thu Sao Mai Checkout không?",
    7: "Gỡ điểm nghẽn đó thì còn rủi ro nào? Đề xuất ưu tiên trong ba ngày.",
    8: "Báo cáo lãnh đạo về Sao Mai Checkout, nguy cơ trễ, quyết định và đánh đổi.",
}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "version", [INVESTIGATION_PROMPT_VERSION, GROUNDED_PROMPT_VERSION, CONCISE_PROMPT_VERSION]
)
@pytest.mark.parametrize(
    ("case", "all_ready"),
    [*((case, False) for case in QUESTIONS), pytest.param(5, True, id="5-all-ready")],
)
async def test_checkout_release_evidence(case: int, version: str, all_ready: bool) -> None:
    turn = CheckoutTurn({5: "scores", 8: "board24"}.get(case, "work"))
    turn.work = turn.work.model_copy(
        update={"local_date": NOW.astimezone(ZoneInfo("Asia/Ho_Chi_Minh")).date()}
    )
    descriptions = {
        "Kiểm thử giao dịch QR đầu cuối": "30 giao dịch sandbox, không thu tiền hai lần.",
        "Xuất bảng đối soát theo ngày": "Khớp nhật ký sandbox từng cửa hàng.",
    }
    for row in turn.work.evidence:
        title = row.fields.get("title")
        if row.resource_type == "TASK" and isinstance(title, str) and title in descriptions:
            row.fields["description"] = descriptions[title]

    if all_ready:
        base = tuple(row for row in turn.work.evidence if row.resource_type != "RISK_CONTEXT")
        scores = tuple(
            turn.risk_item.model_copy(
                update={
                    "resource_id": task.resource_id,
                    "resource_version": task.resource_version,
                    "evidence_id": f"RISK_CONTEXT:{task.resource_id}:{task.resource_version}",
                    "fields": {"state": "READY", "scope": "MANAGER", "score": str(50 + i)},
                }
            )
            for i, task in enumerate(row for row in base if row.resource_type == "TASK")
        )
        turn.work = turn.work.model_copy(update={"evidence": base + scores})
    responses = turn.responses()
    orch, value, scope, lease, gateway, store, *_ = make_harness(
        responses=responses[1:] if case == 7 else responses,
        message=QUESTIONS[case],
        prompt_version=version,
        backends=turn.backends,
        limits=ToolLoopLimits(total_tool_calls=24),
        use_packaged_manifest=True,
        specialists=((AgentId.WORK_INTELLIGENCE, "Inspect work."), (AgentId.RISK, "Explain risk.")),
    )
    offers: list[tuple[ContextReference, ...]] = []
    prior: tuple[PriorTurn, ...] = ()

    def remember(_: RunScope, refs: tuple[ContextReference, ...]) -> None:
        offers.append(refs)

    if case == 7:
        orch.prior_read_sink = remember
        earlier = scope.model_copy(update={"turn_id": uuid4(), "orchestration_run_id": uuid4()})
        project = ContextReference(
            reference_id=PROJECT_REF,
            organization_id=scope.organization_id,
            resource_type="PROJECT",
            resource_id=turn.project.resource_id,
            version=1,
            observed_at=NOW,
            fingerprint="a" * 64,
        )
        question = await store.put_payload(
            earlier,
            {"role": "user", "text": QUESTIONS[1]},
            classification="RAW_CONTEXT",
            kind="OBJECTIVE",
            lease=lease,
        )
        answer = await store.put_payload(
            earlier,
            {
                "role": "assistant",
                "text": "Sao Mai Checkout đang chờ sandbox.",
                "verified_publication": {
                    "output": {
                        "blocks": [{"kind": "text", "text": "Sao Mai Checkout đang chờ sandbox."}]
                    }
                },
                "references": [project.model_dump(mode="json")],
            },
            classification="RAW_CONTEXT",
            kind="MODEL_OUTPUT",
            lease=lease,
        )
        prior = (PriorTurn(scope=earlier, request_ref=question, response_ref=answer),)

    result = await orch.run_segment(
        value, scope=scope, lease=lease, checkpoint=None, prior_turns=prior
    )
    assert isinstance(result, PublishedResponse) and result.output.stop_reason == "ANSWER_READY"
    gateway.assert_complete()
    observations = {
        item.call_id.rstrip("0"): cast(dict[str, Any], item.content)
        for item in gateway.step_requests[-1].items
        if item.kind == "tool_result" and item.call_id
    }
    work = observations["work"]
    coverage = work["work_coverage"]
    evidence = work["typed_output"]["evidence"]
    tasks = {r["fields"]["title"]: r for r in evidence if r["resource_type"] == "TASK"}
    assert len(tasks) == 10 and coverage["returned_by_type"]["DEPENDENCY"] == 11
    assert not coverage["unread_next_pages"]
    paths = coverage["visible_project_paths"]
    assert ("direct_successors" in paths) == (version != INVESTIGATION_PROMPT_VERSION)
    if version != CONCISE_PROMPT_VERSION:
        assert "blocker_exposure" not in coverage
    elif case in (7, 8):
        exposure = coverage["blocker_exposure"]
        (group,) = exposure["groups"]
        assert group["task_with_unresolved_blocker"] == "Kích hoạt sandbox ngân hàng"
        assert group["task_status"] == "IN_PROGRESS" and group["blocker_statuses"] == ["OPEN"]
        risks = {
            row[0]: dict(zip(exposure["columns"], row, strict=True))
            for row in group["downstream_risk_only"]
        }
        assert len(risks) == 6
        callback = risks["Tích hợp callback thanh toán"]
        assert callback["status"] == "IN_PROGRESS" and callback["on_every_path"] is True
        for target in ("Nghiệm thu thanh toán QR", "Triển khai thử tại 5 cửa hàng"):
            assert risks[target] == {
                "task": target,
                "status": "TO_DO",
                "paths_via_required_input": 2,
                "total_root_paths": 3,
                "on_every_path": False,
            }
    if case == 1:
        assert coverage["visible_task_counts"]["overdue"] == 6
        assert sum(task["fields"]["status"] == "DONE" for task in tasks.values()) == 3
        assert coverage["returned_by_type"]["BLOCKER"] == 2
        blockers = [r for r in evidence if r["resource_type"] == "BLOCKER"]
        assert sum(row["fields"]["status"] == "OPEN" for row in blockers) == 1
    elif case == 2:
        reach = {r["task"]: r["successors"] for r in paths["unfinished_reachability"]}
        assert reach["Kích hoạt sandbox ngân hàng"] == {"direct": 1, "indirect_only": 5, "total": 6}
        assert reach["Tích hợp callback thanh toán"] == {
            "direct": 2,
            "indirect_only": 3,
            "total": 5,
        }
    elif case == 3:
        routes = {r["target"]: r for r in paths["root_paths"]}
        target = routes["Nghiệm thu thanh toán QR"]
        assert target["paths_via_ancestor"]["Tích hợp callback thanh toán"] == 2
        assert target["total"] == 3
    elif case == 4:
        assert tasks["Triển khai thử tại 5 cửa hàng"]["fields"]["due_date"] == "2026-12-22"
        assert all("completion_date" not in t["fields"] for t in tasks.values())
    elif case == 5:
        assert all(t["fields"]["is_assigned"] for t in tasks.values())
        assert coverage["visible_task_risk"] == {
            "tasks": 10,
            "ready_with_score": 10 if all_ready else 3,
            "checked_without_score": 0,
            "unchecked": 0 if all_ready else 7,
        }
        if all_ready:
            visible = {
                r["resource_id"]: r["fields"]["score"]
                for r in evidence
                if r["resource_type"] == "RISK_CONTEXT"
            }
            assert visible == {
                str(r.resource_id): r.fields["score"]
                for r in turn.work.evidence
                if r.resource_type == "RISK_CONTEXT"
            }
    elif case == 6:
        assert all(tasks[k]["fields"]["description"] == v for k, v in descriptions.items())
    elif case == 7:
        assert [r.reference_id for r in offers[0]] == [PROJECT_REF]
        assert str(PROJECT_REF) in str(gateway.step_requests[0].items)
        assert "project" not in observations
    else:
        assert observations["risk"]["stop_reason"] == "STORED_RATIONALE_FALLBACK"
        assert observations["risk"]["typed_output"]["score"] == "72"
        assert coverage["returned_by_type"]["PROJECT"] == 1


@pytest.mark.parametrize("tools", [True, False])
def test_concise_prompt_preserves_grounding_and_repair_priority(tools: bool) -> None:
    def system(version: str, hint: str | None = None) -> str:
        item = build_conversation_prompt(
            skills=(), tools_available=tools, prompt_version=version, repair_hint=hint
        )
        assert isinstance(item.content, str)
        return item.content

    grounded = system(GROUNDED_PROMPT_VERSION)
    brief = system(CONCISE_PROMPT_VERSION)
    assert brief.startswith(grounded)
    assert "350 words" in brief[len(grounded) :]
    assert system(CONCISE_PROMPT_VERSION, "Fix format").endswith("Fix format")
