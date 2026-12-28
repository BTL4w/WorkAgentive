"""Scope declared at delegation must survive the journal and constrain score review."""

import json
from typing import Any

import pytest
from fixtures.checkout_t9 import run_checkout
from pydantic import ValidationError

from work_management_ai.agents.orchestrator.prompts.conversation_v1 import (
    FOCUSED_PROMPT_VERSION,
    SCORE_PROMPT_VERSION,
)
from work_management_ai.agents.orchestrator.tool_loop_contracts import ModelFinalResponse
from work_management_ai.agents.orchestrator.work_review import (
    RequestedScoreReview,
    WorkAnswerReview,
    WorkReview,
    WorkScoreReview,
)
from work_management_ai.model_gateway.tool_contracts import ToolCall, ToolItem
from work_management_ai.runtime.contracts import JsonValue, TextResponseBlock
from work_management_ai.tools.delegation.contracts import DelegateAgentInputV2, WorkAnswerRequest


def _request(**changes: bool) -> WorkAnswerRequest:
    return WorkAnswerRequest.model_validate(
        {
            "assignment_status": True,
            "risk_scores": True,
            "delay_cause": False,
            "finish_date": True,
            "dependency_paths": False,
            "user_assumptions": False,
            "other_requested": False,
            **changes,
        }
    )


def _sections() -> dict[str, Any]:
    return dict(
        score_section=dict(first_line=3, last_line=3),
        forecast_section=dict(first_line=5, last_line=5),
        corrections=[],
    )


@pytest.mark.parametrize(
    "change",
    [{"finish_date": "false"}, {"risk_scores": 1}, {"organization_id": "other"}, {"role": "ADMIN"}],
)
def test_request_rejects_coercion_and_authority_fields(change: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        WorkAnswerRequest.model_validate({**_request().model_dump(), **change})


def test_scope_is_work_only_and_null_preserves_existing_arguments() -> None:
    args = dict(agent_id="risk", objective="Explain", expected_result="Evidence")
    previous = DelegateAgentInputV2.model_validate(args)
    empty = DelegateAgentInputV2.model_validate({**args, "work_request": None})
    assert previous.model_dump_json() == empty.model_dump_json()
    assert "work_request" not in empty.model_dump()
    with pytest.raises(ValidationError, match="WORK_REQUEST_TARGET_INVALID"):
        DelegateAgentInputV2.model_validate({**args, "work_request": _request()})
    with pytest.raises(ValidationError):
        WorkAnswerRequest.model_validate({"risk_scores": True})


@pytest.mark.asyncio
async def test_request_reaches_review_from_the_work_call_without_an_extra_model_step() -> None:
    request = _request()
    draft = "Đã giao đủ.\n\nĐiểm\n\nChắc chắn xong ngày mai. Đường đi vòng qua đối soát."
    _, gateway, _, result, usage = await run_checkout(
        5,
        SCORE_PROMPT_VERSION,
        work_request=request,
        bind_score_fingerprints=True,
        finals=({"final": draft}, {"final": _sections()}),
    )
    delegation, synthesis, review = gateway.step_requests[-3:]
    schema = next(t for t in delegation.tools if t.reference == "delegate_agent@2")
    properties = schema.parameters["properties"]
    assert isinstance(properties, dict) and "work_request" in properties
    call = next(i.call for i in synthesis.items if i.call and i.call.name == "delegate_agent")
    assert call.arguments["work_request"] == request.model_dump()
    assert review.response_schema is RequestedScoreReview and not review.tools
    assert isinstance(review.items[-1].content, str)
    payload = json.loads(review.items[-1].content)
    assert payload["work_request"] == request.model_dump()
    source = next(
        i
        for i in synthesis.items
        if i.kind == "tool_result"
        and isinstance(i.content, dict)
        and i.content.get("agent_id") == "work_intelligence"
    )
    work = payload["observations"][source.call_id]
    assert "completion_dates" not in work["work_coverage"]
    assert "NOT_CHECKED_DUE_DATES_ONLY" in str(source.content)
    assert "completion_date_status" not in str(source.content)
    tasks = 0
    for row in work["typed_output"]["evidence"]:
        fields = row["fields"]
        if row["resource_type"] == "TASK":
            tasks += 1
            assert fields["completion_date_status"] == "UNCHECKED"
            assert (
                list(fields).index("completion_date_status") == list(fields).index("due_date") + 1
            )
        else:
            assert "completion_date_status" not in fields
    assert tasks == 10
    assert "forecast_limits" not in payload
    limit = payload["forecast_limit"]
    assert "ngày hoàn thành" in limit and "chắc chắn làm" not in limit
    assert isinstance(result.output.blocks[0], TextResponseBlock)
    assert result.output.blocks[0].text == f"Đã giao đủ.\n\n{payload['verified_table']}\n\n{limit}"
    assert usage.root_model_requests == 4
    assert len(gateway.step_requests) == 4


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "flag", ["dependency_paths", "user_assumptions", "other_requested", "none"]
)
async def test_selected_lines_cannot_erase_protected_requests(flag: str) -> None:
    request = _request(**({flag: True} if flag != "none" else {"finish_date": False}))
    answer = "Giả định ngày 30/12. Đường A → B → C."
    _, gateway, _, result, _ = await run_checkout(
        5,
        SCORE_PROMPT_VERSION,
        work_request=request,
        bind_score_fingerprints=True,
        finals=({"final": "Giao đủ.\n\nĐiểm\n\n" + answer}, {"final": _sections()}),
    )
    data = gateway.step_requests[-1].items[-1].content
    assert isinstance(data, str)
    payload = json.loads(data)
    assert "forecast_limit" not in payload
    assert isinstance(result.output.blocks[0], TextResponseBlock)
    assert result.output.blocks[0].text == f"Giao đủ.\n\n{payload['verified_table']}\n\n{answer}"


@pytest.mark.asyncio
async def test_scores_are_not_added_for_an_unrelated_question() -> None:
    _, gateway, _, result, _ = await run_checkout(
        7,
        SCORE_PROMPT_VERSION,
        work_request=_request(risk_scores=False, dependency_paths=True),
        finals=({"final": "Route A → B"}, {"final": {"corrections": []}}),
    )
    review = gateway.step_requests[-1]
    assert review.response_schema is WorkAnswerReview
    data = review.items[-1].content
    assert isinstance(data, str)
    assert "verified_table" not in json.loads(data)
    assert isinstance(result.output.blocks[0], TextResponseBlock)
    assert result.output.blocks[0].text == "Route A → B"


@pytest.mark.asyncio
async def test_previous_prompt_does_not_offer_request_metadata() -> None:
    _, gateway, *_ = await run_checkout(
        5, FOCUSED_PROMPT_VERSION, finals=({"final": "Draft"}, {"final": {"corrections": []}})
    )
    schema = next(t for t in gateway.step_requests[1].tools if t.reference == "delegate_agent@2")
    assert "work_request" not in json.dumps(schema.parameters)
    assert schema.input_contract is not None
    with pytest.raises(ValidationError):
        schema.input_contract.model_validate(
            dict(
                agent_id="work_intelligence",
                objective="Read",
                expected_result="Evidence",
                work_request=_request().model_dump(),
            )
        )


@pytest.mark.asyncio
async def test_request_is_bound_to_a_completed_call_and_cannot_be_taken_from_the_result() -> None:
    turn, gateway, _, _, _ = await run_checkout(
        5,
        SCORE_PROMPT_VERSION,
        bind_score_fingerprints=True,
        finals=({"final": "Draft"}, {"final": {"corrections": [], "score_section": None}}),
    )
    synthesis = gateway.step_requests[-2]
    result = next(
        i
        for i in synthesis.items
        if i.kind == "tool_result"
        and isinstance(i.content, dict)
        and i.content.get("agent_id") == "work_intelligence"
    )
    assert isinstance(result.content, dict) and result.call_id
    data: dict[str, JsonValue] = {**result.content, "work_request": _request().model_dump()}
    forged = ToolItem(kind="tool_result", content=data, call_id=result.call_id)
    draft = ModelFinalResponse.from_markdown("Draft")
    call = ToolCall(
        name="delegate_agent",
        call_id="unrelated",
        arguments={"agent_id": "work_intelligence", "work_request": _request().model_dump()},
    )
    review = WorkReview.prepare(
        draft, (ToolItem(kind="tool_call", call=call), forged), score_refs=tuple(turn.allowed)
    )
    assert review and review.request is None and review.schema is WorkScoreReview
    assert gateway.step_requests[-1].response_schema is WorkScoreReview


@pytest.mark.asyncio
async def test_scope_cannot_enable_replacement_with_unverified_scores() -> None:
    _, gateway, _, _, _ = await run_checkout(
        5,
        SCORE_PROMPT_VERSION,
        work_request=_request(),
        finals=({"final": "Draft"}, {"final": {"corrections": []}}),
    )
    review = gateway.step_requests[-1]
    assert review.response_schema is WorkAnswerReview
    assert isinstance(review.items[-1].content, str)
    payload = json.loads(review.items[-1].content)
    assert "forecast_limit" not in payload and "verified_table" not in payload


@pytest.mark.asyncio
async def test_same_draft_keeps_the_route_only_when_requested() -> None:
    """H10 bypass trial 3. Isolate the runtime with the same proposed line ranges."""
    route = "Đường đi vòng qua đối soát."
    draft = f"Đã giao đủ.\n\nĐiểm\n\nChưa rõ ngày xong. {route}"
    previous = _sections()
    previous["forecast_section"].update(scope="MIXED", topic="BOTH")
    outputs: list[str] = []
    for request in (None, _request(delay_cause=True), _request(dependency_paths=True)):
        _, _, _, result, usage = await run_checkout(
            5,
            SCORE_PROMPT_VERSION,
            work_request=request,
            bind_score_fingerprints=True,
            finals=({"final": draft}, {"final": previous if request is None else _sections()}),
        )
        assert usage.root_model_requests == 4
        block = result.output.blocks[0]
        assert isinstance(block, TextResponseBlock)
        outputs.append(block.text)
    old, records, explicit = outputs
    assert route in old and route not in records
    assert "chắc chắn làm" in records and "ngày hoàn thành" in records
    assert records.startswith("Đã giao đủ.") and old == explicit


@pytest.mark.asyncio
async def test_forecast_range_cannot_consume_the_only_assignment_answer() -> None:
    answer = "All tasks assigned. The finish date is uncertain."
    decision = dict(
        score_section=dict(first_line=1, last_line=1),
        forecast_section=dict(first_line=3, last_line=3),
        corrections=[],
    )
    _, _, _, result, _ = await run_checkout(
        5,
        SCORE_PROMPT_VERSION,
        bind_score_fingerprints=True,
        work_request=_request(),
        finals=({"final": "Scores\n\n" + answer}, {"final": decision}),
    )
    block = result.output.blocks[0]
    assert isinstance(block, TextResponseBlock)
    assert block.text.startswith("|") and block.text.endswith(answer)


def test_inline_dates_preserve_partial_coverage_and_call_boundaries() -> None:
    partial: dict[str, JsonValue] = {
        "agent_id": "work_intelligence",
        "work_coverage": {"completion_dates": "NOT_CHECKED_DUE_DATES_ONLY", "scope": "PARTIAL"},
        "typed_output": {
            "evidence": [
                {"resource_type": "TASK", "fields": {"due_date": None}},
                {"resource_type": "TASK", "same_fields_as_call": "earlier"},
            ]
        },
    }
    review = WorkReview(
        ModelFinalResponse.from_markdown("Draft"),
        {
            "partial": partial,
            "earlier": {**partial, "work_coverage": {}},
            "risk": {**partial, "agent_id": "risk"},
        },
    )
    legacy = review.items("Progress?")
    raw = review.items("Progress?", inline_dates=True)[-1].content
    assert isinstance(raw, str)
    observations = json.loads(raw)["observations"]
    rows = observations["partial"]["typed_output"]["evidence"]
    assert rows[0]["fields"].pop("completion_date_status") == "UNCHECKED"
    assert observations == review.observations
    assert review.items("Progress?") == legacy


@pytest.mark.parametrize("field", ["completion_date", "completion_date_status"])
def test_inline_dates_reject_contradictory_task_evidence(field: str) -> None:
    from work_management_ai.agents.orchestrator.work_review import CompletionCoverageConflict

    review = WorkReview(
        ModelFinalResponse.from_markdown("Draft"),
        {
            "work": {
                "agent_id": "work_intelligence",
                "work_coverage": {"completion_dates": "NOT_CHECKED_DUE_DATES_ONLY"},
                "typed_output": {
                    "evidence": [
                        {"resource_type": "TASK", "fields": {field: "2026-12-28"}},
                    ]
                },
            },
        },
    )
    with pytest.raises(CompletionCoverageConflict):
        review.items("Progress?", inline_dates=True)
