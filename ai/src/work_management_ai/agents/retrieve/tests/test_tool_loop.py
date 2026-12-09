"""Native Retrieve from original turn through verified publication and replay."""

import asyncio
import hashlib
from collections.abc import Callable
from datetime import UTC, datetime
from typing import cast
from uuid import UUID, uuid4

import pytest
from pydantic import BaseModel

from work_management_ai.agents.retrieve.budget import (
    ModelReservation,
    RetrievalBudget,
    RetrievalCheckpoint,
)
from work_management_ai.agents.retrieve.contracts import (
    GroundedClaim,
    GroundedSummary,
    RetrieveLimits,
    RetrieveOutput,
)
from work_management_ai.agents.retrieve.harness import RetrieveHarness
from work_management_ai.agents.retrieve.tests.fixtures import (
    Actors,
    Gateway,
    Tools,
    Usage,
    handoff,
    source,
)
from work_management_ai.model_gateway.tool_contracts import (
    ToolCall,
    ToolModelRequest,
    ToolModelResponse,
)
from work_management_ai.runtime.activation import ActivationContext
from work_management_ai.runtime.contracts import (
    AgentHandoffV2,
    DelegationBrief,
    JsonValue,
    ToolExecutionRequest,
    ToolExecutionResult,
)


class SourceTurn:
    async def read(self, handoff: AgentHandoffV2) -> str:
        return "Find public planning guidance."


class StepUsage(Usage):
    async def reserve_model_attempt(
        self,
        *,
        attempt_no: int,
        input_tokens: int,
        output_tokens: int,
        operation: str = "synthesis",
    ) -> ModelReservation:
        assert operation.startswith("step:")
        return ModelReservation(reservation_id=str(uuid4()), attempt_no=attempt_no)


class Native:
    def __init__(self, *steps: Callable[[ToolModelRequest[BaseModel]], object]):
        self.steps = iter(steps)
        self.requests: list[ToolModelRequest[BaseModel]] = []

    async def generate_step[T: BaseModel](
        self, request: ToolModelRequest[T]
    ) -> ToolModelResponse[T]:
        erased = cast(ToolModelRequest[BaseModel], request)
        self.requests.append(erased)
        result = next(self.steps)(erased)
        if isinstance(result, ToolCall):
            return ToolModelResponse[T](tool_calls=(result,), model_ref="test")
        return ToolModelResponse[T](
            final=request.response_schema.model_validate(result), model_ref="test"
        )


def search(call_id: str, query: str) -> ToolCall:
    return ToolCall(call_id=call_id, name="web__search", arguments={"query": query})


def goal() -> AgentHandoffV2:
    return AgentHandoffV2.model_validate(
        {
            **handoff().model_dump(
                exclude={"schema_version", "typed_input", "objective", "capability"}
            ),
            "target_agent_version": "1.2.0",
            "locale": "en",
            "timezone": "UTC",
            "source_turn_ref": uuid4(),
            "brief": DelegationBrief(objective="private brief", expected_result="public evidence"),
            "budget": {
                "max_model_attempts": 5,
                "max_input_tokens": 32000,
                "max_output_tokens": 6400,
                "max_iterations": 16,
                "max_tool_calls": 10,
                "timeout_seconds": 40,
            },
        }
    )


def harness(native: Native, tools: Tools, usage: Usage, request: AgentHandoffV2) -> RetrieveHarness:
    return RetrieveHarness(
        model_gateway=Gateway(()),
        native_gateway=native,
        tool_executor=tools,
        usage_port=usage,
        actor_resolver=Actors(request.actor),
        activation=ActivationContext(
            core_exit_verified=True, active_tracks=frozenset({"I3"}), provider_ready=True
        ),
        source_turns=SourceTurn(),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("remaining", [15, 24, 30, 60])
async def test_live_retrieval_reserves_time_to_publish_verified_sources(remaining: int) -> None:
    class ClockUsage(StepUsage):
        async def remaining_seconds(self, *, retrieval: bool = False) -> float:
            return float(8 if retrieval else 90 - self.elapsed)

    old = goal()
    request = old.model_copy(
        update={
            "target_agent_version": "1.3.0",
            "budget": old.budget.model_copy(update={"timeout_seconds": 90}),
        }
    )
    snippet = source("Review the public plan.")
    usage = ClockUsage()

    class SlowSearch(Tools):
        async def execute(self, request: ToolExecutionRequest) -> ToolExecutionResult:
            result = await super().execute(request)
            if request.tool_id == "web.search":
                usage.elapsed = 90 - remaining
            return result

    tools = SlowSearch(handoff(), (snippet,))
    tools.actor = request.actor

    def finish(step: ToolModelRequest[BaseModel]) -> object:
        if remaining == 60:
            assert step.tools
            usage.elapsed = 66
            return search("slow-follow-up", "public planning guidance")
        assert not step.tools
        assert step.timeout_seconds <= remaining - 24
        return {"decision": "EVIDENCE_ONLY", "answer_mode": "EVIDENCE_ONLY"}

    native = Native(lambda _: search("search", "public planning"), finish)
    result = await harness(native, tools, usage, request).run(request)
    assert RetrieveOutput.model_validate(result.typed_output).evidence == (snippet,)
    assert len(native.requests) == (1 if remaining <= 24 else 2)
    assert [item.tool_id for item in tools.calls] == ["web.search", "web.revalidate"]


@pytest.mark.asyncio
async def test_refines_search_and_selects_one_page_with_full_snapshot() -> None:
    request = goal()
    unrelated = source(url="https://example.org/unrelated")
    relevant = source(url="https://example.org/planning")
    page = source(
        "Review the public plan. " * 300, url=relevant.canonical_url, method="PAGE_CONTENT"
    )

    class RefineTools(Tools):
        async def execute(self, request: ToolExecutionRequest) -> ToolExecutionResult:
            if request.typed_input.get("query") == "planning":
                self.calls.append(request)
                return ToolExecutionResult(
                    status="FAILED", typed_output={}, safe_error_code="NOT_FOUND"
                )
            return await super().execute(request)

    def refine(step: ToolModelRequest[BaseModel]) -> ToolCall:
        assert any(
            isinstance(item.content, dict) and item.content.get("safe_code") == "NOT_FOUND"
            for item in step.items
        )
        return search("refined", "public planning guidelines")

    def choose(step: ToolModelRequest[BaseModel]) -> ToolCall:
        assert relevant.canonical_url in step.model_dump_json()
        assert unrelated.canonical_url in step.model_dump_json()
        return ToolCall(
            call_id="page", name="web__read_pages", arguments={"urls": [relevant.canonical_url]}
        )

    def finish(step: ToolModelRequest[BaseModel]) -> object:
        assert page.excerpt not in step.model_dump_json()
        assert str(page.evidence_id) in step.model_dump_json()
        return {
            "decision": "ANSWER",
            "summary": GroundedSummary(
                claims=(
                    GroundedClaim(text="Review the public plan.", evidence_ids=(page.evidence_id,)),
                ),
            ),
        }

    tools = RefineTools(handoff(), (unrelated, relevant), (page,))
    tools.actor = request.actor
    usage = StepUsage()
    native = Native(lambda _: search("broad", "planning"), refine, choose, finish)
    result = await harness(native, tools, usage, request).run(request)
    output = RetrieveOutput.model_validate(result.typed_output)
    assert result.agent_version == "1.2.0"
    assert output.summary is not None and result.verifier_results[0].passed
    assert page in output.evidence
    assert [call.tool_id for call in tools.calls] == [
        "web.search",
        "web.search",
        "web.read_pages",
        "web.revalidate",
    ]
    assert {tool.reference for tool in native.requests[0].tools} == {
        "web.search@1",
        "web.read_pages@1",
    }
    assert "private brief" not in native.requests[0].model_dump_json()
    assert usage.checkpoint and page.excerpt not in usage.checkpoint.model_dump_json()


@pytest.mark.asyncio
async def test_resume_after_tool_result_before_checkpoint_settles() -> None:
    request = goal()
    snapshot = source()

    class InterruptUsage(StepUsage):
        interrupt = True

        async def save_checkpoint(self, checkpoint: RetrievalCheckpoint) -> None:
            if self.interrupt and any(call.status == "SUCCEEDED" for call in checkpoint.tool_calls):
                self.interrupt = False
                raise asyncio.CancelledError
            await super().save_checkpoint(checkpoint)

    tools = Tools(handoff(), (snapshot,))
    tools.actor = request.actor
    usage = InterruptUsage()
    initial = Native(lambda _: search("saved", "public planning"))
    with pytest.raises(asyncio.CancelledError):
        await harness(initial, tools, usage, request).run(request)

    resumed = Native(
        lambda _: {
            "decision": "ANSWER",
            "summary": GroundedSummary(
                claims=(
                    GroundedClaim(
                        text="Review the public plan.", evidence_ids=(snapshot.evidence_id,)
                    ),
                ),
            ),
        }
    )
    output = RetrieveOutput.model_validate(
        (await harness(resumed, tools, usage, request).run(request)).typed_output
    )
    assert output.summary is not None
    assert len(tools.cache) == 1
    search_ids = [call.call_id for call in tools.calls if call.tool_id == "web.search"]
    assert len(search_ids) == 2 and search_ids[0] == search_ids[1]
    assert usage.checkpoint and usage.checkpoint.model_attempts == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "name, arguments, code",
    [
        ("web__search", {"query": 42}, "TOOL_ARGUMENTS_INVALID"),
        ("web__read_pages", {"urls": []}, "TOOL_ARGUMENTS_INVALID"),
        ("web__revalidate", {}, "UNKNOWN_TOOL"),
    ],
)
async def test_repairs_tool_schema_and_discards_repair_items(
    name: str,
    arguments: dict[str, JsonValue],
    code: str,
) -> None:
    request, snapshot = goal(), source()
    tools, usage = Tools(handoff(), (snapshot,)), StepUsage()
    tools.actor = request.actor

    def repair(step: ToolModelRequest[BaseModel]) -> ToolCall:
        assert code in step.model_dump_json()
        assert any(
            item.call and item.call.call_id == "invalid" and not item.call.arguments
            for item in step.items
        )
        return search("public", "public planning")

    def finish(step: ToolModelRequest[BaseModel]) -> object:
        assert code not in step.model_dump_json()
        return {"decision": "EVIDENCE_ONLY", "answer_mode": "EVIDENCE_ONLY"}

    native = Native(
        lambda _: ToolCall(call_id="invalid", name=name, arguments=arguments),
        repair,
        finish,
    )
    result = await harness(native, tools, usage, request).run(request)
    output = RetrieveOutput.model_validate(result.typed_output)
    assert output.outcome.value == "EVIDENCE_READY"
    assert [call.tool_id for call in tools.calls] == ["web.search", "web.revalidate"]


@pytest.mark.asyncio
@pytest.mark.parametrize("repair_succeeds", [False, True])
async def test_grounding_repair_or_verified_evidence_fallback(repair_succeeds: bool) -> None:
    request, snapshot = goal(), source()
    tools, usage = Tools(handoff(), (snapshot,)), StepUsage()
    tools.actor = request.actor

    def answer(evidence_id: UUID) -> object:
        return {
            "decision": "ANSWER",
            "summary": GroundedSummary(
                claims=(GroundedClaim(text="Review the public plan.", evidence_ids=(evidence_id,)),)
            ),
        }

    def repair(step: ToolModelRequest[BaseModel]) -> object:
        assert "CITATION_ID_INVALID" in step.model_dump_json()
        return answer(snapshot.evidence_id if repair_succeeds else uuid4())

    native = Native(
        lambda _: search("public", "public planning"), lambda _: answer(uuid4()), repair
    )
    output = RetrieveOutput.model_validate(
        (await harness(native, tools, usage, request).run(request)).typed_output
    )
    assert output.evidence == (snapshot,)
    assert [call.tool_id for call in tools.calls] == ["web.search", "web.revalidate"]
    if repair_succeeds:
        assert output.outcome.value == "ANSWER_READY"
        assert output.summary is not None
    else:
        assert output.outcome.value == "EVIDENCE_READY"
        assert output.summary is None
        assert "VERIFIED_EVIDENCE_ONLY" in output.limitations


@pytest.mark.asyncio
async def test_duplicate_normalized_query_keeps_evidence_when_model_budget_exhausts() -> None:
    request, snapshot = goal(), source()
    request = request.model_copy(
        update={"budget": request.budget.model_copy(update={"max_model_attempts": 3})}
    )
    tools, usage = Tools(handoff(), (snapshot,)), StepUsage()
    tools.actor = request.actor

    def final(step: ToolModelRequest[BaseModel]) -> object:
        assert "NO_PROGRESS" in step.model_dump_json()
        assert not step.tools
        return {
            "decision": "ANSWER",
            "summary": {"claims": [{"text": "Unverified claim.", "evidence_ids": [str(uuid4())]}]},
        }

    native = Native(
        lambda _: search("source", "public planning"),
        lambda _: search("duplicate", "Public   Planning"),
        final,
    )
    result = await harness(native, tools, usage, request).run(request)
    output = RetrieveOutput.model_validate(result.typed_output)
    assert result.model_attempts_used == 3
    assert output.outcome.value == "EVIDENCE_READY"
    assert output.evidence == (snapshot,) and output.summary is None
    assert "VERIFIED_EVIDENCE_ONLY" in output.limitations
    assert [call.tool_id for call in tools.calls] == ["web.search", "web.revalidate"]
    assert {step.model_policy for step in native.requests} == {"grounded_web_synthesis"}


@pytest.mark.asyncio
async def test_filtered_search_keeps_eligible_snippet_when_page_date_is_unknown() -> None:
    request = goal()
    snippet = source().model_copy(update={"published_at": datetime(2026, 2, 1, tzinfo=UTC)})
    page = source("Page publication date is unknown.", method="PAGE_CONTENT")
    tools, usage = Tools(handoff(), (snippet,), (page,)), StepUsage()
    tools.actor = request.actor

    def final(step: ToolModelRequest[BaseModel]) -> object:
        assert "SOURCE_FILTER_MISMATCH" in step.model_dump_json()
        return {"decision": "EVIDENCE_ONLY", "answer_mode": "EVIDENCE_ONLY"}

    native = Native(
        lambda _: ToolCall(
            call_id="search",
            name="web__search",
            arguments={
                "query": "public planning",
                "filters": {"published_after": "2026-01-01T00:00:00Z"},
            },
        ),
        lambda _: ToolCall(
            call_id="read",
            name="web__read_pages",
            arguments={"urls": [snippet.canonical_url]},
        ),
        final,
    )
    result = await harness(native, tools, usage, request).run(request)
    output = RetrieveOutput.model_validate(result.typed_output)
    assert output.evidence == (snippet,)
    assert "REQUIRED_FILTER_UNVERIFIED" in output.limitations


@pytest.mark.asyncio
@pytest.mark.parametrize("resume", [False, True])
async def test_page_passages_use_search_terms_and_preserve_original_quote_offsets(
    resume: bool,
) -> None:
    request = goal().model_copy(update={"locale": "vi"})
    snippet_text = "Tài liệu API công khai. " * 54 + "Điều khoản di chuyển ở cuối đoạn."
    snippet = source(snippet_text)
    quote = "The API v1 retirement date is 30 June 2027."
    introduction = ("Home\nMenu\nLinks\n" * 52) + "\n" + ("General documentation. " * 80)
    page = source(
        introduction + "\n\n" + quote + "\n\n" + ("More information. " * 40),
        method="PAGE_CONTENT",
    )

    class VietnameseSource:
        async def read(self, handoff: AgentHandoffV2) -> str:
            return "Khi nào dịch vụ hết hỗ trợ phiên bản trước?"

    class InterruptUsage(StepUsage):
        interrupt = resume

        async def save_checkpoint(self, checkpoint: RetrievalCheckpoint) -> None:
            if self.interrupt and any(
                call.tool_id == "web.read_pages" and call.status == "SUCCEEDED"
                for call in checkpoint.tool_calls
            ):
                self.interrupt = False
                raise asyncio.CancelledError
            await super().save_checkpoint(checkpoint)

    def read_page(step: ToolModelRequest[BaseModel]) -> ToolCall:
        observation = next(item.content for item in step.items if item.call_id == "search")
        assert isinstance(observation, dict)
        observed = observation["untrusted_data"]
        assert isinstance(observed, list) and isinstance(observed[0], dict)
        assert observed[0]["highlight"] == snippet_text
        return ToolCall(
            call_id="page",
            name="web__read_pages",
            arguments={"urls": [page.canonical_url]},
        )

    def finish(step: ToolModelRequest[BaseModel]) -> object:
        observation = next(item.content for item in step.items if item.call_id == "page")
        assert isinstance(observation, dict)
        observed = observation["untrusted_data"]
        assert isinstance(observed, list) and isinstance(observed[0], dict)
        passages = observed[0]["passages"]
        assert isinstance(passages, list)
        passage = next(
            item for item in passages if isinstance(item, dict) and quote in str(item["text"])
        )
        start, end, text = passage["start"], passage["end"], passage["text"]
        assert isinstance(start, int) and isinstance(end, int) and isinstance(text, str)
        assert start > 200 and page.excerpt[start:end] == text
        quote_start = start + text.index(quote)
        assert quote_start == len(introduction) + 2
        return {
            "decision": "ANSWER",
            "summary": {
                "claims": [
                    {
                        "text": "API v1 hết hỗ trợ ngày 30/06/2027.",
                        "evidence_ids": [str(page.evidence_id)],
                        "quote": {
                            "evidence_id": str(page.evidence_id),
                            "fingerprint": page.fingerprint,
                            "start": quote_start,
                            "end": quote_start + len(quote),
                            "text": quote,
                        },
                    }
                ],
            },
        }

    tools, usage = Tools(handoff(), (snippet,), (page,)), InterruptUsage()
    tools.actor = request.actor
    first = Native(lambda _: search("search", "API v1 retirement date"), read_page, finish)
    running = harness(first, tools, usage, request)
    running.source_turns = VietnameseSource()
    if resume:
        with pytest.raises(asyncio.CancelledError):
            await running.run(request)
        running = harness(Native(finish), tools, usage, request)
        running.source_turns = VietnameseSource()
    result = await running.run(request)
    output = RetrieveOutput.model_validate(result.typed_output)
    assert output.summary is not None
    assert result.verifier_results[0].passed
    assert output.evidence == (page,)
    assert usage.checkpoint and page.excerpt not in usage.checkpoint.model_dump_json()


@pytest.mark.asyncio
async def test_existing_checkpoint_replays_with_legacy_highlight() -> None:
    request = goal()
    snippet = source("An existing cached excerpt. " * 25)
    tools, usage = Tools(handoff(), (snippet,)), StepUsage()
    tools.actor = request.actor

    def finish(step: ToolModelRequest[BaseModel]) -> object:
        assert snippet.excerpt[:200] in step.model_dump_json()
        assert snippet.excerpt[:210] not in step.model_dump_json()
        assert "highlights start at 0" in step.model_dump_json()
        return {"decision": "EVIDENCE_ONLY", "answer_mode": "EVIDENCE_ONLY"}

    native = Native(lambda _: search("saved", "public planning"), finish)
    running = harness(native, tools, usage, request)
    manifest = running.goal_manifest
    assert manifest.retrieval_limits is not None
    budget = await RetrievalBudget.start(
        handoff=request,
        limits=RetrieveLimits.model_validate(
            {
                **manifest.runtime.model_dump(include=set(RetrieveLimits.model_fields)),
                **manifest.retrieval_limits.model_dump(),
            }
        ),
        usage_port=usage,
    )
    original = await SourceTurn().read(request)
    await budget.save(goal_message_hash=hashlib.sha256(original.encode()).hexdigest())
    result = await running.run(request)
    assert RetrieveOutput.model_validate(result.typed_output).evidence == (snippet,)
    assert usage.checkpoint and usage.checkpoint.observation_format is None


@pytest.mark.asyncio
async def test_oversized_snippet_supplies_relevant_text_and_keeps_page_reads_available() -> None:
    request = goal()
    snippet = source(
        "Navigation and archive links. " * 170 + "\n\nThe public planning deadline is 30 June."
    )
    page = source("The public planning deadline is 30 June.", method="PAGE_CONTENT")
    tools, usage = Tools(handoff(), (snippet,), (page,)), StepUsage()
    tools.actor = request.actor

    def read_page(step: ToolModelRequest[BaseModel]) -> ToolCall:
        observation = next(item.content for item in step.items if item.call_id == "long")
        assert isinstance(observation, dict)
        sources = observation["untrusted_data"]
        assert isinstance(sources, list) and isinstance(sources[0], dict)
        observed = sources[0]
        assert observed["url"] == snippet.canonical_url
        assert observed["content_omitted"] is True
        highlight = observed["highlight"]
        assert isinstance(highlight, str) and "deadline is 30 June" in highlight
        assert 0 < len(highlight.encode()) <= 1500
        assert "fallback_highlight" not in observed
        assert "web.read_pages@1" in {tool.reference for tool in step.tools}
        return ToolCall(
            call_id="read",
            name="web__read_pages",
            arguments={"urls": [page.canonical_url]},
        )

    native = Native(
        lambda _: search("long", "public planning deadline"),
        read_page,
        lambda _: {"decision": "EVIDENCE_ONLY", "answer_mode": "EVIDENCE_ONLY"},
    )
    result = await harness(native, tools, usage, request).run(request)
    assert RetrieveOutput.model_validate(result.typed_output).evidence == (page,)


@pytest.mark.asyncio
async def test_page_batch_still_delivers_passages_after_a_large_search() -> None:
    request = goal()
    snippets = tuple(
        source("A page about the public text of a plan. " * 22, url=f"https://example.org/{i}")
        for i in range(5)
    )
    pages = tuple(
        source(
            "Review policies and public details. " * 83,
            url=snippet.canonical_url,
            method="PAGE_CONTENT",
        )
        for snippet in snippets[:3]
    )
    tools, usage = Tools(handoff(), snippets, pages), StepUsage()
    tools.actor = request.actor

    def finish(step: ToolModelRequest[BaseModel]) -> object:
        observation = next(item.content for item in step.items if item.call_id == "read")
        assert isinstance(observation, dict)
        results = observation["untrusted_data"]
        assert isinstance(results, list)
        assert any(isinstance(item, dict) and item.get("passages") for item in results)
        return {"decision": "EVIDENCE_ONLY", "answer_mode": "EVIDENCE_ONLY"}

    native = Native(
        lambda _: search("search0", "Review public plan 0"),
        lambda _: ToolCall(
            call_id="read",
            name="web__read_pages",
            arguments={"urls": [page.canonical_url for page in pages]},
        ),
        finish,
    )
    result = await harness(native, tools, usage, request).run(request)
    output = RetrieveOutput.model_validate(result.typed_output)
    assert output.outcome.value == "EVIDENCE_READY"
    assert output.evidence[0].method == "PAGE_CONTENT"


@pytest.mark.asyncio
async def test_vietnamese_page_fits_three_passages_under_evidence_budget() -> None:
    request = goal().model_copy(update={"locale": "vi"})
    snippet = source("Thời hạn triển khai dự án.")
    paragraph = "Việc triển khai dự án cần được kiểm tra kỹ lưỡng trước thời hạn. "
    page = source(paragraph * 80, method="PAGE_CONTENT")
    tools, usage = Tools(handoff(), (snippet,), (page,)), StepUsage()
    tools.actor = request.actor

    def finish(step: ToolModelRequest[BaseModel]) -> object:
        observation = next(item.content for item in step.items if item.call_id == "read")
        assert isinstance(observation, dict)
        sources = observation["untrusted_data"]
        assert isinstance(sources, list) and isinstance(sources[0], dict)
        passages = sources[0]["passages"]
        assert isinstance(passages, list) and len(passages) == 3
        for passage in passages:
            assert isinstance(passage, dict)
            start, end, text = passage["start"], passage["end"], passage["text"]
            assert isinstance(start, int) and isinstance(end, int) and isinstance(text, str)
            assert text == page.excerpt[start:end] and len(text) <= 1000
        return {"decision": "EVIDENCE_ONLY", "answer_mode": "EVIDENCE_ONLY"}

    native = Native(
        lambda _: search("vietnamese", "thời hạn triển khai dự án"),
        lambda _: ToolCall(
            call_id="read",
            name="web__read_pages",
            arguments={"urls": [page.canonical_url]},
        ),
        finish,
    )
    result = await harness(native, tools, usage, request).run(request)
    assert RetrieveOutput.model_validate(result.typed_output).evidence == (page,)
