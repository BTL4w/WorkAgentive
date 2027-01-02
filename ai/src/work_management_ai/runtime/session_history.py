"""Ephemeral model projection from canonical events; never a prompt/memory store.

Only explicit visible payload schemas are read. System prompts are rebuilt by
an approved prompt loader at request time. Incomplete calls are recovery state,
not fabricated observations or provider-ready orphan calls.
"""

import json
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from time import perf_counter_ns
from typing import Literal, Protocol, TypedDict
from uuid import UUID, uuid5

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from work_management_ai.model_gateway.model_context import (
    model_skill_instructions,
    without_runtime_versions,
)
from work_management_ai.model_gateway.tool_contracts import (
    MAX_TOOL_CALLS_PER_STEP,
    ToolCall,
    ToolItem,
    validate_history,
)
from work_management_ai.runtime.contracts import ContextReference, JsonValue
from work_management_ai.runtime.request_budget import (
    CounterFailure,
    ProfileVersion,
    RequestCapacity,
)
from work_management_ai.runtime.session_log import InvocationDescriptor, SessionRecord
from work_management_ai.runtime.tool_loop_contracts import (
    PayloadReference,
    RunScope,
    ToolLoopCheckpoint,
    VersionPin,
    WaitReference,
)
from work_management_ai.tools.context.contracts import ContextReadObservation
from work_management_ai.tools.skills.contracts import LoadedSkill
from work_management_ai.workflows.planning.planning_review_signals import REVIEW_SIGNAL_RESOURCE


class _Contract(BaseModel):
    model_config = ConfigDict(
        extra="forbid", frozen=True, revalidate_instances="always", allow_inf_nan=False
    )


# Arguments are the complete retained history and the two system prompt flags.
type HistoryFit = Callable[[tuple[ToolItem, ...], bool, bool], bool | RequestCapacity]
type HistoryEncoding = Literal["table_with_paths", "table", "evidence_only"]
type HistoryReducer = Callable[
    [tuple[ToolItem, ...], int | HistoryEncoding | None],
    tuple[tuple[ToolItem, ...], tuple[ContextReference, ...]],
]
type HistoryReference = PayloadReference | ContextReference
type HistoryStatus = Literal[
    "READY",
    "WAITING",
    "RECONCILE",
    "TOOL_RECONCILIATION_REQUIRED",
    "CONTEXT_EXPIRED",
    "CONTEXT_REVOKED",
    "CONTEXT_STALE",
    "CONTEXT_UNAVAILABLE",
    "HISTORY_LIMIT",
    "HISTORY_INVALID",
]


class RevalidatedContext(_Contract):
    allowed: bool = Field(strict=True)
    references: tuple[HistoryReference, ...]
    fresh: bool = Field(default=True, strict=True)


class ContextAccessPort(Protocol):
    async def revalidate(
        self, scope: RunScope, refs: tuple[HistoryReference, ...]
    ) -> RevalidatedContext: ...


class RevalidatedSkills(_Contract):
    allowed: bool = Field(strict=True)
    pins: tuple[VersionPin, ...]
    fresh: bool = Field(default=True, strict=True)


class SkillPinAccessPort(Protocol):
    async def revalidate_skills(
        self, scope: RunScope, pins: tuple[VersionPin, ...]
    ) -> RevalidatedSkills: ...


class HistoryPayloadPort(Protocol):
    async def get_payload(self, scope: RunScope, reference: PayloadReference) -> object: ...


class HistoryLimits(_Contract):
    """Journal scan limit and combined history projection budgets."""

    max_items: int = Field(default=48, ge=1, le=64, strict=True)
    max_bytes: int = Field(default=48_000, ge=1, strict=True)
    max_records: int = Field(default=256, ge=1, le=512, strict=True)
    max_references: int = Field(default=64, ge=1, le=128, strict=True)


class MessagePayload(_Contract):
    kind: Literal["MESSAGE"] = "MESSAGE"
    role: Literal["user", "assistant"]
    text: str = Field(min_length=1, max_length=32000)
    references: tuple[ContextReference, ...] = ()
    inherited_references: tuple[ContextReference, ...] = Field(
        default=(), exclude_if=lambda refs: not refs
    )
    verified_publication: dict[str, JsonValue] | None = None


class DelegationPosition(_Contract):
    size: Literal[2] = 2
    allocation_id: UUID


class ToolBatchPosition(_Contract):
    id: UUID
    index: int = Field(ge=0, lt=MAX_TOOL_CALLS_PER_STEP, strict=True)
    delegation: DelegationPosition | None = Field(default=None, exclude_if=lambda v: v is None)


class ToolArgumentsPayload(_Contract):
    kind: Literal["TOOL_ARGUMENTS"] = "TOOL_ARGUMENTS"
    arguments: dict[str, JsonValue]
    references: tuple[ContextReference, ...] = ()
    policy_version: str | None = Field(default=None, min_length=1, max_length=128)
    tool_fingerprint: str | None = Field(default=None, min_length=1, max_length=128)
    batch: ToolBatchPosition | None = Field(default=None, exclude_if=lambda value: value is None)


class ToolResultPayload(_Contract):
    kind: Literal["TOOL_RESULT"] = "TOOL_RESULT"
    output: JsonValue
    references: tuple[ContextReference, ...] = ()
    loaded_skill: VersionPin | None = None


class ContextPayload(_Contract):
    kind: Literal["CONTEXT"] = "CONTEXT"
    category: Literal["CONTEXT", "EXPLORATION_REPORT", "WORKING_PLAN"] = "CONTEXT"
    content: JsonValue
    references: tuple[ContextReference, ...] = ()


class PriorTurn(_Contract):
    """Application-selected relevant completed turn; no copied transcript."""

    scope: RunScope
    request_ref: PayloadReference
    response_ref: PayloadReference


class HistoryGap(_Contract):
    reason: HistoryStatus
    payload_ref: PayloadReference | None = None


type FitReason = Literal[
    "items",
    "references",
    "history_bytes",
    "input_bytes",
    "request_tokens",
    "run_tokens",
    "request_rejected",
]


class HistoryCheck(_Contract):
    items: int
    payload_refs: int
    evidence_refs: int
    history_bytes: int | None
    preflight: bool = False
    reasons: tuple[FitReason, ...]
    capacity: RequestCapacity | None = None


class HistoryDiagnostics(BaseModel):
    """One projection only. Numeric measurements and closed labels, never payloads or IDs."""

    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    policy_version: Literal["projection-v1"] = "projection-v1"
    counter_profile: ProfileVersion | None = None
    counter_disabled: CounterFailure | None = None
    scan_limit_exceeded: bool = False
    overflow_prompt_bytes: int | None = None
    retry_prompt_bytes: int | None = None
    provider_failure: (
        Literal[
            "timeout",
            "rate_limit",
            "unavailable",
            "invalid_output",
            "context_overflow",
            "request_rejected",
        ]
        | None
    ) = None
    initial: HistoryCheck | None = None
    fit_checks: int = 0
    fit_ns: int = 0
    reserved_output_tokens: int | None = None
    margin_tokens: int | None = None
    visible_work_rows: dict[str, int] = Field(default_factory=dict)
    omitted_work_rows: dict[str, int] = Field(default_factory=dict)
    limits: HistoryLimits
    records: int
    stage: Literal["scan", "validate", "current", "prior", "dispatch"] = "scan"
    method: Literal["history_only", "byte_bound", "token_counter", "callback"] = "history_only"
    status: HistoryStatus | Literal["BUDGET_EXHAUSTED"] | None = None
    budget_bytes: int | None = None
    input_limit_bytes: int | None = None
    effective_limit_bytes: int | None = None
    prompt_bytes: int | None = None
    schema_bytes: int | None = None
    repair_bytes: int | None = None
    framing_bytes: int | None = None
    work_bytes: int | None = None
    risk_bytes: int | None = None
    compacted_calls: int = 0
    omitted_evidence: int = 0
    omitted_prior_turns: int = 0
    prior_gaps: tuple[HistoryStatus, ...] = ()
    current: HistoryCheck | None = None
    prior: HistoryCheck | None = None
    dispatch: RequestCapacity | None = None

    def check(
        self,
        *,
        items: int,
        payload_refs: int,
        evidence_refs: int,
        history_bytes: int | None,
        preflight: bool = False,
        measure: Callable[[], bool | RequestCapacity] | None = None,
    ) -> HistoryCheck:
        started = perf_counter_ns()
        reasons: list[FitReason] = []
        if items > self.limits.max_items:
            reasons.append("items")
        if payload_refs + evidence_refs > self.limits.max_references:
            reasons.append("references")
        if preflight and history_bytes is not None:
            # A nonempty pair cannot fit if even the retained items use all available bytes.
            if history_bytes == self.limits.max_bytes:
                reasons.append("history_bytes")
            if history_bytes == self.input_limit_bytes:
                reasons.append("input_bytes")
        if history_bytes is not None:
            if history_bytes > self.limits.max_bytes:
                reasons.append("history_bytes")
            if self.input_limit_bytes is not None and history_bytes > self.input_limit_bytes:
                reasons.append("input_bytes")
        capacity = None
        # Never call the provider counter on a structurally rejected candidate.
        if not reasons and measure is not None:
            result = measure()
            if isinstance(result, RequestCapacity):
                capacity = result
                reasons.extend(result.reasons)
            elif not result:
                reasons.append("request_rejected")
        self.fit_checks += 1
        self.fit_ns += perf_counter_ns() - started
        return HistoryCheck(
            items=items,
            payload_refs=payload_refs,
            evidence_refs=evidence_refs,
            history_bytes=None if preflight else history_bytes,
            preflight=preflight,
            capacity=capacity,
            reasons=tuple(reasons),
        )


class ModelHistory(_Contract):
    diagnostics: HistoryDiagnostics = Field(exclude=True, repr=False)
    status: HistoryStatus
    items: tuple[ToolItem, ...] = ()
    compacted_call_ids: tuple[str, ...] = ()
    omitted_prior_turns: int = 0
    catalog_fingerprint: str
    prompt_version: str
    tool_versions: tuple[VersionPin, ...] = ()
    loaded_skills: tuple[VersionPin, ...] = ()
    references: tuple[PayloadReference, ...] = ()
    evidence: tuple[ContextReference, ...] = ()
    prior_evidence: tuple[ContextReference, ...] = ()
    prior_read_refs: tuple[ContextReference, ...] = ()
    gaps: tuple[HistoryGap, ...] = ()
    pending_call: InvocationDescriptor | None = None
    pending_group: tuple[ToolCall, ...] = ()
    pending_wait: WaitReference | None = None


class _HistoryPins(TypedDict):
    diagnostics: HistoryDiagnostics
    catalog_fingerprint: str
    prompt_version: str
    tool_versions: tuple[VersionPin, ...]


class _Stop(Exception):
    def __init__(self, code: HistoryStatus, ref: PayloadReference | None = None):
        self.code: HistoryStatus = code
        self.ref = ref


def _visible_value(value: JsonValue) -> None:
    if isinstance(value, dict):
        if set(value) & {
            "thought",
            "hidden_reasoning",
            "chain_of_thought",
            "system_prompt",
            "raw_provider_response",
        }:
            raise _Stop("HISTORY_INVALID")
        for item in value.values():
            _visible_value(item)
    elif isinstance(value, list):
        for item in value:
            _visible_value(item)


def _prior_response_text(payload: MessagePayload) -> str:
    # The journal may also include a short model summary. Use the verified text
    # shown to the user when it is present, so references to earlier answers work.
    output = (payload.verified_publication or {}).get("output")
    blocks = output.get("blocks") if isinstance(output, dict) else None
    if not isinstance(blocks, list):
        return payload.text
    parts: list[str] = []
    for block in blocks:
        if not isinstance(block, dict):
            continue
        match block.get("kind"):
            case "text":
                content = block.get("text")
            case "work_evidence":
                evidence = block.get("evidence")
                if isinstance(evidence, list) and any(
                    isinstance(ref, dict) and ref.get("resource_type") == REVIEW_SIGNAL_RESOURCE
                    for ref in evidence
                ):
                    continue
                content = block.get("summary")
            case _:
                continue
        if isinstance(content, str):
            parts.append(content)
    return "\n".join(parts) or payload.text


def _skill_observation(output: LoadedSkill) -> dict[str, JsonValue]:
    return {
        "reference": output.reference.partition("@")[0],
        "content": model_skill_instructions(output.content, output.effective_tools)
        if output.resource_id is None
        else output.content,
        "resource_id": output.resource_id,
        "media_type": output.media_type,
        "resources": [
            {
                "id": resource.id,
                "media_type": resource.media_type,
                "size_bytes": resource.size_bytes,
            }
            for resource in output.resources
        ],
        "effective_tools": [tool.partition("@")[0] for tool in output.effective_tools],
    }


def _row_table(items: JsonValue) -> JsonValue:
    """Share column names in homogeneous model-facing rows, retaining row order."""
    if not isinstance(items, list) or len(items) < 2 or not isinstance(items[0], dict):
        return items
    columns = tuple(items[0])
    rows: list[JsonValue] = []
    for row in items:
        if not isinstance(row, dict) or row.keys() != items[0].keys():
            return items
        rows.append([row[key] for key in columns])
    table: dict[str, JsonValue] = {"columns": [*columns], "rows": rows}
    return table if len(json.dumps(table)) < len(json.dumps(items)) else items


def _workload_table(data: dict[str, JsonValue]) -> dict[str, JsonValue]:
    current = data.get("current_workload")
    if isinstance(current, dict) and "rows" in current:
        return {**data, "current_workload": {**current, "rows": _row_table(current["rows"])}}
    snapshot = data.get("deterministic_result")
    if isinstance(snapshot, dict) and "workloads" in snapshot:
        return {
            **data,
            "deterministic_result": {**snapshot, "workloads": _row_table(snapshot["workloads"])},
        }
    view = data.get("transfer")
    if (
        isinstance(view, dict)
        and view.get("team_balance")
        and isinstance(plans := view.get("options"), list)
    ):
        options: list[JsonValue] = []
        for plan in plans:
            if isinstance(plan, dict) and "changes" in plan:
                plan = {**plan, "changes": _row_table(plan["changes"])}
            options.append(plan)
        return {**data, "transfer": {**view, "options": options}}
    return data


def _model_tool_output(tool_reference: str, output: JsonValue) -> JsonValue:
    if tool_reference == "load_skill@1":
        return _skill_observation(LoadedSkill.model_validate(output))
    if tool_reference == "delegate_agent@2" and isinstance(output, dict):
        typed_output = output.get("typed_output")
        if (
            output.get("agent_id") == "assignment"
            and output.get("resolved_action") == "assignment.analyze_workload"
            and isinstance(typed_output, dict)
        ):
            typed_output = _workload_table(typed_output)
            output = {**output, "typed_output": typed_output}
        if (
            output.get("agent_id") == "planning"
            and output.get("resolved_action") == "planning.explain"
            and isinstance(typed_output, dict)
            and ("exploration" in typed_output or "simulation" in typed_output)
        ):
            if (
                isinstance(typed_output.get("public_summary"), str)
                and output.get("summary") == typed_output["public_summary"]
            ):
                typed_output = {k: v for k, v in typed_output.items() if k != "public_summary"}
            exploration = typed_output.get("exploration")
            if isinstance(exploration, dict):
                # Nested checks stay attached to their trial, in move index order.
                compact: dict[str, JsonValue] = {
                    k: _row_table(v) if k in {"candidates", "trials"} else v
                    for k, v in exploration.items()
                }
                typed_output = dict(typed_output)
                typed_output["exploration"] = compact
            output = {**output, "typed_output": typed_output}
        if isinstance(typed_output, dict) and "planning_review" in typed_output:
            evidence = output.get("evidence")
            output = {
                **output,
                "typed_output": {
                    key: value for key, value in typed_output.items() if key != "planning_review"
                },
            }
            if isinstance(evidence, list):
                output["evidence"] = [
                    ref
                    for ref in evidence
                    if not isinstance(ref, dict)
                    or ref.get("resource_type") != REVIEW_SIGNAL_RESOURCE
                ]
    return without_runtime_versions(output)


def _observation_message(observations: list[dict[str, JsonValue]]) -> ToolItem:
    return ToolItem(
        kind="message",
        role="user",
        content=json.dumps(
            {"kind": "COMPACTED_TOOL_OBSERVATIONS", "observations": observations},
            ensure_ascii=False,
            separators=(",", ":"),
        ),
    )


def model_history_bytes(items: tuple[ToolItem, ...]) -> int:
    """Measure UTF-8 bytes of the model-facing items, including JSON framing."""
    return sum(len(item.model_dump_json(exclude_none=True).encode()) + 1 for item in items)


@dataclass(frozen=True, slots=True)
class _CompactRead:
    observation: dict[str, JsonValue]
    payloads: tuple[PayloadReference, ...]
    omitted_evidence: tuple[ContextReference, ...]


def _compact_read(
    call: ToolCall,
    observation: ContextReadObservation,
    args_ref: PayloadReference,
    result_ref: PayloadReference,
    arguments: ToolArgumentsPayload,
    result: ToolResultPayload,
) -> _CompactRead:
    selected = {entity.selected_ref_id for entity in observation.entities}
    refs = sorted(observation.context_refs, key=lambda ref: ref.ref_id not in selected)[:4]
    kept = {ref.ref_id for ref in refs}
    data: dict[str, JsonValue] = {
        "call_id": call.call_id,
        "tool": call.name,
        "arguments": {
            name: value
            for name, value in call.arguments.items()
            if name in {"query", "reference", "sections"}
        },
        "outcome": observation.outcome,
        "context_refs": [
            {
                "ref_id": str(ref.ref_id),
                "resource_type": ref.resource_type,
                "resource_id": str(ref.resource_id),
                "version": ref.version,
            }
            for ref in refs
        ],
        "facts": [
            {"ref_id": str(fact.ref_id), "field": fact.field, "value": fact.value}
            for fact in observation.facts
            if fact.ref_id in kept
        ],
    }
    if observation.entities:
        data["entities"] = [
            entity.model_dump(
                mode="json", include={"resolution", "selected_ref_id"}, exclude_none=True
            )
            for entity in observation.entities
        ]
    if observation.coverage:
        data["coverage"] = [
            coverage.model_dump(mode="json", exclude={"query_fingerprint"}, exclude_none=True)
            for coverage in observation.coverage
        ]
    if observation.gaps:
        data["gaps"] = [gap.model_dump(mode="json") for gap in observation.gaps]
    if len(refs) != len(observation.context_refs):
        data["omitted_context_refs"] = len(observation.context_refs) - len(refs)
    if observation.source_content_refs:
        data["source_text_omitted"] = True
    return _CompactRead(
        data,
        (args_ref, result_ref),
        (
            *arguments.references,
            *(ref for ref in result.references if ref.reference_id not in kept),
        ),
    )


@dataclass(frozen=True, slots=True)
class _CurrentHistory:
    items: tuple[ToolItem, ...]
    compacted_ids: tuple[str, ...]
    refs: tuple[PayloadReference, ...]
    evidence: tuple[ContextReference, ...]


def _canonical_evidence(evidence: list[ContextReference]) -> tuple[ContextReference, ...]:
    unique_evidence: dict[UUID, ContextReference] = {}
    for index, ref in enumerate(evidence):
        original = unique_evidence.setdefault(ref.reference_id, ref)
        if not original.same_observation(ref):
            raise _Stop("HISTORY_INVALID")
        # Keep occurrence counts for compaction without refreshing the timestamp.
        evidence[index] = original
    return tuple(unique_evidence.values())


# Never copy arbitrary keys or labels from a tool payload into telemetry.
_WORK_TYPES = frozenset(
    {"TASK", "PROJECT", "BLOCKER", "DEPENDENCY", "ACCEPTANCE_CRITERION", "RISK_CONTEXT"}
)


def _work_rows(items: tuple[ToolItem, ...]) -> Counter[str]:
    counts: Counter[str] = Counter()
    for item in items:
        if item.kind != "tool_result" or not isinstance(item.content, dict):
            continue
        if item.content.get("agent_id") != "work_intelligence":
            continue
        data = item.content.get("typed_output")
        if not isinstance(data, dict):
            continue
        for key, resource in (("task_table", "TASK"), ("dependency_table", "DEPENDENCY")):
            table = data.get(key)
            if isinstance(table, dict) and isinstance(entries := table.get("rows"), list):
                counts[resource] += len(entries)
        rows = data.get("evidence")
        if isinstance(rows, list):
            for row in rows:
                kind = row.get("resource_type") if isinstance(row, dict) else None
                if isinstance(kind, str) and kind in _WORK_TYPES:
                    counts[kind] += 1
    return counts


def _summarize_current(
    diagnostics: HistoryDiagnostics, history: _CurrentHistory, original_refs: int
) -> None:
    diagnostics.compacted_calls = len(history.compacted_ids)
    assert diagnostics.current is not None
    diagnostics.omitted_evidence = original_refs - diagnostics.current.evidence_refs
    work = risk = 0
    delegated = {
        item.call.call_id
        for item in history.items
        if item.call and item.call.name == "delegate_agent"
    }
    for item in history.items:
        if (
            item.kind == "tool_result"
            and item.call_id in delegated
            and isinstance(item.content, dict)
        ):
            if item.content.get("agent_id") == "work_intelligence":
                work += model_history_bytes((item,))
            elif item.content.get("agent_id") == "risk":
                risk += model_history_bytes((item,))
    diagnostics.work_bytes = work
    diagnostics.risk_bytes = risk


def _history_items(
    units: list[tuple[int, tuple[ToolItem, ...]]],
    *,
    limits: HistoryLimits,
    diagnostics: HistoryDiagnostics,
    compactable: dict[str, _CompactRead],
    refs: list[PayloadReference],
    evidence: list[ContextReference],
    request_fits: HistoryFit | None,
    has_prior: bool,
    reduce_delegations: HistoryReducer | None = None,
) -> _CurrentHistory:
    """Compact oldest complete groups until the model view fits all three budgets."""
    groups = [group for _, group in sorted(units, key=lambda unit: unit[0])]
    payload_counts, evidence_counts = Counter(refs), Counter(evidence)
    compacted: dict[int, tuple[str, ...]] = {}

    def render() -> _CurrentHistory:
        items: list[ToolItem] = []
        observations: list[dict[str, JsonValue]] = []
        for index, group in enumerate(groups):
            if index in compacted:
                observations.extend(
                    compactable[call_id].observation for call_id in compacted[index]
                )
                continue
            if observations:
                items.append(_observation_message(observations))
                observations = []
            items.extend(group)
        if observations:
            items.append(_observation_message(observations))
        return _CurrentHistory(
            items=tuple(items),
            compacted_ids=tuple(call_id for ids in compacted.values() for call_id in ids),
            refs=tuple(ref for ref, count in payload_counts.items() if count > 0),
            evidence=tuple(ref for ref, count in evidence_counts.items() if count > 0),
        )

    def fits(history: _CurrentHistory) -> bool:
        def measure() -> bool | RequestCapacity:
            assert request_fits is not None
            return request_fits(history.items, bool(history.compacted_ids), has_prior)

        diagnostics.current = diagnostics.check(
            items=len(history.items),
            payload_refs=len(history.refs),
            evidence_refs=len(history.evidence),
            history_bytes=model_history_bytes(history.items),
            measure=measure if request_fits else None,
        )
        return not diagnostics.current.reasons

    history = render()
    initial_rows = _work_rows(history.items)
    initial_fits = fits(history)
    diagnostics.initial = diagnostics.current

    def selected(candidate: _CurrentHistory) -> _CurrentHistory:
        visible = _work_rows(candidate.items)
        diagnostics.visible_work_rows = dict(visible)
        diagnostics.omitted_work_rows = dict(initial_rows - visible)
        return candidate

    if initial_fits:
        return selected(history)
    original = history
    for index, group in enumerate(groups):
        ids = tuple(item.call.call_id for item in group if item.call is not None)
        if not ids or any(call_id not in compactable for call_id in ids):
            continue
        compacted[index] = ids
        for call_id in ids:
            read = compactable[call_id]
            payload_counts.subtract(read.payloads)
            evidence_counts.subtract(read.omitted_evidence)
        history = render()
        if fits(history):
            return selected(history)
    last = history
    if reduce_delegations is not None and len(history.items) <= limits.max_items:
        # Retry only the ephemeral view. Never reload payloads or repeat a tool.
        # Keep the existing path summaries when they fit. For tighter budgets
        # try tables with the original read pairs before the reduced read view.
        options: list[tuple[_CurrentHistory, HistoryEncoding | None]] = [(history, None)]
        for encoding in ("table_with_paths", "table"):
            if original is not history:
                options.append((original, encoding))
            options.append((history, encoding))
        # Discard optional analysis before removing any evidence rows.
        options.append((history, "evidence_only"))
        for base, mode in options:
            if len(base.items) > limits.max_items:
                continue
            compact, _ = reduce_delegations(base.items, mode)
            if compact != base.items and compact != last.items:
                last = _CurrentHistory(compact, base.compacted_ids, base.refs, base.evidence)
                if fits(last):
                    return selected(last)
        # Omissions and shared fields can make smaller row sets larger. Sample
        # both extremes and evenly spaced interior limits, without binary pruning.
        if any(
            sum(item.call is not None and item.call.name == "delegate_agent" for item in group) > 1
            for group in groups
        ):
            raise _Stop("HISTORY_LIMIT")
        high = min(len(evidence), limits.max_references)
        probes = min(high, 12)
        best = None
        for i in range(probes):
            limit = high - i * (high - 1) // max(1, probes - 1)
            items, dropped = reduce_delegations(history.items, limit)
            if not dropped:
                continue
            counts = Counter({ref.reference_id: n for ref, n in evidence_counts.items()})
            counts.subtract(ref.reference_id for ref in dropped)
            candidate = _CurrentHistory(
                items,
                history.compacted_ids,
                history.refs,
                tuple(ref for ref in history.evidence if counts[ref.reference_id] > 0),
            )
            last = candidate
            if fits(candidate) and (best is None or len(dropped) < best[0]):
                best = (len(dropped), candidate, diagnostics.current)
        if best is not None:
            _, candidate, diagnostics.current = best
            return selected(candidate)
    _summarize_current(diagnostics, selected(last), len(evidence_counts))
    raise _Stop("HISTORY_LIMIT")


@dataclass(frozen=True, slots=True)
class _PriorHistory:
    current: _CurrentHistory
    items: tuple[ToolItem, ...]
    payloads: tuple[PayloadReference, ...]
    evidence: tuple[ContextReference, ...]
    read_refs: tuple[ContextReference, ...]
    omitted: int


def _prior_read_refs(message: MessagePayload) -> tuple[ContextReference, ...]:
    """Offer only unambiguous versioned targets, never IDs parsed from chat text."""
    output = (message.verified_publication or {}).get("output")
    if not isinstance(output, dict) or not output.get("blocks"):
        return ()
    result: list[ContextReference] = []
    for kind in ("PROJECT", "TASK"):
        # Exploration and Work can describe the same project with different
        # reference IDs and fingerprints. Both bindings have been checked.
        matches = [ref for ref in message.references if ref.resource_type.upper() == kind]
        if len({(ref.resource_id, ref.version) for ref in matches}) != 1:
            continue
        if any(ref.version is None or not ref.freshness_required for ref in matches):
            continue
        result.append(next((ref for ref in matches if ref.resource_type == kind), matches[0]))
    return tuple(result)


def _root_records(
    scope: RunScope, records: tuple[SessionRecord, ...], checkpoint: ToolLoopCheckpoint
) -> list[SessionRecord]:
    ordered: list[SessionRecord] = []
    seen_events: dict[UUID, SessionRecord] = {}
    for record in records:
        record = SessionRecord.model_validate(record)
        if record.scope != scope:
            raise _Stop("HISTORY_INVALID")
        previous = seen_events.get(record.event_id)
        if previous is not None:
            if previous != record:
                raise _Stop("HISTORY_INVALID")
            continue
        if record.sequence != len(ordered) + 1:
            raise _Stop("HISTORY_INVALID")
        ordered.append(record)
        seen_events[record.event_id] = record
    if checkpoint.sequence > len(ordered):
        raise _Stop("HISTORY_INVALID")
    # Child headers remain in the ordered recovery stream, but child
    # transcript bodies must never become the root model conversation.
    return [record for record in ordered if record.agent_run_id is None]


def _record_batch_member(
    requested: SessionRecord,
    args: ToolArgumentsPayload,
    delegation_groups: dict[UUID, list[ToolCall]],
    batch_positions: set[tuple[UUID, int]],
    incomplete_batches: set[UUID],
    waiting: bool,
    terminal: SessionRecord | None,
) -> None:
    batch, desc, args_ref = args.batch, requested.invocation, requested.payload_ref
    assert desc and batch and args_ref
    invocation_id = desc.invocation_id
    if desc.tool_reference == "delegate_agent@2":
        if terminal and terminal.settlement and terminal.settlement.status == "REJECTED":
            raise _Stop("TOOL_RECONCILIATION_REQUIRED")
        members = delegation_groups.setdefault(batch.id, [])
        if (
            batch.delegation is None
            or requested.correlation_id != batch.id
            or batch.index != len(members)
            or batch.delegation.allocation_id != uuid5(invocation_id, "child-budget")
        ):
            raise _Stop("HISTORY_INVALID", args_ref)
        members.append(
            ToolCall(name="delegate_agent", call_id=desc.call_id, arguments=args.arguments)
        )
    elif batch.delegation is not None:
        raise _Stop("HISTORY_INVALID", args_ref)
    position = (batch.id, batch.index)
    if position in batch_positions or waiting:
        raise _Stop("HISTORY_INVALID", args_ref)
    batch_positions.add(position)
    if terminal is None:
        incomplete_batches.add(batch.id)


class SessionHistory:
    def __init__(self, payloads: HistoryPayloadPort, *, now: Callable[[], datetime] | None = None):
        self.payloads = payloads
        self.now = now or (lambda: datetime.now(UTC))

    @staticmethod
    async def _skill_access(
        scope: RunScope, pins: tuple[VersionPin, ...], access: SkillPinAccessPort | None
    ) -> None:
        if not pins:
            return
        if access is None:
            raise _Stop("CONTEXT_UNAVAILABLE")
        try:
            verdict = RevalidatedSkills.model_validate(await access.revalidate_skills(scope, pins))
        except Exception:
            raise _Stop("CONTEXT_UNAVAILABLE") from None
        if verdict.pins != pins:
            raise _Stop("HISTORY_INVALID")
        if not verdict.allowed:
            raise _Stop("CONTEXT_REVOKED")
        if not verdict.fresh:
            raise _Stop("CONTEXT_STALE")

    @staticmethod
    async def _access(
        scope: RunScope, refs: tuple[HistoryReference, ...], access: ContextAccessPort
    ) -> None:
        if any(ref.organization_id != scope.organization_id for ref in refs):
            raise _Stop("HISTORY_INVALID")
        try:
            verdict = RevalidatedContext.model_validate(await access.revalidate(scope, refs))
        except Exception:
            raise _Stop("CONTEXT_UNAVAILABLE") from None
        if verdict.references != refs:
            raise _Stop("HISTORY_INVALID")
        if not verdict.allowed:
            raise _Stop("CONTEXT_REVOKED")
        if not verdict.fresh:
            raise _Stop("CONTEXT_STALE")

    async def _read[T: BaseModel](
        self, scope: RunScope, ref: PayloadReference, schema: type[T], access: ContextAccessPort
    ) -> T:
        await self._access(scope, (ref,), access)
        if ref.expires_at <= self.now():
            raise _Stop("CONTEXT_EXPIRED", ref)
        try:
            body = await self.payloads.get_payload(scope, ref)
            payload = schema.model_validate(body)
            if isinstance(payload, ToolArgumentsPayload):
                _visible_value(payload.arguments)
            elif isinstance(payload, ToolResultPayload):
                _visible_value(payload.output)
            elif isinstance(payload, ContextPayload):
                _visible_value(payload.content)
        except _Stop:
            raise
        except ValueError as exc:
            raise _Stop(
                "CONTEXT_EXPIRED" if str(exc) == "CONTEXT_EXPIRED" else "HISTORY_INVALID", ref
            ) from None
        except Exception:
            raise _Stop("CONTEXT_UNAVAILABLE", ref) from None
        return payload

    async def _prior_history(
        self,
        scope: RunScope,
        prior_turns: tuple[PriorTurn, ...],
        *,
        current: _CurrentHistory,
        limits: HistoryLimits,
        max_bytes: int,
        diagnostics: HistoryDiagnostics,
        access: ContextAccessPort,
        gaps: list[HistoryGap],
        request_fits: HistoryFit | None,
        offer_prior_reads: bool,
        reduce_delegations: HistoryReducer | None,
    ) -> _PriorHistory:
        for prior in prior_turns:
            if (
                (
                    prior.scope.organization_id,
                    prior.scope.membership_id,
                    prior.scope.conversation_id,
                )
                != (scope.organization_id, scope.membership_id, scope.conversation_id)
                or prior.scope.turn_id == scope.turn_id
                or prior.scope.orchestration_run_id == scope.orchestration_run_id
            ):
                raise _Stop("HISTORY_INVALID")
        remaining_items = limits.max_items - len(current.items)
        remaining_refs = limits.max_references - len(current.refs) - len(current.evidence)
        assert diagnostics.current is not None and diagnostics.current.history_bytes is not None
        remaining_bytes = max_bytes - diagnostics.current.history_bytes
        retained: list[tuple[tuple[ToolItem, ToolItem], tuple[PayloadReference, ...]]] = []
        evidence: dict[UUID, ContextReference] = {}
        read_refs: tuple[ContextReference, ...] = ()
        omitted = 0
        for index, prior in enumerate(reversed(prior_turns)):
            # Preflight before reading prior payloads. Only lower bounds are known.
            total_items = limits.max_items - remaining_items + 2
            payload_count = len(current.refs) + 2 * (len(retained) + 1)
            evidence_count = len(current.evidence) + len(evidence)
            if remaining_items < 2 or remaining_refs < 2 or remaining_bytes <= 0:
                diagnostics.prior = diagnostics.check(
                    items=total_items,
                    payload_refs=payload_count,
                    evidence_refs=evidence_count,
                    history_bytes=max_bytes - remaining_bytes,
                    preflight=True,
                )
                omitted = len(prior_turns) - index
                break
            try:
                user = await self._read(prior.scope, prior.request_ref, MessagePayload, access)
                final = await self._read(prior.scope, prior.response_ref, MessagePayload, access)
                if user.role != "user" or final.role != "assistant":
                    raise _Stop("HISTORY_INVALID")
                payloads = (prior.request_ref, prior.response_ref)
                sources = _canonical_evidence(
                    [*user.references, *final.references, *final.inherited_references]
                )
                bindings = (*payloads, *sources)
                await self._access(prior.scope, bindings, access)
                if any(ref.expires_at <= self.now() for ref in payloads):
                    raise _Stop("CONTEXT_EXPIRED")
            except _Stop as stop:
                gaps.append(HistoryGap(reason=stop.code, payload_ref=stop.ref))
                continue
            new_sources = tuple(ref for ref in sources if ref.reference_id not in evidence)
            if any(
                not evidence[ref.reference_id].same_observation(ref)
                for ref in sources
                if ref.reference_id in evidence
            ):
                raise _Stop("HISTORY_INVALID")
            targets = _prior_read_refs(final) if offer_prior_reads and index == 0 else ()
            cost = len(payloads) + len(new_sources)
            if cost > remaining_refs:
                diagnostics.prior = diagnostics.check(
                    items=total_items,
                    payload_refs=payload_count,
                    evidence_refs=evidence_count + len(new_sources),
                    history_bytes=None,
                    preflight=True,
                )
                omitted = len(prior_turns) - index
                break
            text = _prior_response_text(final)
            # Preserve the conversation pair if only the optional IDs exceed budget.
            for offered in (targets, ()) if targets else ((),):
                content = text
                if offered:
                    content += "\n" + json.dumps(
                        {
                            "prior_read_refs": {
                                ref.resource_type.upper(): str(ref.reference_id) for ref in offered
                            }
                        }
                    )
                pair = (
                    ToolItem(kind="message", role="user", content=user.text),
                    ToolItem(kind="message", role="assistant", content=content),
                )
                size = model_history_bytes(pair)

                def measure(
                    items: tuple[ToolItem, ...] = current.items,
                    pair: tuple[ToolItem, ToolItem] = pair,
                    compacted: bool = bool(current.compacted_ids),
                ) -> bool | RequestCapacity:
                    assert request_fits is not None
                    return request_fits(
                        (
                            *pair,
                            *(item for group, _ in reversed(retained) for item in group),
                            *items,
                        ),
                        compacted,
                        len(retained) + 1 < len(prior_turns),
                    )

                diagnostics.prior = diagnostics.check(
                    items=total_items,
                    payload_refs=payload_count,
                    evidence_refs=evidence_count + len(new_sources),
                    history_bytes=max_bytes - remaining_bytes + size,
                    measure=measure if request_fits else None,
                )
                if (
                    diagnostics.prior.reasons
                    and index == 0
                    and not offered
                    and reduce_delegations is not None
                    and diagnostics.visible_work_rows
                    and not diagnostics.omitted_work_rows
                ):
                    # Before omitting the latest published pair, try one lossless row
                    # encoding. Do not restore previously omitted data or alter access.
                    compact, dropped = reduce_delegations(current.items, "table")
                    saved = model_history_bytes(current.items) - model_history_bytes(compact)
                    if (
                        not dropped
                        and saved > 0
                        and len(compact) == len(current.items)
                        and _work_rows(compact) == diagnostics.visible_work_rows
                    ):
                        check = diagnostics.check(
                            items=total_items,
                            payload_refs=payload_count,
                            evidence_refs=evidence_count + len(new_sources),
                            history_bytes=max_bytes - remaining_bytes + size - saved,
                            measure=partial(measure, compact) if request_fits else None,
                        )
                        if not check.reasons:
                            current = _CurrentHistory(
                                compact, current.compacted_ids, current.refs, current.evidence
                            )
                            remaining_bytes += saved
                            diagnostics.prior = check
                            diagnostics.current = diagnostics.check(
                                items=len(compact),
                                payload_refs=len(current.refs),
                                evidence_refs=len(current.evidence),
                                history_bytes=model_history_bytes(compact),
                            )
                if not diagnostics.prior.reasons:
                    if offered:
                        read_refs = offered
                    break
            else:
                omitted = len(prior_turns) - index
                break
            retained.append((pair, payloads))
            remaining_items -= len(pair)
            remaining_bytes -= size
            remaining_refs -= cost
            evidence.update((ref.reference_id, ref) for ref in new_sources)
        if omitted:
            gaps.append(HistoryGap(reason="HISTORY_LIMIT"))
        return _PriorHistory(
            current,
            tuple(item for pair, _ in reversed(retained) for item in pair),
            tuple(ref for _, payloads in reversed(retained) for ref in payloads),
            tuple(evidence.values()),
            read_refs,
            len(prior_turns) - len(retained),
        )

    async def project(
        self,
        scope: RunScope,
        records: tuple[SessionRecord, ...],
        *,
        access: ContextAccessPort,
        limits: HistoryLimits,
        checkpoint: ToolLoopCheckpoint,
        prior_turns: tuple[PriorTurn, ...] = (),
        offer_prior_reads: bool = False,
        skill_access: SkillPinAccessPort | None = None,
        compactable_tools: frozenset[str] = frozenset(),
        available_input_bytes: int | None = None,
        request_fits: HistoryFit | None = None,
        reduce_delegations: HistoryReducer | None = None,
        delegation_view: Callable[
            [RunScope, InvocationDescriptor, ToolResultPayload, JsonValue], JsonValue
        ]
        | None = None,
    ) -> ModelHistory:
        """Return READY only when every retained pair/payload passed current gates."""
        checkpoint = ToolLoopCheckpoint.model_validate(checkpoint)
        limits = HistoryLimits.model_validate(limits)
        refs: list[PayloadReference] = []
        evidence: list[ContextReference] = []
        inherited: list[ContextReference] = []
        skills: list[VersionPin] = []
        gaps: list[HistoryGap] = []
        pending_call: InvocationDescriptor | None = None
        pending_wait = checkpoint.pending_wait
        diagnostics = HistoryDiagnostics(limits=limits, records=len(records))
        common = _HistoryPins(
            diagnostics=diagnostics,
            catalog_fingerprint=checkpoint.catalog_fingerprint,
            prompt_version=checkpoint.prompt_version,
            tool_versions=checkpoint.tool_versions,
        )
        units: list[tuple[int, tuple[ToolItem, ...]]] = []
        compactable_calls: dict[str, _CompactRead] = {}
        try:
            diagnostics.scan_limit_exceeded = len(records) > limits.max_records
            if checkpoint.scope != scope or diagnostics.scan_limit_exceeded:
                raise _Stop("HISTORY_INVALID" if checkpoint.scope != scope else "HISTORY_LIMIT")
            diagnostics.stage = "validate"
            ordered = _root_records(scope, records, checkpoint)
            requests: dict[UUID, SessionRecord] = {}
            terminals: dict[UUID, SessionRecord] = {}
            waits: dict[UUID, SessionRecord] = {}
            call_ids: set[str] = set()
            resumed_waits: set[UUID] = set()
            for record in ordered:
                if (
                    record.kind == "continuation.received"
                    and record.correlation_id is not None
                    and record.causation_id is not None
                    and record.event_id == uuid5(record.correlation_id, "canonical-completion")
                ):
                    resumed_waits.add(record.correlation_id)
                desc = record.invocation
                if record.kind == "tool.requested":
                    assert desc is not None
                    if desc.invocation_id in requests or desc.call_id in call_ids:
                        raise _Stop("HISTORY_INVALID")
                    if not any(
                        p.reference == desc.tool_reference and p.version == desc.tool_version
                        for p in checkpoint.tool_versions
                    ):
                        raise _Stop("HISTORY_INVALID")
                    requests[desc.invocation_id] = record
                    call_ids.add(desc.call_id)
                elif record.settlement is not None:
                    assert desc is not None
                    original = requests.get(desc.invocation_id)
                    if (
                        original is None
                        or original.invocation != desc
                        or desc.invocation_id in terminals
                    ):
                        raise _Stop("HISTORY_INVALID")
                    if record.settlement.wait_ref is not None:
                        wait = record.settlement.wait_ref
                        if wait.scope != scope or wait.source_invocation_id != desc.invocation_id:
                            raise _Stop("HISTORY_INVALID")
                        earlier = waits.get(desc.invocation_id)
                        if earlier is not None:
                            assert earlier.settlement is not None
                            old_wait = earlier.settlement.wait_ref
                            if (
                                old_wait is None
                                or old_wait.wait_id not in resumed_waits
                                or old_wait.wait_id == wait.wait_id
                            ):
                                raise _Stop("HISTORY_INVALID")
                            if pending_wait == old_wait:
                                pending_wait = wait
                        waits[desc.invocation_id] = record
                    else:
                        terminals[desc.invocation_id] = record
            # Recover pending identity before touching expiring bodies. Even a
            # stopped projection must retain its wait and active arguments ref.
            if pending_wait is not None and pending_wait.source_invocation_id in terminals:
                pending_wait = None
            unsettled = [record for key, record in requests.items() if key not in terminals]
            pending_refs: list[PayloadReference] = []
            for requested in unsettled:
                ref = requested.payload_ref
                if ref is None or ref.organization_id != scope.organization_id:
                    raise _Stop("HISTORY_INVALID")
                pending_refs.append(ref)
            refs.extend(pending_refs)
            if len(unsettled) > 1:
                if pending_wait is not None or any(key not in terminals for key in waits):
                    raise _Stop("HISTORY_INVALID")
                positions: list[ToolBatchPosition] = []
                for ref in pending_refs:
                    args = await self._read(scope, ref, ToolArgumentsPayload, access)
                    if args.batch is None:
                        raise _Stop("HISTORY_INVALID", ref)
                    positions.append(args.batch)
                if len({position.id for position in positions}) != 1 or len(
                    {position.index for position in positions}
                ) != len(positions):
                    raise _Stop("HISTORY_INVALID")
                if not all(position.delegation for position in positions):
                    raise _Stop("TOOL_RECONCILIATION_REQUIRED")
            if unsettled:
                requested = unsettled[0]
                assert requested.invocation is not None
                pending_call = requested.invocation
                waiting = waits.get(pending_call.invocation_id)
                if waiting is not None:
                    assert waiting.settlement is not None
                    logged_wait = waiting.settlement.wait_ref
                    if pending_wait is not None and pending_wait != logged_wait:
                        raise _Stop("HISTORY_INVALID")
                    pending_wait = logged_wait
            await self._skill_access(scope, checkpoint.skill_versions, skill_access)
            # context.selected is a complete selected-context snapshot, not a
            # delta. Superseded snapshots are never fetched (even after expiry).
            latest_context = max(
                (r.sequence for r in ordered if r.kind == "context.selected"), default=-1
            )
            message_refs: set[UUID] = set()
            for record in ordered:
                ref = record.payload_ref
                if ref is None:
                    continue
                if record.kind in {
                    "turn.started",
                    "continuation.received",
                    "model.completed",
                    "turn.completed",
                }:
                    if ref.payload_id in message_refs:
                        continue
                    message = await self._read(scope, ref, MessagePayload, access)
                    expected = (
                        "assistant"
                        if record.kind in {"model.completed", "turn.completed"}
                        else "user"
                    )
                    if message.role != expected:
                        raise _Stop("HISTORY_INVALID", ref)
                    refs.append(ref)
                    evidence.extend(message.references)
                    inherited.extend(message.inherited_references)
                    units.append(
                        (
                            record.sequence,
                            (ToolItem(kind="message", role=message.role, content=message.text),),
                        )
                    )
                    message_refs.add(ref.payload_id)
                elif record.kind == "context.selected" and record.sequence == latest_context:
                    payload = await self._read(scope, ref, ContextPayload, access)
                    refs.append(ref)
                    evidence.extend(payload.references)
                    text = json.dumps(
                        dict(kind=payload.category, content=payload.content), ensure_ascii=False
                    )
                    units.append(
                        (record.sequence, (ToolItem(kind="message", role="user", content=text),))
                    )
            if (
                checkpoint.objective_ref is not None
                and checkpoint.objective_ref.payload_id not in message_refs
            ):
                objective = await self._read(
                    scope, checkpoint.objective_ref, MessagePayload, access
                )
                if objective.role != "user":
                    raise _Stop("HISTORY_INVALID", checkpoint.objective_ref)
                refs.append(checkpoint.objective_ref)
                evidence.extend(objective.references)
                units.append((0, (ToolItem(kind="message", role="user", content=objective.text),)))
            if checkpoint.working_plan_ref is not None:
                plan = await self._read(scope, checkpoint.working_plan_ref, ContextPayload, access)
                if plan.category != "WORKING_PLAN":
                    raise _Stop("HISTORY_INVALID", checkpoint.working_plan_ref)
                refs.append(checkpoint.working_plan_ref)
                evidence.extend(plan.references)
                units.append(
                    (
                        len(records) + 1,
                        (
                            ToolItem(
                                kind="message",
                                role="user",
                                content=json.dumps(
                                    {"kind": "WORKING_PLAN", "content": plan.content}
                                ),
                            ),
                        ),
                    )
                )
            batches: dict[UUID, list[tuple[int, int, ToolItem, ToolItem]]] = {}
            batch_positions: set[tuple[UUID, int]] = set()
            incomplete_batches: set[UUID] = set()
            delegation_groups: dict[UUID, list[ToolCall]] = {}
            pending_group: tuple[ToolCall, ...] = ()
            for invocation_id, requested in requests.items():
                desc = requested.invocation
                args_ref = requested.payload_ref
                assert desc is not None and args_ref is not None
                args = await self._read(scope, args_ref, ToolArgumentsPayload, access)
                refs.append(args_ref)
                evidence.extend(args.references)
                terminal = terminals.get(invocation_id)
                batch = args.batch
                if batch is not None:
                    _record_batch_member(
                        requested,
                        args,
                        delegation_groups,
                        batch_positions,
                        incomplete_batches,
                        invocation_id in waits,
                        terminal,
                    )
                if terminal is None:
                    continue
                settlement = terminal.settlement
                assert settlement is not None
                output: JsonValue
                result = None
                if settlement.context_failure is not None:
                    raise _Stop(settlement.context_failure)
                result_ref = settlement.payload_ref
                if result_ref is not None:
                    result = await self._read(scope, result_ref, ToolResultPayload, access)
                    refs.append(result_ref)
                    evidence.extend(result.references)
                    output = _model_tool_output(desc.tool_reference, result.output)
                    if delegation_view is not None and desc.tool_reference == "delegate_agent@2":
                        output = delegation_view(scope, desc, result, output)
                    if result.loaded_skill is not None:
                        if result.loaded_skill not in checkpoint.skill_versions:
                            raise _Stop("HISTORY_INVALID")
                        skills.append(result.loaded_skill)
                else:
                    output = {"status": settlement.status, "safe_code": settlement.safe_code}
                arguments = args.arguments
                if desc.tool_reference == "load_skill@1":
                    selector = arguments.get("skill_ref")
                    if isinstance(selector, str):
                        arguments = {**arguments, "skill_ref": selector.partition("@")[0]}
                call_item = ToolItem(
                    kind="tool_call",
                    call=ToolCall(
                        call_id=desc.call_id,
                        name=desc.tool_reference.rsplit("@", 1)[0].replace(".", "__"),
                        arguments=arguments,
                    ),
                )
                if (
                    result is not None
                    and result_ref is not None
                    and result.loaded_skill is None
                    and desc.tool_reference in compactable_tools
                    and invocation_id not in waits
                ):
                    try:
                        observation = ContextReadObservation.model_validate(result.output)
                    except ValidationError:
                        observation = None  # Older output shapes stay in their native pair.
                    if observation is not None:
                        if (
                            observation.scope != scope
                            or observation.invocation_id != invocation_id
                            or observation.tool_reference != desc.tool_reference
                            or observation.tool_version != desc.tool_version
                        ):
                            raise _Stop("HISTORY_INVALID", result_ref)
                        assert call_item.call is not None
                        compactable_calls[desc.call_id] = _compact_read(
                            call_item.call, observation, args_ref, result_ref, args, result
                        )
                result_item = ToolItem(kind="tool_result", call_id=desc.call_id, content=output)
                if batch is None:
                    units.append((requested.sequence, (call_item, result_item)))
                else:
                    batches.setdefault(batch.id, []).append(
                        (batch.index, requested.sequence, call_item, result_item)
                    )
            for group_id, members in delegation_groups.items():
                if len(members) != 2 or sum(key == group_id for key, _ in batch_positions) != 2:
                    raise _Stop("HISTORY_INVALID")
                if group_id in incomplete_batches:
                    pending_group = tuple(members)
            for batch_id, entries in batches.items():
                if batch_id in incomplete_batches:
                    continue
                entries.sort(key=lambda entry: entry[0])
                sequence = min(entry[1] for entry in entries)
                calls = tuple(entry[2] for entry in entries)
                results = tuple(entry[3] for entry in entries)
                units.append((sequence, calls + results))
            if (
                checkpoint.pending_invocation_id is not None
                and checkpoint.pending_invocation_id not in requests
            ):
                raise _Stop("HISTORY_INVALID")
            current_refs = tuple(dict.fromkeys(refs))
            # Replayed replies consume the same reference budget, but inherited
            # sources cannot supply a new citation on their own.
            direct_ids = {ref.reference_id for ref in evidence}
            evidence.extend(inherited)
            current_evidence = _canonical_evidence(evidence)
            max_bytes = limits.max_bytes
            if pending_call is not None or pending_wait is not None:
                request_fits = None
                reduce_delegations = None
            elif available_input_bytes is not None:
                diagnostics.input_limit_bytes = max(0, available_input_bytes)
                diagnostics.method = "byte_bound"
                max_bytes = min(max_bytes, diagnostics.input_limit_bytes)
            diagnostics.effective_limit_bytes = max_bytes
            if request_fits is not None:
                diagnostics.method = "callback"
                await self._access(scope, (*current_refs, *current_evidence), access)
            diagnostics.stage = "current"
            current = _history_items(
                units,
                limits=limits,
                diagnostics=diagnostics,
                compactable=compactable_calls,
                request_fits=request_fits,
                has_prior=bool(prior_turns),
                reduce_delegations=reduce_delegations,
                refs=refs,
                evidence=evidence,
            )
            await self._access(scope, (*current_refs, *current_evidence), access)
            # Same-conversation pairs share the budget. Prefer the current turn and
            # then the newest complete prior turns.
            prior = await self._prior_history(
                scope,
                prior_turns,
                offer_prior_reads=offer_prior_reads,
                current=current,
                diagnostics=diagnostics,
                request_fits=request_fits,
                limits=limits,
                max_bytes=max_bytes,
                access=access,
                gaps=gaps,
                reduce_delegations=reduce_delegations,
            )
            current = prior.current
            _summarize_current(diagnostics, current, len(current_evidence))
            diagnostics.omitted_prior_turns = prior.omitted
            diagnostics.prior_gaps = tuple(dict.fromkeys(gap.reason for gap in gaps))
            if prior.omitted:
                diagnostics.stage = "prior"
            refs = [*current.refs, *prior.payloads]
            evidence = [ref for ref in current.evidence if ref.reference_id in direct_ids]
            items = (*prior.items, *current.items)
            # The model can see both turns. Check their combined bindings after
            # loading all payloads, without promoting prior sources to current tools.
            combined = _canonical_evidence([*current_evidence, *prior.evidence])
            await self._access(scope, (*current_refs, *combined), access)
            for ref in (*current_refs, *prior.payloads):
                if ref.expires_at <= self.now():
                    raise _Stop("CONTEXT_EXPIRED", ref)
            await self._skill_access(scope, checkpoint.skill_versions, skill_access)
            validate_history(items)
            if pending_wait is not None and pending_wait.source_invocation_id in terminals:
                pending_wait = None
            status: HistoryStatus = (
                "WAITING" if pending_wait is not None else "RECONCILE" if pending_call else "READY"
            )
            diagnostics.status = status
            return ModelHistory(
                status=status,
                items=items,
                compacted_call_ids=current.compacted_ids,
                omitted_prior_turns=prior.omitted,
                prior_evidence=_canonical_evidence([*inherited, *prior.evidence]),
                prior_read_refs=prior.read_refs,
                loaded_skills=tuple(dict.fromkeys(skills)),
                references=tuple(refs),
                evidence=tuple(evidence),
                gaps=tuple(gaps),
                pending_call=pending_call,
                pending_group=pending_group,
                pending_wait=pending_wait,
                **common,
            )
        except _Stop as stop:
            diagnostics.status = stop.code
            gaps.append(HistoryGap(reason=stop.code, payload_ref=stop.ref))
            return ModelHistory(
                status=stop.code,
                references=tuple(dict.fromkeys(refs))[: limits.max_references],
                gaps=tuple(gaps),
                pending_call=pending_call,
                pending_wait=pending_wait,
                **common,
            )
        except (ValidationError, ValueError, AssertionError):
            diagnostics.status = "HISTORY_INVALID"
            return ModelHistory(
                status="HISTORY_INVALID",
                gaps=(HistoryGap(reason="HISTORY_INVALID"),),
                pending_wait=checkpoint.pending_wait,
                **common,
            )
