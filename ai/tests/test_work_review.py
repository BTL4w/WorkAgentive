"""Exercise Work answer checks with scripted decisions, without a provider."""

import json
from typing import Any

import pytest
from fixtures.checkout_history import CheckoutTurn
from pydantic import SecretStr

from work_management_ai.agents.orchestrator.prompts.conversation_v1 import (
    CONCISE_PROMPT_VERSION,
    FOCUSED_PROMPT_VERSION,
    REVIEW_PROMPT_VERSION,
)
from work_management_ai.agents.orchestrator.tool_loop_contracts import (
    ModelFinalResponse,
    PublishedResponse,
)
from work_management_ai.agents.orchestrator.work_review import WorkAnswerReview, WorkReview
from work_management_ai.evaluation.tool_loop_harness import AllowContextAccess, make_harness
from work_management_ai.model_gateway.answer_text import DSML_MARKER
from work_management_ai.model_gateway.chat_completions_tools import ChatCompletionsToolGateway
from work_management_ai.model_gateway.contracts import ModelUsage, ReasoningEffort
from work_management_ai.model_gateway.deepseek_counter import MODEL_1214
from work_management_ai.model_gateway.errors import ModelInvalidOutputError, ModelTimeoutError
from work_management_ai.model_gateway.tool_contracts import ToolItem
from work_management_ai.runtime.contracts import AgentId, TextResponseBlock
from work_management_ai.runtime.session_history import HistoryLimits, RevalidatedContext
from work_management_ai.runtime.tool_loop_contracts import RunScope, ToolLoopLimits

WORK = "work".ljust(48, "0")


def _check(issue: str, quote: str, replacement: str, call_id: str = WORK) -> dict[str, str]:
    return dict(issue=issue, call_id=call_id, quote=quote, replacement=replacement)


def _harness(
    case: str,
    draft: str,
    *reviews: object,
    version: str = REVIEW_PROMPT_VERSION,
    requests: int = 8,
):
    turn = CheckoutTurn(case)
    return make_harness(
        responses=(*turn.responses()[:-1], {"final": draft}, *reviews),
        prompt_version=version,
        message=turn.message,
        backends=turn.backends,
        use_packaged_manifest=True,
        limits=ToolLoopLimits(root_model_requests=requests),
        specialists=(
            (AgentId.WORK_INTELLIGENCE, "Investigate work."),
            (AgentId.RISK, "Explain risk."),
        ),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("version", [REVIEW_PROMPT_VERSION, FOCUSED_PROMPT_VERSION])
@pytest.mark.parametrize(
    ("case", "issue", "claim", "correction"),
    [
        ("scores", "COVERAGE", "Chỉ 3 việc có điểm.", "Đã thấy 3 điểm, còn 7 việc chưa kiểm tra."),
        ("work", "PATH", "Mọi đường đều qua sandbox.", "Có 2/3 đường tới nghiệm thu qua sandbox."),
        ("board24", "STATUS", "Tất cả đều đang chờ.", "Callback đang được thực hiện."),
        ("board23", "CAUSE", "Ngân hàng làm cả dự án dừng.", "Các việc phía sau có nguy cơ trễ."),
        ("work", "UNSUPPORTED", "Cần cấu hình tồn kho.", ""),
    ],
)
async def test_review_corrects_only_the_bound_span(
    case: str, issue: str, claim: str, correction: str, version: str
) -> None:
    prefix = "## Sao Mai\n"
    draft = prefix + claim
    review = {"final": {"corrections": [_check(issue, claim, correction)]}}
    orch, value, scope, lease, gateway, store, *_ = _harness(case, draft, review, version=version)
    result = await orch.run_segment(value, scope=scope, checkpoint=None, lease=lease)
    assert isinstance(result, PublishedResponse) and result.output.stop_reason == "ANSWERED"
    block = result.output.blocks[0]
    assert isinstance(block, TextResponseBlock) and block.text == prefix + correction
    gateway.assert_complete()
    synth, check = gateway.step_requests[-2:]
    assert check.response_schema is WorkAnswerReview and check.text_to_final is None
    assert not check.tools and not check.parallel_tool_calls
    assert len(check.items) == 2 and isinstance(check.items[1].content, str)
    data = json.loads(check.items[1].content)
    assert data["draft"] == draft and data["question"] == value.message
    sources = data["observations"]
    assert sources[WORK] == next(item.content for item in synth.items if item.call_id == WORK)
    assert {item["agent_id"] for item in sources.values()} == (
        {"work_intelligence", "risk"} if case.startswith("board") else {"work_intelligence"}
    )
    coverage = sources[WORK]["work_coverage"]
    if case == "scores":
        assert coverage["visible_task_risk"]["unchecked"] == 7
    else:
        assert coverage["blocker_exposure"]["groups"][0]["task_status"] == "IN_PROGRESS"
    completed = [r for r in store.records if r.kind == "turn.completed"]
    assert len(completed) == 1 and completed[0].payload_ref
    stored = await store.get_payload(scope, completed[0].payload_ref)
    assert isinstance(stored, dict) and stored["text"] == (prefix + correction).strip()
    assert claim not in json.dumps(stored, ensure_ascii=False)
    # Compile the native schema through the production transport without dispatch.
    transport = ChatCompletionsToolGateway(
        model_name="fixture", api_key=SecretStr("test"), provider="openrouter"
    )
    assert transport.input_payload(check)["tools"]


@pytest.mark.asyncio
@pytest.mark.parametrize("effort", [None, "off", "minimal", "low"])
async def test_review_reasoning_is_independent_of_native_tool_calls(
    effort: ReasoningEffort | None,
) -> None:
    orch, value, scope, lease, gateway, *_ = _harness(
        "scores", "Chưa kiểm tra đủ điểm.", {"final": {"corrections": []}}
    )
    await orch.run_segment(value, scope=scope, checkpoint=None, lease=lease)
    gateway.assert_complete()
    synth, review = gateway.step_requests[-2:]
    assert synth.model_policy == "native_tool_calling"
    assert review.model_policy == "work_answer_review"
    assert review.max_output_tokens == synth.max_output_tokens
    policies: dict[str, ReasoningEffort] = {"native_tool_calling": "low"}
    if effort is not None:
        policies["work_answer_review"] = effort
    transport = ChatCompletionsToolGateway(
        model_name=MODEL_1214,
        api_key=SecretStr("test"),
        provider="openrouter",
        openrouter_reasoning_by_policy=policies,
    )
    assert transport.openrouter_payload(synth)["reasoning"] == {"effort": "low", "exclude": True}
    assert transport.openrouter_payload(review)["reasoning"] == (
        {"enabled": False} if effort in (None, "off") else {"effort": effort, "exclude": True}
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "version", [CONCISE_PROMPT_VERSION, REVIEW_PROMPT_VERSION, FOCUSED_PROMPT_VERSION]
)
async def test_approved_answer_stays_intact_with_one_request_per_review(version: str) -> None:
    draft = "Chưa đủ căn cứ kết luận các việc khác đã dừng."
    reviews: tuple[object, ...] = (
        ({"final": {"corrections": []}},) if version != CONCISE_PROMPT_VERSION else ()
    )
    orch, value, scope, lease, gateway, *_ = _harness("work", draft, *reviews, version=version)
    result = await orch.run_segment(value, scope=scope, checkpoint=None, lease=lease)
    assert isinstance(result, PublishedResponse)
    assert result.output.blocks == (TextResponseBlock(text=draft),)
    assert len(gateway.step_requests) == 3 + len(reviews)
    usage = (await orch.budget.remaining(scope)).usage
    assert usage.root_model_requests == usage.total_model_requests == 3 + len(reviews)
    assert usage.total_tool_calls == 2 and usage.handoffs == 1
    gateway.assert_complete()


@pytest.mark.asyncio
@pytest.mark.parametrize("version", [REVIEW_PROMPT_VERSION, FOCUSED_PROMPT_VERSION])
@pytest.mark.parametrize(
    "decision",
    [
        {"final": {"corrections": [_check("STATUS", "A", "B", "other")]}},
        {"final": {"corrections": [_check("STATUS", "other", "B")]}},
        {"final": {"corrections": [_check("STATUS", "A", "")]}},
        {"final": {"corrections": [_check("UNKNOWN", "A", "B")]}},
        {"tool_call": {"name": "delegate_agent", "arguments": {}, "call_id": "unexpected"}},
        {"final": {"corrections": [_check("CAUSE", "A", DSML_MARKER + "tool_calls>")]}},
        ModelTimeoutError("timeout"),
    ],
)
async def test_failed_review_never_publishes_the_draft_or_repeats_a_tool(
    decision: object, version: str
) -> None:
    orch, value, scope, lease, gateway, store, *_ = _harness("work", "A", decision, version=version)
    result = await orch.run_segment(value, scope=scope, checkpoint=None, lease=lease)
    assert isinstance(result, PublishedResponse) and result.output.blocks[0].kind == "safe_error"
    assert all(record.kind != "turn.completed" for record in store.records)
    assert len(gateway.step_requests) == 4
    gateway.assert_complete()


@pytest.mark.asyncio
async def test_truncated_review_charges_tokens_without_retry_or_publication() -> None:
    error = ModelInvalidOutputError(
        "length", usage=ModelUsage(input_tokens=10694, output_tokens=8192)
    )
    orch, value, scope, lease, gateway, store, *_ = _harness("scores", "Draft", error)
    result = await orch.run_segment(value, scope=scope, checkpoint=None, lease=lease)
    assert isinstance(result, PublishedResponse)
    assert result.output.stop_reason == "MODEL_INVALID_OUTPUT"
    assert result.output.blocks[0].kind == "safe_error"
    assert all(record.kind != "turn.completed" for record in store.records)
    usage = (await orch.budget.remaining(scope)).usage
    assert usage.output_tokens == 8192
    assert usage.root_model_requests == len(gateway.step_requests) == 4
    gateway.assert_complete()


@pytest.mark.asyncio
@pytest.mark.parametrize("version", [REVIEW_PROMPT_VERSION, FOCUSED_PROMPT_VERSION])
async def test_no_remaining_review_request_does_not_publish_unchecked_markdown(
    version: str,
) -> None:
    orch, value, scope, lease, gateway, store, *_ = _harness(
        "work", "A", requests=3, version=version
    )
    result = await orch.run_segment(value, scope=scope, checkpoint=None, lease=lease)
    assert isinstance(result, PublishedResponse) and result.output.stop_reason == "BUDGET_EXHAUSTED"
    assert all(record.kind != "turn.completed" for record in store.records)
    assert len(gateway.step_requests) == 3
    gateway.assert_complete()


@pytest.mark.asyncio
@pytest.mark.parametrize("version", [REVIEW_PROMPT_VERSION, FOCUSED_PROMPT_VERSION])
async def test_recheck_access_after_review(version: str) -> None:
    orch, value, scope, lease, gateway, store, *_ = _harness(
        "work", "A", {"final": {"corrections": []}}, version=version
    )

    class Revoked(AllowContextAccess):
        async def revalidate(self, scope: RunScope, refs: tuple[Any, ...]) -> RevalidatedContext:
            if len(gateway.step_requests) == 4:
                return RevalidatedContext(allowed=False, references=refs, fresh=True)
            return await super().revalidate(scope, refs)

    orch.access = Revoked()
    result = await orch.run_segment(value, scope=scope, checkpoint=None, lease=lease)
    assert isinstance(result, PublishedResponse) and result.output.stop_reason == "CONTEXT_REVOKED"
    assert all(record.kind != "turn.completed" for record in store.records)
    gateway.assert_complete()


def test_edits_use_original_offsets_and_reject_ambiguous_or_overlapping_quotes() -> None:
    review = WorkReview(ModelFinalResponse.from_markdown("A BC B"), {WORK: {}})

    def apply(*edits: dict[str, str]) -> str | None:
        return review.apply(WorkAnswerReview.model_validate({"corrections": edits})).blocks[0].text

    assert apply(_check("PATH", "A", "BC"), _check("CAUSE", "BC", "D")) == "BC D B"
    with pytest.raises(ValueError, match="UNBOUND"):
        apply(_check("STATUS", "B", "D"))
    with pytest.raises(ValueError, match="OVERLAPPING"):
        apply(_check("PATH", "BC", "D"), _check("CAUSE", "C", "A"))


def test_single_task_and_non_work_history_do_not_trigger_review() -> None:
    draft = ModelFinalResponse.from_markdown("A")
    assert WorkReview.prepare(draft, ()) is None
    item = ToolItem(
        kind="tool_result",
        call_id=WORK,
        content={
            "agent_id": "work_intelligence",
            "status": "COMPLETED",
            "work_coverage": {"returned_by_type": {"TASK": 1}},
        },
    )
    assert WorkReview.prepare(draft, (item,)) is None


@pytest.mark.asyncio
async def test_oversize_review_never_silently_drops_evidence_or_the_draft() -> None:
    orch, value, scope, lease, gateway, store, *_ = _harness("work", "ộ" * 9000)
    orch.history_limits = HistoryLimits(max_bytes=27000)
    result = await orch.run_segment(value, scope=scope, checkpoint=None, lease=lease)
    assert isinstance(result, PublishedResponse) and result.output.stop_reason == "HISTORY_LIMIT"
    assert all(record.kind != "turn.completed" for record in store.records)
    assert len(gateway.step_requests) == 3
    gateway.assert_complete()


@pytest.mark.asyncio
@pytest.mark.parametrize("version", [REVIEW_PROMPT_VERSION, FOCUSED_PROMPT_VERSION])
async def test_direct_answer_uses_no_review(version: str) -> None:
    orch, value, scope, lease, gateway, *_ = make_harness(
        responses=({"final": "Xin chào!"},), prompt_version=version
    )
    result = await orch.run_segment(value, scope=scope, checkpoint=None, lease=lease)
    assert isinstance(result, PublishedResponse) and result.output.stop_reason == "ANSWERED"
    assert len(gateway.step_requests) == 1
    gateway.assert_complete()
