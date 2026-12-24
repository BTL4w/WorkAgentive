"""Provider-neutral native tool steps; separate from the structured v1 API."""

import json
from collections import deque
from collections.abc import Callable, Iterable
from typing import Literal, Protocol, Self, cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from work_management_ai.model_gateway.contracts import ModelUsage
from work_management_ai.model_gateway.errors import ModelInvalidOutputError, output_schema_issues
from work_management_ai.runtime.contracts import JsonValue

MAX_TOOL_CALLS_PER_STEP = 4
TOOL_BATCH_LIMIT = "TOOL_BATCH_LIMIT"


class _Contract(BaseModel):
    model_config = ConfigDict(
        extra="forbid", frozen=True, allow_inf_nan=False, revalidate_instances="always"
    )


class ToolSchema(_Contract):
    """Registry-owned identity and declaration; loading does not confer access.

    Wire aliases are transport-only. Audit and dispatch use ``reference``.
    Contract types never cross the provider boundary.
    """

    reference: str = Field(pattern=r"^[a-z][a-z0-9_.]*@[1-9][0-9]*$", max_length=100)
    description: str = Field(min_length=1, max_length=4000)
    parameters: dict[str, JsonValue] = Field(default_factory=dict)
    input_contract: type[BaseModel] | None = Field(default=None, exclude=True)

    @property
    def wire_name(self) -> str:
        return self.reference.rsplit("@", 1)[0].replace(".", "__")

    @model_validator(mode="after")
    def validate_declaration(self) -> Self:
        if len(self.wire_name) > 64:
            raise ValueError("TOOL_WIRE_NAME_TOO_LONG")
        if self.input_contract is not None:
            schema = self.input_contract.model_json_schema()
            if self.parameters and self.parameters != schema:
                raise ValueError("TOOL_SCHEMA_CONTRACT_MISMATCH")
            object.__setattr__(self, "parameters", schema)
        return self


class ToolCall(_Contract):
    call_id: str = Field(min_length=1, max_length=128)
    name: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    arguments: dict[str, JsonValue]


class ToolItem(_Contract):
    """Typed instruction, conversation message, assistant call or paired tool observation."""

    kind: Literal["message", "tool_call", "tool_result"]
    role: Literal["system", "developer", "user", "assistant"] | None = None
    content: JsonValue = None
    call: ToolCall | None = None
    call_id: str | None = Field(default=None, min_length=1, max_length=128)

    @model_validator(mode="after")
    def validate_shape(self) -> Self:
        if self.kind == "message":
            valid = (
                self.role is not None
                and isinstance(self.content, str)
                and self.call is None
                and self.call_id is None
            )
        elif self.kind == "tool_call":
            valid = (
                self.call is not None
                and self.call_id is None
                and self.role is None
                and self.content is None
            )
        else:
            valid = self.call_id is not None and self.call is None and self.role is None
        if not valid:
            raise ValueError("TOOL_HISTORY_ITEM_INVALID")
        return self


def validate_history(items: tuple[ToolItem, ...]) -> None:
    """Settle each ordered batch before another batch or conversation message."""

    seen: set[str] = set()
    pending: deque[str] = deque()
    settling = False
    for item in items:
        if item.kind == "tool_call":
            assert item.call is not None
            if settling or item.call.call_id in seen:
                raise ValueError("TOOL_CALL_DUPLICATE_OR_UNSETTLED")
            if len(pending) >= MAX_TOOL_CALLS_PER_STEP:
                raise ValueError(TOOL_BATCH_LIMIT)
            pending.append(item.call.call_id)
            seen.add(item.call.call_id)
        elif item.kind == "tool_result":
            if not pending or item.call_id != pending.popleft():
                raise ValueError("TOOL_RESULT_UNPAIRED")
            settling = bool(pending)
        elif pending:
            raise ValueError("TOOL_CALL_UNSETTLED")
    if pending:
        raise ValueError("TOOL_CALL_UNSETTLED")


class ToolModelRequest[OutputT: BaseModel](_Contract):
    invocation_key: str = Field(min_length=1, max_length=255)
    items: tuple[ToolItem, ...]
    tools: tuple[ToolSchema, ...]
    response_schema: type[OutputT] = Field(exclude=True)
    # When supplied, adapt plain provider text to the internal response type.
    text_to_final: Callable[[str], OutputT] | None = Field(default=None, exclude=True)
    timeout_seconds: float = Field(default=60, gt=0, allow_inf_nan=False)
    max_output_tokens: int | None = Field(default=4000, gt=0, le=8000, strict=True)
    # The provider may still emit a batch when it ignores this transport hint.
    parallel_tool_calls: bool = Field(default=False, strict=True)
    single_decision_repair: bool = Field(default=False, strict=True, exclude=True)
    model_policy: str | None = Field(default=None, min_length=1, max_length=100, exclude=True)

    @model_validator(mode="after")
    def validate_request(self) -> Self:
        validate_history(self.items)
        names = [tool.wire_name for tool in self.tools]
        if len(set(names)) != len(names):
            raise ValueError("TOOL_WIRE_NAME_COLLISION")
        return self


class ToolModelResponse[OutputT: BaseModel](_Contract):
    commentary: str | None = Field(default=None, max_length=4000)
    tool_calls: tuple[ToolCall, ...] = Field(default=(), max_length=MAX_TOOL_CALLS_PER_STEP)
    final: OutputT | None = None
    model_ref: str = Field(min_length=1, max_length=200)
    model_changed: bool = Field(default=False, exclude=True)
    usage: ModelUsage | None = None
    finish: Literal["TOOL_CALL", "FINAL"] | None = None

    @model_validator(mode="before")
    @classmethod
    def normalize_legacy_tool_call(cls, value: object) -> object:
        if not isinstance(value, dict):
            return value
        wire = cast(dict[str, object], value)
        if "tool_call" not in wire:
            return wire
        data = dict(wire)
        if "tool_calls" in data:
            raise ValueError("MODEL_STEP_CALLS_AMBIGUOUS")
        call = data.pop("tool_call")
        data["tool_calls"] = () if call is None else (call,)
        return data

    @property
    def tool_call(self) -> ToolCall | None:
        """Compatibility accessor for responses containing exactly one call."""
        return self.tool_calls[0] if len(self.tool_calls) == 1 else None

    @model_validator(mode="after")
    def exactly_one_decision(self) -> Self:
        if bool(self.tool_calls) == (self.final is not None):
            raise ValueError("MODEL_STEP_REQUIRES_ONE_DECISION")
        if len({call.call_id for call in self.tool_calls}) != len(self.tool_calls):
            raise ValueError("MODEL_STEP_CALL_ID_DUPLICATED")
        finish = "TOOL_CALL" if self.tool_calls else "FINAL"
        if self.finish is not None and self.finish != finish:
            raise ValueError("MODEL_STEP_FINISH_MISMATCH")
        object.__setattr__(self, "finish", finish)
        return self


class ModelInvalidToolCallsError(ModelInvalidOutputError):
    """A well-formed batch was rejected before dispatch and can be repaired."""

    def __init__(
        self,
        code: str,
        items: tuple[ToolItem, ...],
        *,
        usage: ModelUsage | None,
        schema_issues: tuple[tuple[str, str], ...],
    ) -> None:
        super().__init__(code, usage=usage, schema_issues=schema_issues)
        self.code = code
        self.items = items

    @classmethod
    def from_rejections(
        cls,
        calls: tuple[ToolCall, ...],
        rejected: dict[str, tuple[str, tuple[tuple[str, str], ...]]],
        *,
        usage: ModelUsage | None,
    ) -> Self:
        # Invalid arguments may contain sensitive values or keys. Replay only call identity.
        call_items = tuple(
            ToolItem(kind="tool_call", call=call.model_copy(update={"arguments": {}}))
            for call in calls
        )
        results: list[ToolItem] = []
        for call in calls:
            code, issues = rejected.get(call.call_id, ("TOOL_BATCH_REJECTED", ()))
            results.append(
                ToolItem(
                    kind="tool_result",
                    call_id=call.call_id,
                    content={
                        "status": "REJECTED",
                        "safe_code": code,
                        "issues": [{"field": field, "rule": rule} for field, rule in issues],
                    },
                )
            )
        return cls(
            next(iter(rejected.values()))[0],
            (*call_items, *results),
            usage=usage,
            schema_issues=tuple(issue for _, issues in rejected.values() for issue in issues),
        )


def validate_tool_batch_size(count: int, *, usage: ModelUsage | None) -> None:
    """Reject the whole proposal before parsing or staging any individual call."""
    if count <= MAX_TOOL_CALLS_PER_STEP:
        return
    # An oversized call/result history would itself be invalid. Return counts only.
    feedback = ToolItem(
        kind="message",
        role="developer",
        content=json.dumps(
            {
                "status": "REJECTED",
                "safe_code": TOOL_BATCH_LIMIT,
                "proposed_calls": count,
                "max_calls_per_response": MAX_TOOL_CALLS_PER_STEP,
                "dispatched": 0,
            }
        ),
    )
    raise ModelInvalidToolCallsError(TOOL_BATCH_LIMIT, (feedback,), usage=usage, schema_issues=())


def validate_tool_calls(
    tools: tuple[ToolSchema, ...], calls: tuple[ToolCall, ...], *, usage: ModelUsage | None = None
) -> None:
    """Validate every call against the filtered declarations before any dispatch."""
    declarations = {tool.wire_name: tool for tool in tools}
    rejected: dict[str, tuple[str, tuple[tuple[str, str], ...]]] = {}
    for call in calls:
        schema = declarations.get(call.name)
        if schema is None:
            rejected[call.call_id] = ("UNKNOWN_TOOL", ())
        elif schema.input_contract is not None:
            try:
                # Strict JSON matches dispatch while accepting UUID and date strings.
                schema.input_contract.model_validate_json(
                    json.dumps(call.arguments, separators=(",", ":"), ensure_ascii=False),
                    strict=True,
                )
            except ValidationError as error:
                rejected[call.call_id] = (
                    "TOOL_ARGUMENTS_INVALID",
                    output_schema_issues(error, schema.input_contract),
                )

    if rejected:
        raise ModelInvalidToolCallsError.from_rejections(calls, rejected, usage=usage)


def validate_response_call_ids(
    items: tuple[ToolItem, ...],
    calls: tuple[ToolCall, ...],
    *,
    usage: ModelUsage | None,
    reserved_call_ids: Iterable[str] = (),
) -> None:
    used = {item.call.call_id for item in items if item.call is not None}
    used.update(reserved_call_ids)
    for call in calls:
        if call.call_id in used:
            raise ModelInvalidOutputError("reused tool call ID", usage=usage)
        used.add(call.call_id)


def validate_response_calls[OutputT: BaseModel](
    request: ToolModelRequest[OutputT],
    calls: tuple[ToolCall, ...],
    *,
    usage: ModelUsage | None = None,
    reserved_call_ids: Iterable[str] = (),
) -> None:
    """Check all proposed calls against the declarations and IDs of this step."""
    validate_tool_batch_size(len(calls), usage=usage)
    validate_response_call_ids(
        request.items, calls, usage=usage, reserved_call_ids=reserved_call_ids
    )
    validate_tool_calls(request.tools, calls, usage=usage)


class NativeToolGateway(Protocol):
    async def generate_step[OutputT: BaseModel](
        self, request: ToolModelRequest[OutputT]
    ) -> ToolModelResponse[OutputT]: ...
