"""Shared Sao Mai turns for release checks and paired offline measurements."""

from uuid import UUID
from zoneinfo import ZoneInfo

from fixtures.checkout_history import NOW, PROJECT_REF, CheckoutTurn

from work_management_ai.agents.orchestrator.tool_loop_contracts import PublishedResponse
from work_management_ai.evaluation.tool_loop_harness import make_harness
from work_management_ai.model_gateway.mock import MockModelGateway
from work_management_ai.runtime.contracts import AgentId, ContextReference
from work_management_ai.runtime.session_history import PriorTurn
from work_management_ai.runtime.tool_loop_contracts import RunScope, ToolLoopLimits, ToolLoopUsage
from work_management_ai.tools.delegation.contracts import WorkAnswerRequest

DESCRIPTIONS = {
    "Kiểm thử giao dịch QR đầu cuối": "30 giao dịch sandbox, không thu tiền hai lần.",
    "Xuất bảng đối soát theo ngày": "Khớp nhật ký sandbox từng cửa hàng.",
}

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


async def run_checkout(
    case: int,
    version: str,
    *,
    all_ready: bool = False,
    finals: tuple[object, ...] = (),
    work_request: WorkAnswerRequest | None = None,
    bind_score_fingerprints: bool = False,
) -> tuple[
    CheckoutTurn,
    MockModelGateway,
    list[tuple[ContextReference, ...]],
    PublishedResponse,
    ToolLoopUsage,
]:
    turn = CheckoutTurn({5: "scores", 8: "board24"}.get(case, "work"))
    turn.work = turn.work.model_copy(
        update={"local_date": NOW.astimezone(ZoneInfo("Asia/Ho_Chi_Minh")).date()}
    )
    for row in turn.work.evidence:
        title = row.fields.get("title")
        if row.resource_type == "TASK" and isinstance(title, str) and title in DESCRIPTIONS:
            row.fields["description"] = DESCRIPTIONS[title]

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
    if bind_score_fingerprints:
        # Match the fingerprint issued by CheckoutTurn.delegate. Earlier fixture
        # baselines use version-only IDs that cannot back verified score tables.
        bound = tuple(
            row.model_copy(update={"evidence_id": f"RISK_CONTEXT:{row.resource_id}:{'b' * 64}"})
            if row.resource_type == "RISK_CONTEXT"
            else row
            for row in turn.work.evidence
        )
        turn.work = turn.work.model_copy(update={"evidence": bound})
    scripted = turn.responses()
    if work_request is not None:
        scripted[1]["tool_call"]["arguments"]["work_request"] = work_request.model_dump(mode="json")
    responses: tuple[object, ...] = scripted
    if finals:
        responses = (*responses[:-1], *finals)
    orch, value, scope, lease, gateway, store, *_ = make_harness(
        responses=responses[1:] if case == 7 else responses,
        message=QUESTIONS[case],
        # A fresh in-memory store per run permits stable IDs for paired prompt measurements.
        scope=RunScope(
            organization_id=UUID(int=1),
            membership_id=UUID(int=2),
            conversation_id=UUID(int=3),
            turn_id=UUID(int=4),
            orchestration_run_id=UUID(int=5),
        ),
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
        earlier = scope.model_copy(
            update={"turn_id": UUID(int=6), "orchestration_run_id": UUID(int=7)}
        )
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
    assert isinstance(result, PublishedResponse)
    gateway.assert_complete()
    return turn, gateway, offers, result, (await orch.budget.remaining(scope)).usage
