"""Native Retrieve from original turn through verified publication and replay."""

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
from typing import cast
from uuid import UUID, uuid4

import pytest
from pydantic import BaseModel

from work_management_ai.agents.retrieve.budget import ModelReservation, RetrievalCheckpoint
from work_management_ai.agents.retrieve.contracts import (
    GroundedClaim,
    GroundedSummary,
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
