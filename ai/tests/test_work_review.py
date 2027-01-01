"""Exercise Work answer checks with scripted decisions, without a provider."""

import asyncio
import json
import logging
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
from work_management_ai.agents.orchestrator.work_review import (
    ReviewEditError,
    WorkAnswerReview,
    WorkReview,
)
from work_management_ai.evaluation.tool_loop_harness import (
    AllowContextAccess,
    InMemoryBudget,
    make_harness,
)
from work_management_ai.model_gateway.answer_text import DSML_MARKER
from work_management_ai.model_gateway.chat_completions_tools import ChatCompletionsToolGateway
from work_management_ai.model_gateway.contracts import ModelUsage, ReasoningEffort
from work_management_ai.model_gateway.deepseek_counter import MODEL_1214
from work_management_ai.model_gateway.errors import ModelInvalidOutputError, ModelTimeoutError
from work_management_ai.model_gateway.tool_contracts import ToolItem
from work_management_ai.runtime.contracts import AgentId, TextResponseBlock
from work_management_ai.runtime.request_budget import RequestBudget
from work_management_ai.runtime.run_budget import BudgetReceipt, UsageReservation
from work_management_ai.runtime.session_history import HistoryLimits, RevalidatedContext
from work_management_ai.runtime.tool_loop_contracts import RunLease, RunScope, ToolLoopLimits

WORK = "work".ljust(48, "0")


def _check(issue: str, quote: str, replacement: str, call_id: str = WORK) -> dict[str, str]:
    return dict(issue=issue, call_id=call_id, quote=quote, replacement=replacement)


def _harness(
    case: str,
    draft: object,
    *reviews: object,
    version: str = REVIEW_PROMPT_VERSION,
    requests: int = 8,
):
    turn = CheckoutTurn(case)
    return make_harness(
        responses=(
            *turn.responses()[:-1],
            {"final": draft} if isinstance(draft, str) else draft,
            *reviews,
        ),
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
    with pytest.raises(ReviewEditError, match="UNBOUND") as missing:
        apply(_check("STATUS", "private missing span", "D"))
    assert missing.value.reason == "quote" and "private" not in str(missing.value)
    with pytest.raises(ReviewEditError, match="UNBOUND") as ambiguous:
        apply(_check("STATUS", "B", "D"))
    assert ambiguous.value.reason == "ambiguous_quote"
    with pytest.raises(ReviewEditError, match="OVERLAPPING") as overlap:
        apply(_check("PATH", "BC", "D"), _check("CAUSE", "C", "A"))
    assert overlap.value.reason == "overlap"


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


@pytest.mark.asyncio
@pytest.mark.parametrize("version", ["orchestrator-tool-loop.v21", "orchestrator-tool-loop.v24"])
@pytest.mark.parametrize(
    "case",
    [
        "corrected",
        "twice",
        "disabled",
        "spent",
        "revoked",
        "unbound",
        "no_budget",
        "replay",
        "expired",
        "cancelled",
    ],
)
async def test_missing_final_call_only_repairs_the_bound_review(
    version: str, case: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="work_management_ai.agents.orchestrator.runner")
    failure = ModelInvalidOutputError(
        "private", reason="missing_final_call", usage=ModelUsage(35, 7)
    )
    draft: str | ModelInvalidOutputError = "Draft"
    decisions: list[object] = [failure]
    if case == "spent":
        draft = ModelInvalidOutputError("empty", schema_issues=(("text", "empty_visible_answer"),))
        decisions.insert(0, {"final": "Draft"})
    if case == "twice":
        decisions.append(failure)
    if case in ("corrected", "unbound"):
        edits = [_check("PATH", "Draft", "Checked", WORK if case == "corrected" else "other")]
        decisions.append({"final": {"score_section": None, "corrections": edits}})
    orch, value, scope, lease, gateway, store, *_ = _harness(
        "work", draft, *decisions, version=version, requests=4 if case == "no_budget" else 8
    )
    if case == "replay":

        class ReplayBudget(InMemoryBudget):
            async def reserve(
                self, scope: RunScope, reservation: UsageReservation, *, lease: RunLease
            ) -> BudgetReceipt:
                receipt = await super().reserve(scope, reservation, lease=lease)
                return receipt.model_copy(update={"replayed": reservation.kind == "INTERVAL"})

        orch.budget = ReplayBudget(orch.limits)
    if case == "disabled":
        orch.limits = orch.limits.model_copy(update={"repair_per_response": 0})
    if case in ("revoked", "expired", "cancelled"):
        clock = asyncio.get_running_loop()

        class Revoked(AllowContextAccess):
            async def revalidate(
                self, scope: RunScope, refs: tuple[Any, ...]
            ) -> RevalidatedContext:
                if len(gateway.step_requests) >= 4:
                    if case == "expired":
                        monkeypatch.setattr(clock, "time", lambda: 1e12)
                        return await super().revalidate(scope, refs)
                    if case == "cancelled":
                        raise asyncio.CancelledError
                    return RevalidatedContext(allowed=False, references=refs, fresh=True)
                return await super().revalidate(scope, refs)

        orch.access = Revoked()
    if case == "cancelled":
        with pytest.raises(asyncio.CancelledError):
            await orch.run_segment(value, scope=scope, checkpoint=None, lease=lease)
        assert len(gateway.step_requests) == 4
        assert not any(r.kind == "turn.completed" for r in store.records)
        return
    result = await orch.run_segment(value, scope=scope, checkpoint=None, lease=lease)
    assert isinstance(result, PublishedResponse)
    reviews = [r for r in gateway.step_requests if r.model_policy == "work_answer_review"]
    assert len(reviews) == (2 if case in ("corrected", "twice", "unbound") else 1)
    assert all(not r.tools and r.response_schema is reviews[0].response_schema for r in reviews)
    assert isinstance(orch.budget, InMemoryBudget)
    charges = [r for r in orch.budget.reservations if r.kind == "MODEL"]
    assert sum(r.repair_of is not None for r in charges) == len(reviews) - 1
    if len(reviews) == 2:
        assert charges[-1].repair_of == charges[-2].operation_id
        assert charges[-1].operation_id != charges[-2].operation_id
        assert reviews[1].items[:-1] == reviews[0].items
        assert "private" not in str(reviews[1].items[-1].content)
    if case == "corrected":
        assert result.output.blocks == (TextResponseBlock(text="Checked"),)
    else:
        assert result.output.blocks[0].kind == "safe_error"
        assert not any(r.kind == "turn.completed" for r in store.records)
    if case == "unbound":
        assert (
            f"Work review rejected run_id={scope.orchestration_run_id} reason=source" in caplog.text
        )
        assert "Draft" not in caplog.text and "private" not in caplog.text
    usage = (await orch.budget.remaining(scope)).usage
    assert usage.root_model_requests == len(gateway.step_requests)
    assert usage.total_tool_calls == 2 and usage.handoffs == 1
    gateway.assert_complete()


@pytest.mark.asyncio
@pytest.mark.parametrize("measured", [False, True])
async def test_second_empty_synthesis_stops_without_a_review(measured: bool) -> None:
    empty = ModelInvalidOutputError(
        "private", schema_issues=(("text", "empty_visible_answer"),), usage=ModelUsage(1000, 8000)
    )
    orch, value, scope, lease, gateway, store, *_ = _harness(
        "work", empty, empty, version="orchestrator-tool-loop.v24", requests=4
    )
    if measured:
        orch.request_budget = RequestBudget(orch.model_ref, 32000, 4000, 2000, lambda _: 1000)
    result = await orch.run_segment(value, scope=scope, checkpoint=None, lease=lease)
    assert isinstance(result, PublishedResponse)
    assert result.output.stop_reason == "MODEL_INVALID_OUTPUT"
    assert not any(r.kind == "turn.completed" for r in store.records)
    assert len(gateway.step_requests) == 4
    for req in gateway.step_requests[-2:]:
        assert not req.tools and req.model_policy != "work_answer_review"
        assert any(item.kind == "tool_result" for item in req.items)
    assert isinstance(orch.budget, InMemoryBudget)
    assert sum(u.output_tokens for u in orch.budget.model_usage.values()) >= 16000
    gateway.assert_complete()


@pytest.mark.asyncio
@pytest.mark.parametrize("version", ["orchestrator-tool-loop.v21", "orchestrator-tool-loop.v24"])
@pytest.mark.parametrize(
    "case", ["quote", "ambiguous_quote", "overlap", "source", "twice", "unchanged"]
)
async def test_review_span_repair_is_atomic_and_bound_to_original_sources(
    version: str, case: str
) -> None:
    draft = "A BC B"
    edits = [_check("STATUS", "A", "private replacement")]
    if case == "overlap":
        edits.append(_check("PATH", "A BC", "D"))
    elif case == "ambiguous_quote":
        edits.append(_check("PATH", "B", "D"))
    else:
        edits.append(_check("PATH", "private missing span", "D"))
    if case == "source":
        edits.append(_check("PATH", "BC", "D", "unknown"))
    rejected = {"final": {"score_section": None, "corrections": edits}}
    fixed = {"final": {"score_section": None, "corrections": [_check("PATH", "BC", "D")]}}
    decisions = [rejected]
    if case == "twice":
        decisions.append(rejected)
    elif case == "unchanged":
        decisions.append({"final": {"score_section": None, "corrections": []}})
    elif case != "source":
        decisions.append(fixed)
    orch, value, scope, lease, gateway, store, *_ = _harness(
        "work", draft, *decisions, version=version
    )
    result = await orch.run_segment(value, scope=scope, checkpoint=None, lease=lease)
    assert isinstance(result, PublishedResponse)
    reviews = [req for req in gateway.step_requests if req.model_policy == "work_answer_review"]
    assert len(reviews) == len(decisions)
    if len(reviews) == 2:
        original, retry = reviews
        assert (
            retry.items[:-1] == original.items and retry.response_schema is original.response_schema
        )
        assert not retry.tools and not retry.parallel_tool_calls
        assert retry.items[-1].role == "developer" and "private" not in str(retry.items)
        assert isinstance(orch.budget, InMemoryBudget)
        charges = [r for r in orch.budget.reservations if r.kind == "MODEL"]
        assert charges[-1].repair_of == charges[-2].operation_id
    if case in ("quote", "ambiguous_quote", "overlap"):
        assert result.output.blocks == (TextResponseBlock(text="A D B"),)
        assert sum(r.kind == "turn.completed" for r in store.records) == 1
    else:
        assert result.output.stop_reason == "MODEL_INVALID_OUTPUT"
        assert not any(r.kind == "turn.completed" for r in store.records)
    usage = (await orch.budget.remaining(scope)).usage
    assert usage.total_tool_calls == 2 and usage.handoffs == 1
    gateway.assert_complete()


@pytest.mark.asyncio
@pytest.mark.parametrize("empty", [True, False])
async def test_late_rejected_tool_does_not_instruct_synthesis_to_call_it_again(empty: bool) -> None:
    invalid = {
        "tool_call": {
            "name": "delegate_agent",
            "call_id": "rejected-argument-call",
            "arguments": {"invalid": "private-argument"},
        }
    }
    decisions: tuple[object, ...] = (
        (ModelInvalidOutputError("empty", schema_issues=(("text", "empty_visible_answer"),)),)
        if empty
        else ({"final": "Draft"}, {"final": {"score_section": None, "corrections": []}})
    )
    orch, value, scope, lease, gateway, store, *_ = _harness(
        "work", invalid, *decisions, version="orchestrator-tool-loop.v21", requests=5
    )
    result = await orch.run_segment(value, scope=scope, checkpoint=None, lease=lease)
    assert isinstance(result, PublishedResponse)
    rejected, repair = gateway.step_requests[2:4]
    assert rejected.tools and not repair.tools
    assert "rejected-argument-call" not in str(repair.items)
    assert "private-argument" not in str(repair.items)
    assert "correct the calls" not in str(repair.items[0].content)
    assert any(i.call_id == WORK and i.kind == "tool_result" for i in repair.items)
    assert repair.model_policy is None
    if empty:
        assert result.output.stop_reason == "MODEL_INVALID_OUTPUT"
        assert all(r.kind != "turn.completed" for r in store.records)
    else:
        assert result.output.stop_reason == "ANSWERED"
        assert gateway.step_requests[-1].model_policy == "work_answer_review"
    assert (await orch.budget.remaining(scope)).usage.total_tool_calls == 2
    gateway.assert_complete()


@pytest.mark.parametrize(
    "case", ["replay", "different", "fenced", "repeated_row", "no_rule", "bad_rule", "width"]
)
def test_review_only_removes_a_complete_replayed_markdown_table_body(case: str) -> None:
    header = "| Priority | Task |\n"
    rule = "|:---|---:|\n" if case != "no_rule" else "| 0 | Task |\n"
    if case == "bad_rule":
        rule = "|::---|---:|\n"
    if case == "width":
        header = "| Priority | Task | Owner |\n"
    row = "| 1 | QR |\n"
    body = rule + row + "| 2 | Export |\n"
    text = header + body + body + "End"
    if case == "different":
        text = header + body + body.replace("Export", "History") + "End"
    if case == "repeated_row":
        text = header + rule + row * 2 + "End"
    if case == "fenced":
        text = "```md\n" + text + "\n```"
    expected = header + body + "End" if case == "replay" else text
    work = ToolItem(
        kind="tool_result",
        call_id=WORK,
        content={
            "status": "COMPLETED",
            "agent_id": "work_intelligence",
            "work_coverage": {"returned_by_type": {"TASK": 2}},
        },
    )
    draft = ModelFinalResponse.from_markdown(text)
    review = WorkReview.prepare(draft, (work,))
    assert review is not None and review.draft.blocks[0].text == expected
    assert review.apply(WorkAnswerReview(corrections=())).blocks[0].text == expected
    if case == "replay":
        check = WorkAnswerReview.model_validate(
            {"corrections": [_check("PATH", "Export", "History")]}
        )
        assert review.apply(check).blocks[0].text == expected.replace("Export", "History")
    assert draft.blocks[0].text == text


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["fixed", "unchanged", "twice", "generic", "unbound"])
async def test_invalid_final_arguments_repair_only_the_review(case: str) -> None:
    failure = ModelInvalidOutputError(
        "private-argument",
        reason=None if case == "generic" else "final_arguments",
        schema_issues=(("corrections[0].issue", "literal_error"),),
        usage=ModelUsage(35, 7),
    )
    decisions: list[object] = [failure]
    if case != "generic":
        edits = [_check("PATH", "Draft", "Checked", "other" if case == "unbound" else WORK)]
        decisions.append(
            failure
            if case == "twice"
            else {
                "final": {
                    "score_section": None,
                    "corrections": [] if case == "unchanged" else edits,
                }
            }
        )
    orch, value, scope, lease, gateway, store, *_ = _harness(
        "work", "Draft", *decisions, version="orchestrator-tool-loop.v24"
    )
    result = await orch.run_segment(value, scope=scope, checkpoint=None, lease=lease)
    assert isinstance(result, PublishedResponse)
    reviews = [r for r in gateway.step_requests if r.model_policy == "work_answer_review"]
    assert len(reviews) == len(decisions)
    if len(reviews) == 2:
        first, retry = reviews
        assert not retry.tools and retry.items[:-1] == first.items
        assert retry.response_schema is first.response_schema
        assert "corrections[0].issue" in str(retry.items[-1].content)
        assert "private" not in str(retry.items)
        assert isinstance(orch.budget, InMemoryBudget)
        charges = [r for r in orch.budget.reservations if r.kind == "MODEL"]
        assert charges[-1].repair_of == charges[-2].operation_id
    if case == "fixed":
        assert result.output.blocks == (TextResponseBlock(text="Checked"),)
    else:
        assert result.output.blocks[0].kind == "safe_error"
        assert not any(r.kind == "turn.completed" for r in store.records)
    gateway.assert_complete()


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["duplicate", "conflict", "unbound"])
async def test_repeated_review_correction_must_agree_and_bind(case: str) -> None:
    decisions = [
        _check("STATUS", "Draft", "Checked"),
        _check(
            "PATH",
            "Draft",
            "Other" if case == "conflict" else "Checked",
            "unknown" if case == "unbound" else WORK,
        ),
    ]
    orch, value, scope, lease, gateway, *_ = _harness(
        "work",
        "Draft",
        {"final": {"score_section": None, "corrections": decisions}},
        version="orchestrator-tool-loop.v24",
    )
    orch.limits = orch.limits.model_copy(update={"repair_per_response": 0})
    result = await orch.run_segment(value, scope=scope, checkpoint=None, lease=lease)
    assert isinstance(result, PublishedResponse)
    if case == "duplicate":
        assert result.output.blocks == (TextResponseBlock(text="Checked"),)
    else:
        assert result.output.stop_reason == "MODEL_INVALID_OUTPUT"
    gateway.assert_complete()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["invalid_json", "schema", "quote"])
async def test_luna_native_review_repairs_json_without_reopening_tools(
    monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    import httpx
    from pydantic import BaseModel

    from work_management_ai.model_gateway.codex_proxy import LUNA
    from work_management_ai.model_gateway.tool_contracts import ToolModelRequest, ToolModelResponse

    orch, value, scope, lease, gateway, *_ = _harness(
        "work", "Draft", version="orchestrator-tool-loop.v24"
    )
    native = ChatCompletionsToolGateway(
        model_name=LUNA,
        provider="codex_proxy",
        api_key=SecretStr("test"),
    )
    calls: list[dict[str, Any]] = []

    async def respond(
        transport: httpx.AsyncHTTPTransport, request: httpx.Request
    ) -> httpx.Response:
        calls.append(json.loads(request.content))
        edit = _check("PATH", "Draft", "Checked")
        if len(calls) == 1:
            edit["quote" if failure == "quote" else "issue"] = "private-invalid"
        content = json.dumps({"score_section": None, "corrections": [edit]})
        if failure == "invalid_json" and len(calls) == 1:
            content = '{"private-invalid":'
        return httpx.Response(
            200,
            json={
                "id": "local",
                "object": "chat.completion",
                "model": LUNA,
                "created": 1,
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": content},
                    }
                ],
                "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
            },
        )

    generate = gateway.generate_step

    async def step[T: BaseModel](request: ToolModelRequest[T]) -> ToolModelResponse[T]:
        if request.model_policy == "work_answer_review":
            return await native.generate_step(request)
        return await generate(request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
    monkeypatch.setattr(gateway, "generate_step", step)
    result = await orch.run_segment(value, scope=scope, checkpoint=None, lease=lease)
    assert isinstance(result, PublishedResponse)
    assert result.output.blocks == (TextResponseBlock(text="Checked"),)
    first, retry = calls
    assert first["response_format"] == retry["response_format"]
    assert first["messages"] == retry["messages"][:-1]
    assert "private-invalid" not in str(retry) and not retry.get("tools")
    assert "final function" not in retry["messages"][-1]["content"]
    gateway.assert_complete()
