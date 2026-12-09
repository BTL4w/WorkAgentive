"""Retrieve 1.2 native loop hooks and snapshot-based checkpoint recovery."""

import asyncio
import hashlib
import json
import re
from collections import defaultdict
from itertools import groupby
from typing import Literal, Never, cast

from pydantic import TypeAdapter

from work_management_ai.agents.retrieve.budget import (
    ModelReservation,
    RetrievalBudget,
    SavedToolCall,
)
from work_management_ai.agents.retrieve.contracts import (
    PublicURL,
    RetrieveFinalResponse,
    RetrieveLimits,
    RetrieveOutcome,
    SourceBinding,
    SourceFilters,
    WebEvidence,
)
from work_management_ai.agents.retrieve.evidence import (
    EvidencePack,
    canonical_source_key,
    pack_web_evidence,
    source_matches_filters,
)
from work_management_ai.agents.retrieve.harness import (
    RetrieveHarness,
    RetrieveRun,
    safe_retrieval_code,
)
from work_management_ai.agents.retrieve.observation import evidence_within_budget, has_page_passages
from work_management_ai.agents.retrieve.passages import select_page_passages
from work_management_ai.agents.retrieve.prompts.system_v1 import (
    SYSTEM_V2,
    SYSTEM_V3,
    TOOL_LOOP_INVOCATION_KEY,
)
from work_management_ai.agents.retrieve.versions import RETRIEVE_LIVE_VERSION
from work_management_ai.model_gateway.contracts import ModelUsage
from work_management_ai.model_gateway.tool_contracts import (
    ToolCall,
    ToolItem,
    ToolModelRequest,
    ToolSchema,
)
from work_management_ai.runtime.contracts import AgentHandoffV2, AgentResult, JsonValue
from work_management_ai.runtime.manifests import (
    GoalDirectedAgentManifest,
    load_tool_manifest_resource,
)
from work_management_ai.runtime.policy_guard import AgentPolicyError
from work_management_ai.runtime.specialist_retrieval import specialist_loop_limits
from work_management_ai.runtime.specialist_tool_loop import (
    SpecialistLoopStop,
    SpecialistRepairRequired,
    SpecialistToolLoop,
    ToolObservation,
)
from work_management_ai.tools.web.contracts import (
    WebReadPagesInput,
    WebReadPagesOutput,
    WebSearchInput,
    WebSearchOutput,
)

_MODEL_TOOLS = {
    "web.search": ("search.yaml", WebSearchInput),
    "web.read_pages": ("read_pages.yaml", WebReadPagesInput),
}
_FINALIZATION_SECONDS = 24
_FOLLOWUP_READ_SECONDS = 14
_SOFT_REJECTIONS = frozenset(
    {
        "NOT_FOUND",
        "CACHE_UNAVAILABLE",
        "PUBLIC_QUERY_PROTECTED_VALUE",
        "PUBLIC_QUERY_PROVENANCE_REQUIRED",
        "PUBLIC_URL_PROVENANCE_REQUIRED",
        "SOURCE_FILTER_MISMATCH",
        "PUBLIC_URL_INVALID",
        "RETRIEVAL_BUDGET_EXCEEDED",
        "PARENT_BUDGET_EXCEEDED",
    }
)
_BUDGET_STOPS = frozenset(
    {
        "MODEL_USAGE_EXCEEDED",
        "RETRIEVAL_MODEL_BUDGET_EXCEEDED",
        "RETRIEVAL_NODE_BUDGET_EXCEEDED",
        "RETRIEVAL_TOOL_BUDGET_EXCEEDED",
        "RETRIEVAL_BUDGET_EXCEEDED",
        "PARENT_BUDGET_EXCEEDED",
        "RETRIEVAL_RESULT_UNKNOWN",
        "RETRIEVAL_ATTEMPT_ALREADY_USED",
        "RETRIEVAL_ATTEMPT_IN_PROGRESS",
    }
)
_URL = TypeAdapter[str](PublicURL)
_EMPTY_RESULTS = frozenset({"NOT_FOUND", "CACHE_UNAVAILABLE", "SOURCE_FILTER_MISMATCH"})
# Leave room for the offsets and JSON keys of three passages inside 4,000 bytes.
_PASSAGE_TEXT_BYTES = 1250


def _highlight(source: WebEvidence) -> dict[str, JsonValue]:
    return {
        "evidence_id": str(source.evidence_id),
        "fingerprint": source.fingerprint,
        "url": source.canonical_url,
        "title": source.title[:120],
        "method": source.method,
        "published_at": source.published_at.isoformat() if source.published_at else None,
        "highlight": source.excerpt[:200],
    }


def _pack_token_bound(sources: tuple[WebEvidence, ...]) -> int:
    return len(json.dumps([_highlight(source) for source in sources], ensure_ascii=False).encode())


def _input_bound(request: ToolModelRequest[RetrieveFinalResponse]) -> int:
    return (
        len(request.model_dump_json(exclude_none=True).encode())
        + len(
            json.dumps(request.response_schema.model_json_schema(), separators=(",", ":")).encode()
        )
        + 512
    )


def _normalize_arguments(call: ToolCall, args: dict[str, JsonValue]) -> JsonValue:
    if call.name == "web__search":
        search = WebSearchInput.model_validate(args)
        normalized: dict[str, JsonValue] = {
            "query": " ".join(search.query.casefold().split()),
            "limit": search.limit,
            "include_domains": list[JsonValue](
                sorted({domain.casefold() for domain in search.filters.include_domains})
            ),
            "exclude_domains": list[JsonValue](
                sorted({domain.casefold() for domain in search.filters.exclude_domains})
            ),
            "published_after": search.filters.published_after.isoformat()
            if search.filters.published_after
            else None,
            "published_before": search.filters.published_before.isoformat()
            if search.filters.published_before
            else None,
        }
        return normalized
    return list[JsonValue](
        sorted({canonical_source_key(url) for url in WebReadPagesInput.model_validate(args).urls})
    )


def _compact_call(item: ToolItem) -> ToolItem:
    call = item.call
    if call is None or not call.arguments:
        return item
    contract = _MODEL_TOOLS[call.name.replace("__", ".")][1]
    arguments = contract.model_validate(call.arguments).model_dump(
        mode="json", exclude_defaults=True
    )
    return item.model_copy(update={"call": call.model_copy(update={"arguments": arguments})})


def _explicit_urls(original: str) -> list[str]:
    urls: list[str] = []
    for raw in re.findall(r"https?://\S+", original):
        try:
            urls.append(_URL.validate_python(raw))
        except ValueError:
            continue
    return list(dict.fromkeys(urls))[:3]


class RetrieveToolRun(RetrieveRun):
    handoff: AgentHandoffV2

    def __init__(
        self,
        harness: RetrieveHarness,
        handoff: AgentHandoffV2,
        *,
        evidence_topic: str | None = None,
    ):
        super().__init__(harness, handoff)
        self.handoff = handoff
        self._evidence_topic = evidence_topic
        self._settling = asyncio.Lock()
        self._original: str
        self._urls: list[str]
        self._schemas: dict[str, ToolSchema] = {}
        for name, (filename, contract) in _MODEL_TOOLS.items():
            manifest = load_tool_manifest_resource("work_management_ai.tools.web", filename)
            assert manifest.description
            self._schemas[name] = ToolSchema(
                reference=f"{name}@1", description=manifest.description, input_contract=contract
            )

    async def run_loop(self, manifest: GoalDirectedAgentManifest) -> AgentResult:
        assert manifest.retrieval_limits is not None
        if self._evidence_topic is not None:
            self._original, self._urls = self._evidence_topic, []
            limits = specialist_loop_limits(self.handoff.target_agent_version)
        else:
            if self.harness.source_turns is None:
                raise AgentPolicyError("PUBLIC_QUERY_PROVENANCE_REQUIRED")
            self._original = await self.harness.source_turns.read(self.handoff)
            self._urls = _explicit_urls(self._original)
            runtime = manifest.runtime.model_dump(include=set(RetrieveLimits.model_fields))
            limits = RetrieveLimits.model_validate(
                {**runtime, **manifest.retrieval_limits.model_dump()}
            )
        self.budget = await RetrievalBudget.start(
            handoff=self.handoff, limits=limits, usage_port=self.harness.usage
        )
        digest = hashlib.sha256(self._original.encode()).hexdigest()
        checkpoint = self.budget.checkpoint
        if checkpoint.goal_message_hash is None:
            await self.budget.save(goal_message_hash=digest, observation_format="passages.v1")
        elif checkpoint.goal_message_hash != digest:
            raise AgentPolicyError("PUBLIC_QUERY_PROVENANCE_REQUIRED")

        try:
            history, successful = await self._restore_calls()
        except SpecialistLoopStop as error:
            return await self.fallback(error.safe_code)
        checkpoint = self.budget.checkpoint
        if checkpoint.loop_final is not None:
            return await self.verify_final(checkpoint.loop_final)
        if checkpoint.loop_stop_code:
            return await self.fallback(checkpoint.loop_stop_code)
        if checkpoint.model_state == "IN_FLIGHT":
            return await self.fallback("MODEL_RESULT_UNKNOWN")
        if self.harness.native_gateway is None:
            return await self.fallback("MODEL_UNAVAILABLE")
        retry = checkpoint.model_state == "RETRYABLE"
        return await SpecialistToolLoop(
            self.harness.native_gateway,
            self,
            max_steps=self.budget.limits.max_model_attempts,
            max_tool_calls=max(0, self.budget.limits.max_tool_calls - 1),
            normalize_arguments=_normalize_arguments,
        ).run(
            timeout_seconds=await self.budget.remaining_seconds(),
            start_step=checkpoint.loop_step if retry else checkpoint.loop_step + 1,
            start_attempt=2 if retry else 1,
            history=history,
            successful_calls=successful,
            tool_calls_used=sum(saved.step is not None for saved in checkpoint.tool_calls),
            repairs_used=checkpoint.loop_final_repairs,
            repair_hint=(
                "GROUNDING_VERIFICATION_FAILED" if checkpoint.loop_final_repairs else None
            ),
        )

    async def prepare_step(
        self,
        step: int,
        history: tuple[ToolItem, ...],
        tool_repair_items: tuple[ToolItem, ...],
        repair_hint: str | None,
    ) -> ToolModelRequest[RetrieveFinalResponse]:
        await self.guard()
        limits, saved = self.budget.limits, self.budget.checkpoint
        remaining_seconds = await self.budget.remaining_seconds()
        live_budget = self.handoff.target_agent_version == RETRIEVE_LIVE_VERSION
        finalization = _FINALIZATION_SECONDS if live_budget else 0
        has_sources = bool(self.state.sources)
        if live_budget and has_sources and remaining_seconds <= finalization + 4:
            raise SpecialistLoopStop("RETRIEVAL_FINALIZATION_RESERVED")
        tools: list[ToolSchema] = []
        may_read = (
            len(saved.tool_calls) + 1 < limits.max_tool_calls
            and saved.model_attempts + 1 < limits.max_model_attempts
        )
        queries = min(
            limits.max_queries - saved.queries,
            limits.max_provider_requests - saved.provider_requests,
        )
        pages = min(
            limits.max_page_reads - saved.page_reads,
            limits.max_provider_requests - saved.provider_requests,
        )
        may_read = may_read and (
            not live_budget
            or not has_sources
            or remaining_seconds
            >= finalization + limits.synthesis_timeout_seconds + _FOLLOWUP_READ_SECONDS
        )
        if may_read and queries > 0:
            tools.append(self._schemas["web.search"])
        if may_read and pages > 0:
            tools.append(self._schemas["web.read_pages"])
        output = min(
            limits.max_output_tokens_per_attempt,
            limits.max_output_tokens - saved.output_reserved,
            1200 if tools else 1600,
        )
        seconds = min(remaining_seconds - finalization, limits.synthesis_timeout_seconds)
        if seconds <= 0 or output <= 0:
            raise SpecialistLoopStop("RETRIEVAL_MODEL_BUDGET_EXCEEDED")
        content = json.dumps(
            {
                "locale": self.handoff.locale,
                "original_message": self._original,
                "explicit_public_urls": self._urls,
                "remaining": {
                    "queries": max(queries, 0),
                    "page_reads": max(pages, 0),
                    "model_attempts": limits.max_model_attempts - saved.model_attempts,
                    "tool_calls": max(limits.max_tool_calls - len(saved.tool_calls) - 1, 0),
                    "seconds": round(seconds, 1),
                },
                **({"answer_mode": "EVIDENCE_ONLY"} if self._evidence_topic is not None else {}),
            },
            ensure_ascii=False,
        )
        repair = (
            (
                ToolItem(
                    kind="message",
                    role="developer",
                    content=f"Repair the final decision: {repair_hint}",
                ),
            )
            if repair_hint
            else ()
        )
        use_passages = saved.observation_format == "passages.v1"
        if use_passages:
            # Render live calls and checkpoint calls with the same canonical defaults.
            history = tuple(_compact_call(item) for item in history)
        prompt = (
            ToolItem(
                kind="message", role="system", content=SYSTEM_V3 if use_passages else SYSTEM_V2
            ),
            ToolItem(kind="message", role="user", content=content),
        )
        if self._evidence_topic is not None:
            prompt += (
                ToolItem(
                    kind="message",
                    role="developer",
                    content=(
                        "Return EVIDENCE_ONLY for the Planning caller. Refine queries by selecting "
                        "or reordering terms from the supplied public topic. Read page URLs only "
                        "from search results in this run."
                    ),
                ),
            )
        if live_budget and step == 1:
            prompt += (
                ToolItem(
                    kind="message",
                    role="developer",
                    content=(
                        "Start with one targeted search. Submit an answer or evidence-only "
                        "decision as soon as the observed sources support the request. "
                        "Read another page or refine a query only to resolve a specific gap."
                    ),
                ),
            )
        request = ToolModelRequest[RetrieveFinalResponse](
            invocation_key=f"{TOOL_LOOP_INVOCATION_KEY}:step:{step}",
            items=(
                *prompt,
                *(evidence_within_budget(history, 0) if use_passages else history),
                *tool_repair_items,
                *repair,
            ),
            tools=tuple(tools),
            parallel_tool_calls=bool(tools),
            response_schema=RetrieveFinalResponse,
            timeout_seconds=seconds,
            max_output_tokens=output,
            model_policy=self.harness.goal_manifest_for(self.handoff).runtime.model_policy,
        )
        if not use_passages:
            return request
        remaining_input = limits.max_input_tokens - saved.input_reserved
        # Keep room for another decision with no tools after reading new evidence.
        final_request = request.model_copy(update={"tools": (), "parallel_tool_calls": False})
        final_bound = _input_bound(final_request)
        text_budget = remaining_input - _input_bound(request) - (final_bound if tools else 0)
        fitted = evidence_within_budget(history, min(limits.max_evidence_tokens, text_budget))
        if tools and (
            text_budget < 0 or (has_page_passages(history) and not has_page_passages(fitted))
        ):
            # Give the current decision the evidence already paid for when a further
            # tool step would leave only metadata of that evidence in the prompt.
            request = final_request
            fitted = evidence_within_budget(
                history, min(limits.max_evidence_tokens, remaining_input - final_bound)
            )
        return request.model_copy(
            update={
                "items": (
                    *prompt,
                    *fitted,
                    *tool_repair_items,
                    *repair,
                ),
            }
        )

    async def reserve_model_step(
        self,
        step: int,
        attempt: int,
        request: ToolModelRequest[RetrieveFinalResponse],
    ) -> ModelReservation:
        node = f"decide:{step}:{attempt}"
        try:
            await self.budget.enter_node(node)
            assert request.max_output_tokens is not None
            return await self.budget.reserve_model(
                input_tokens=_input_bound(request),
                output_tokens=request.max_output_tokens,
                operation=f"step:{step}",
                step=step,
                attempt_no=attempt,
            )
        except ValueError as error:
            self._raise_model_budget_error(error)

    async def record_model_step(
        self,
        receipt: ModelReservation,
        usage: ModelUsage | None,
        *,
        safe_code: str | None = None,
    ) -> None:
        try:
            await self.budget.record_model(receipt, usage, safe_code=safe_code)
        except ValueError as error:
            self._raise_model_budget_error(error)
        if safe_code:
            retryable = receipt.attempt_no == 1 and safe_code in {
                "MODEL_TIMEOUT",
                "MODEL_RATE_LIMITED",
            }
            await self.budget.save(model_state="RETRYABLE" if retryable else "FAILED")

    @staticmethod
    def _raise_model_budget_error(error: ValueError) -> Never:
        code = safe_retrieval_code(str(error))
        if code in _BUDGET_STOPS:
            raise SpecialistLoopStop(code) from error
        raise AgentPolicyError(code) from error

    async def stage_calls(self, step: int, calls: tuple[ToolCall, ...]) -> None:
        if (
            self.handoff.target_agent_version == RETRIEVE_LIVE_VERSION
            and self.state.sources
            and await self.budget.remaining_seconds()
            < _FINALIZATION_SECONDS + _FOLLOWUP_READ_SECONDS
        ):
            # Time spent on the decision can consume the allowance for a follow-up read.
            raise SpecialistLoopStop("RETRIEVAL_FINALIZATION_RESERVED")
        saved = self.budget.checkpoint
        limits = self.budget.limits
        batch: list[SavedToolCall] = []
        queries, pages = saved.queries, saved.page_reads
        for call in calls:
            tool_id = cast(Literal["web.search", "web.read_pages"], call.name.replace("__", "."))
            contract = _MODEL_TOOLS[tool_id][1]
            value = contract.model_validate(call.arguments)
            queries += int(isinstance(value, WebSearchInput))
            pages += len(value.urls) if isinstance(value, WebReadPagesInput) else 0
            batch.append(
                SavedToolCall(
                    call_id="model:" + hashlib.sha256(call.call_id.encode()).hexdigest(),
                    tool_id=tool_id,
                    step=step,
                    model_call_id=call.call_id,
                    typed_input=cast(dict[str, JsonValue], value.model_dump(mode="json")),
                )
            )
        if (
            len(saved.tool_calls) + len(batch) + 1 > limits.max_tool_calls
            or queries > limits.max_queries
            or pages > limits.max_page_reads
            or queries + pages > limits.max_provider_requests
        ):
            raise SpecialistLoopStop("RETRIEVAL_TOOL_BUDGET_EXCEEDED")
        await self.budget.save(
            tool_calls=(*saved.tool_calls, *batch),
            model_state="COMPLETED",
            queries=queries,
            page_reads=pages,
            provider_requests=queries + pages,
        )

    async def execute_tool(self, call: ToolCall) -> ToolObservation:
        saved = next(
            item for item in self.budget.checkpoint.tool_calls if item.model_call_id == call.call_id
        )
        return await self._observe(saved, replay=False)

    async def _observe(self, saved: SavedToolCall, *, replay: bool) -> ToolObservation:
        if replay and saved.status in {"FAILED", "REJECTED"}:
            return self._observation(saved.status, saved.safe_code)
        result = await self.dispatch_tool(saved, replay=replay)
        code = safe_retrieval_code(result.safe_error_code) if result.safe_error_code else None
        if result.status == "REJECTED" and code not in _SOFT_REJECTIONS:
            if code in _BUDGET_STOPS:
                raise SpecialistLoopStop(code)
            raise AgentPolicyError(code or "RETRIEVAL_ACCESS_REJECTED")
        output: WebSearchOutput | WebReadPagesOutput | None = None
        async with self._settling:
            if saved.status == "PENDING":
                await self.settle_tool(saved, result)
            if result.status == "SUCCEEDED":
                self.accept(
                    result,
                    saved.tool_id,
                    expected=saved.sources if saved.status == "SUCCEEDED" else None,
                )
                output = (
                    WebSearchOutput.model_validate(result.typed_output)
                    if saved.tool_id == "web.search"
                    else WebReadPagesOutput.model_validate(result.typed_output)
                )
            elif saved.status == "SUCCEEDED":
                raise AgentPolicyError("RETRIEVAL_REPLAY_REJECTED")
            if result.status == "FAILED" and code not in _EMPTY_RESULTS:
                await self.warn(code or "RETRIEVAL_UNAVAILABLE", source_failed=True)
            sources = output.evidence if output else ()
            warnings = tuple(
                safe_retrieval_code(item, "SOURCE_LIMITATION")
                for item in (output.limitations if output else ())
            )
            eligible = self._eligible_sources(sources)
            if len(eligible) != len(sources):
                await self.warn("REQUIRED_FILTER_UNVERIFIED", partial=True)
                warnings = ("SOURCE_FILTER_MISMATCH", *warnings)
            if warnings:
                degraded = set(warnings) - _EMPTY_RESULTS - {"SOURCE_FRESHNESS_UNKNOWN"}
                await self.warn(
                    *warnings,
                    partial=bool(degraded and eligible),
                    source_failed=bool(degraded and not sources),
                )
        return self._observation(result.status, code, eligible, warnings, saved=saved)

    def _observation(
        self,
        status: str,
        code: str | None,
        sources: tuple[WebEvidence, ...] = (),
        warnings: tuple[str, ...] = (),
        *,
        saved: SavedToolCall | None = None,
    ) -> ToolObservation:
        if status == "SUCCEEDED" and not sources:
            code = warnings[0] if warnings else "NOT_FOUND"
        return ToolObservation(
            content={
                "status": status,
                "safe_code": code,
                "limitations": list[JsonValue](warnings),
                "untrusted_data": list[JsonValue](
                    self._observed_source(source, saved) for source in sources
                ),
            },
            succeeded=status == "SUCCEEDED" and (bool(sources) or code == "NOT_FOUND"),
            expose_arguments=status != "REJECTED",
        )

    def _observed_source(
        self, source: WebEvidence, saved: SavedToolCall | None
    ) -> dict[str, JsonValue]:
        view = _highlight(source)
        if self.budget.checkpoint.observation_format != "passages.v1":
            return view
        assert saved is not None and saved.step is not None
        if source.method == "SEARCH_SNIPPET":
            view["highlight"] = source.excerpt
            if len(source.excerpt.encode()) > _PASSAGE_TEXT_BYTES:
                query = WebSearchInput.model_validate(saved.typed_input).query
                shorter = select_page_passages(
                    source.excerpt,
                    query,
                    max_passages=1,
                    max_chars=1000,
                    max_text_bytes=_PASSAGE_TEXT_BYTES,
                )
                if shorter:
                    view["fallback_highlight"] = shorter[0].text
            return view
        selected = select_page_passages(
            source.excerpt,
            self._page_query(source, saved.step),
            max_chars=1000,
            max_text_bytes=_PASSAGE_TEXT_BYTES,
        )
        del view["highlight"]
        # Preserve ranking for context budgeting. Model history returns source order.
        view["passages"] = [
            {"start": passage.start, "end": passage.end, "text": passage.text}
            for passage in sorted(selected, key=lambda passage: passage.rank)
        ]
        return view

    def _page_query(self, source: WebEvidence, step: int) -> str:
        key = canonical_source_key(source.canonical_url)
        matching_ids = {
            item.evidence_id
            for item in self.state.sources
            if item.method == "SEARCH_SNIPPET" and canonical_source_key(item.canonical_url) == key
        }
        earlier = [
            call
            for call in self.budget.checkpoint.tool_calls
            if call.tool_id == "web.search"
            and call.status == "SUCCEEDED"
            and call.step is not None
            and call.step < step
        ]
        matching = [
            call for call in earlier if any(ref.evidence_id in matching_ids for ref in call.sources)
        ]
        queries = (
            WebSearchInput.model_validate(call.typed_input).query for call in matching or earlier
        )
        return "\n".join(dict.fromkeys((*queries, self._original)))

    async def _restore_calls(self) -> tuple[tuple[ToolItem, ...], tuple[ToolCall, ...]]:
        history: list[ToolItem] = []
        successful: list[ToolCall] = []
        saved_calls = (
            saved for saved in self.budget.checkpoint.tool_calls if saved.step is not None
        )
        for _, batch in groupby(saved_calls, key=lambda saved: saved.step):
            results: list[ToolItem] = []
            for saved in batch:
                observation = await self._observe(saved, replay=True)
                assert saved.model_call_id is not None
                call = ToolCall(
                    call_id=saved.model_call_id,
                    name=saved.tool_id.replace(".", "__"),
                    arguments=saved.typed_input if observation.expose_arguments else {},
                )
                history.append(ToolItem(kind="tool_call", call=call))
                results.append(
                    ToolItem(kind="tool_result", call_id=call.call_id, content=observation.content)
                )
                if observation.succeeded:
                    successful.append(call)
            history.extend(results)
        return tuple(history), tuple(successful)

    def _eligible_sources(self, sources: tuple[WebEvidence, ...]) -> tuple[WebEvidence, ...]:
        filters_by_url: dict[str, list[SourceFilters]] = defaultdict(list)
        by_id = {source.evidence_id: source for source in self.state.sources}
        for call in self.budget.checkpoint.tool_calls:
            if call.tool_id == "web.search" and call.sources:
                filters = WebSearchInput.model_validate(call.typed_input).filters
                for binding in call.sources:
                    source = by_id.get(binding.evidence_id)
                    if source is not None:
                        filters_by_url[canonical_source_key(source.canonical_url)].append(filters)
        eligible: list[WebEvidence] = []
        for source in sources:
            filters = filters_by_url.get(canonical_source_key(source.canonical_url), ())
            if not filters or any(source_matches_filters(source, choice) for choice in filters):
                eligible.append(source)
        return tuple(eligible)

    def _pack(self, candidate: RetrieveFinalResponse | None) -> EvidencePack:
        cited = {
            evidence_id
            for claim in (candidate.summary.claims if candidate and candidate.summary else ())
            for evidence_id in claim.evidence_ids
        }
        # Prefer cited identities, then full pages for any uncited URL. The compact
        # model view is bounded separately from the authoritative snapshot contents.
        source_order = {
            source.evidence_id: index
            for index, saved in enumerate(self.budget.checkpoint.tool_calls)
            for source in saved.sources
        }
        ordered = sorted(
            self._eligible_sources(tuple(self.state.sources)),
            key=lambda source: (
                source.evidence_id not in cited,
                source.method != "PAGE_CONTENT",
                source_order[source.evidence_id],
            ),
        )
        return pack_web_evidence(tuple(ordered), self.budget.limits, token_bound=_pack_token_bound)

    async def verify_final(self, candidate: RetrieveFinalResponse) -> AgentResult:
        if self._evidence_topic is not None and candidate.summary is not None:
            candidate = RetrieveFinalResponse(decision="EVIDENCE_ONLY", answer_mode="EVIDENCE_ONLY")
        pack = self._pack(candidate) if candidate.question is None else EvidencePack((), 0)
        self.state.pack = pack
        self.state.question = candidate.question
        self.state.summary = candidate.summary
        self.state.verdict = None
        self.verify()
        if self.state.verdict and not self.state.verdict.passed:
            if not self.budget.checkpoint.loop_final_repairs:
                await self.budget.save(loop_final_repairs=1, model_state="COMPLETED")
            raise SpecialistRepairRequired(" ".join(self.state.verdict.safe_codes))
        return await self._finish(pack, candidate=candidate)

    async def fallback(self, safe_code: str) -> AgentResult:
        self.state.summary = None
        self.state.question = None
        code = safe_retrieval_code(safe_code, "GROUNDING_VERIFICATION_FAILED")
        pack = self._pack(None)
        return await self._finish(pack, stop_code=code)

    async def _finish(
        self,
        pack: EvidencePack,
        *,
        candidate: RetrieveFinalResponse | None = None,
        stop_code: str | None = None,
    ) -> AgentResult:
        self.state.pack = pack
        self.state.outcome = (
            RetrieveOutcome.NEEDS_INPUT
            if self.state.question
            else None
            if self.state.summary
            else RetrieveOutcome.EVIDENCE_READY
            if pack.sources
            else RetrieveOutcome.SOURCE_UNAVAILABLE
            if stop_code or self.budget.checkpoint.source_failed
            else RetrieveOutcome.NOT_FOUND
        )
        previous = self.budget.checkpoint.pack_fingerprint
        if previous is not None and previous != pack.fingerprint:
            raise AgentPolicyError("RETRIEVAL_SOURCE_BINDING_INVALID")
        if stop_code:
            await self.warn(stop_code, *("VERIFIED_EVIDENCE_ONLY",) if pack.sources else ())
        await self.warn(
            *pack.limitations, partial=bool(set(pack.limitations) - {"SOURCE_FRESHNESS_UNKNOWN"})
        )
        await self.budget.save(
            loop_final=candidate,
            loop_stop_code=stop_code,
            model_state="COMPLETED",
            pack_fingerprint=pack.fingerprint,
            source_bindings=tuple(
                SourceBinding(evidence_id=s.evidence_id, fingerprint=s.fingerprint)
                for s in pack.sources
            ),
        )
        return await self.publish(resume_pending=True)
