"""Offline comparison of the final Work + Risk request. Never opens a transport."""

# Replay exercises the same internal projection stages without provider dispatch.
# pyright: reportPrivateUsage=false
import argparse
import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from pydantic import SecretStr

from work_management_ai.agents.orchestrator.prompts.conversation_v1 import (
    GROUNDED_PROMPT_VERSION,
    build_conversation_prompt,
)
from work_management_ai.agents.orchestrator.tool_loop_contracts import ModelFinalResponse
from work_management_ai.agents.orchestrator.work_projection import WorkEvidenceProjection
from work_management_ai.model_gateway import deepseek_counter
from work_management_ai.model_gateway.chat_completions_tools import ChatCompletionsToolGateway
from work_management_ai.model_gateway.tool_contracts import ToolCall, ToolItem, ToolModelRequest
from work_management_ai.runtime import session_history as history
from work_management_ai.runtime.contracts import AgentId, ContextReference
from work_management_ai.runtime.delegation import filtered_delegate_v2_tool_schema
from work_management_ai.runtime.request_budget import RequestBudget, RequestCapacity
from work_management_ai.runtime.run_budget import RemainingBudget
from work_management_ai.runtime.session_log import InvocationDescriptor
from work_management_ai.runtime.tool_loop_contracts import (
    PayloadReference,
    RunScope,
    ToolLoopLimits,
    ToolLoopUsage,
)
from work_management_ai.runtime.tool_registry import ToolRegistry
from work_management_ai.tools.agent_capabilities.backend import CAPABILITIES_TOOL_RESOURCE
from work_management_ai.tools.context.contracts import ContextReadObservation

CASES = ("board24", "board23")
SPECIALISTS = (
    (AgentId.WORK_INTELLIGENCE, "Inspect verified project work."),
    (AgentId.RISK, "Explain stored risk assessments."),
)


def replay(
    case: str,
    counter: RequestBudget[ModelFinalResponse] | None = None,
    *,
    history_bytes: int = 24573,
    prompt_version: str = GROUNDED_PROMPT_VERSION,
    capture_full: list[ToolModelRequest[ModelFinalResponse]] | None = None,
) -> tuple[history.HistoryDiagnostics, ToolModelRequest[ModelFinalResponse]]:
    """Use the recorded byte envelope or an isolated counter on a fresh projection."""
    if case not in CASES:
        raise ValueError("unknown fixture")
    data: dict[str, Any] = json.loads(
        (Path(__file__).parent / "context_baseline" / f"{case}.json").read_text()
    )
    scope = RunScope.model_validate(data["calls"][0]["result"]["scope"])
    refs = [
        PayloadReference(
            payload_id=UUID(int=n),
            organization_id=scope.organization_id,
            fingerprint="a" * 64,
            expires_at=datetime(2030, 1, 1, tzinfo=UTC),
        )
        for n in range(1, 8)
    ]
    units: list[tuple[int, tuple[ToolItem, ...]]] = [
        (0, (ToolItem(kind="message", role="user", content=data["question"]),))
    ]
    evidence: list[ContextReference] = []
    view = WorkEvidenceProjection.for_prompt(prompt_version)
    compactable: dict[str, history._CompactRead] = {}
    for i, entry in enumerate(data["calls"], 1):
        ref = entry["tool"]
        output = entry["result"]
        if output.get("artifact_refs") == "mirror":
            output["artifact_refs"] = output["evidence"]
        result = history.ToolResultPayload.model_validate(
            dict(output=output, references=entry.get("refs") or output["evidence"])
        )
        evidence.extend(result.references)
        call = ToolCall(
            call_id=entry["call_id"], name=ref.partition("@")[0], arguments=entry["args"]
        )
        visible = history._model_tool_output(ref, result.output)
        if ref == "explore_projects@1":
            compactable[call.call_id] = history._compact_read(
                call,
                ContextReadObservation.model_validate(output),
                refs[1],
                refs[2],
                history.ToolArgumentsPayload(arguments=call.arguments),
                result,
            )
        else:
            desc = InvocationDescriptor(
                invocation_id=UUID(entry["invocation"]),
                call_id=call.call_id,
                tool_reference=ref,
                tool_version="2.0.0",
                arguments_fingerprint="b" * 64,
            )
            visible = view.project(scope, desc, result, visible)
        units.append(
            (
                i,
                (
                    ToolItem(kind="tool_call", call=call),
                    ToolItem(kind="tool_result", call_id=call.call_id, content=visible),
                ),
            )
        )

    registry = ToolRegistry.from_resources(
        (
            CAPABILITIES_TOOL_RESOURCE,
            ("work_management_ai.tools.context", "projects.v103.yaml"),
            ("work_management_ai.tools.context", "actor.yaml"),
            ("work_management_ai.tools.context", "project.yaml"),
            ("work_management_ai.tools.delegation", "delegate.v2.yaml"),
        )
    )
    schemas = registry.candidate_schemas(
        (
            "get_agent_capabilities@1",
            "explore_projects@1",
            "read_actor_context@1",
            "read_project_context@1",
            "delegate_agent@2",
        )
    )
    tools = tuple(
        filtered_delegate_v2_tool_schema(schema, allowed_specialists=SPECIALISTS)
        if schema.reference == "delegate_agent@2"
        else schema
        for schema in schemas
    )
    balance = RemainingBudget(
        usage=ToolLoopUsage(),
        available=ToolLoopUsage(
            root_model_requests=5, total_model_requests=15, total_tool_calls=10, handoffs=4
        ),
        input_tokens_limited=False,
    )

    def request(items: tuple[ToolItem, ...], compact: bool) -> ToolModelRequest[ModelFinalResponse]:
        system = build_conversation_prompt(
            skills=(),
            specialist_agents=SPECIALISTS,
            prompt_version=prompt_version,
            has_compacted_observations=compact,
            remaining=balance.available,
        )
        return ToolModelRequest[ModelFinalResponse](
            invocation_key="offline." + case,
            items=(system, *items),
            tools=tools,
            response_schema=ModelFinalResponse,
            text_to_final=ModelFinalResponse.from_markdown,
            max_output_tokens=None,
            model_policy="native_tool_calling",
        )

    if capture_full is not None:
        capture_full.append(request(tuple(item for _, group in units for item in group), False))

    cap = ToolLoopLimits().input_tokens

    def fit(items: tuple[ToolItem, ...], compact: bool, omitted: bool) -> RequestCapacity:
        assert counter is not None
        return counter.capacity(counter.measure(request(items, compact)), balance, cap)

    limits = history.HistoryLimits()
    diag = history.HistoryDiagnostics(limits=limits, records=16, stage="current", repair_bytes=0)
    # The original provider envelope wasn't stored. Preserve the measured allowance
    # separately from the regenerated prompt and schema used for token comparisons.
    if counter is None:
        diag.method = "byte_bound"
        diag.budget_bytes = history_bytes + 15205 + 7710 + 512
        diag.prompt_bytes, diag.schema_bytes, diag.framing_bytes = 15205, 7710, 512
        diag.input_limit_bytes = history_bytes
        diag.effective_limit_bytes = min(limits.max_bytes, diag.input_limit_bytes)
    else:
        diag.method = "token_counter"
        diag.reserved_output_tokens = counter.reserved_output
        diag.margin_tokens = counter.margin
        diag.effective_limit_bytes = limits.max_bytes
    current = history._history_items(
        units,
        limits=limits,
        diagnostics=diag,
        compactable=compactable,
        refs=refs,
        evidence=evidence,
        request_fits=fit if counter else None,
        has_prior=False,
        reduce_delegations=view.reduce,
    )
    history._summarize_current(diag, current, len(set(evidence)))
    final = request(current.items, bool(current.compacted_ids))
    diag.status = "READY"
    if counter:
        diag.dispatch = counter.capacity(counter.measure(final), balance, cap)
    return diag, final


def comparison(assets: Path | None = None) -> None:
    gateway = ChatCompletionsToolGateway(
        model_name=deepseek_counter.MODEL,
        provider="openrouter",
        openrouter_endpoint=deepseek_counter.ENDPOINT,
        api_key=SecretStr("offline"),
        openrouter_reasoning_by_policy={"native_tool_calling": "low"},
        tokenizer_assets=assets,
    )

    for case in CASES:
        counter = asyncio.run(
            gateway.request_budget(
                ModelFinalResponse,
                model_ref="openrouter:" + deepseek_counter.MODEL,
                window=deepseek_counter.WINDOW,
            )
        )
        baseline, req = replay(case)
        result: dict[str, Any] = {
            "case": case,
            "baseline": baseline.model_dump(mode="json", exclude_none=True),
        }
        if counter:
            result["baseline_proxy_tokens"] = counter.measure(req)
            shadow, _ = replay(case, counter)
            result["shadow_1017"] = shadow.model_dump(mode="json", exclude_none=True)
        else:
            result["shadow_reason"] = "COUNTER_UNAVAILABLE"
        print(json.dumps(result))


def observe_1214(assets: Path) -> None:
    """Measure both views without inventing a capacity for automatic routing."""
    profile = deepseek_counter.AUTO_1214
    counter = deepseek_counter.DeepSeekCounter(assets, profile)
    gateway = ChatCompletionsToolGateway(
        model_name=profile.model,
        provider="openrouter",
        api_key=SecretStr("offline"),
        openrouter_reasoning_by_policy={profile.policy: "low"},
    )
    for case in CASES:
        full: list[ToolModelRequest[ModelFinalResponse]] = []
        _, baseline = replay(case, capture_full=full)
        print(
            json.dumps(
                dict(
                    case=case,
                    profile=profile.version,
                    baseline_tokens=counter.count(gateway.input_payload(baseline)),
                    full_tokens=counter.count(gateway.input_payload(full[0])),
                )
            )
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("assets", nargs="?", type=Path)
    parser.add_argument("--observe-1214", type=Path)
    args = parser.parse_args()
    if args.observe_1214:
        observe_1214(args.observe_1214)
    else:
        comparison(args.assets)
