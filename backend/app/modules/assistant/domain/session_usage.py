"""Provider-independent, integer budget arithmetic. No authority in model usage."""

from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from typing import Literal, cast
from uuid import UUID

from app.modules.assistant.domain.session import SessionError

DIMENSIONS = (
    "root_model_requests",
    "total_model_requests",
    "total_tool_calls",
    "handoffs",
    "input_tokens",
    "output_tokens",
    "segments",
    "active_milliseconds",
)
BUDGET_CAPS = {
    "root_model_requests": 8,
    "total_model_requests": 24,
    "total_tool_calls": 24,
    "handoffs": 6,
    "segments": 4,
    "active_milliseconds": 720000,
}
POOL_ID = UUID(int=0)

type ChildJobKind = Literal["PLANNING", "REPORTING"]


def assistant_job_interval(job_id: UUID) -> UUID:
    return UUID(bytes=sha256(f"assistant-root-interval:{job_id}".encode()).digest()[:16])


@dataclass(frozen=True, slots=True)
class JobClaim:
    kind: ChildJobKind
    job_id: UUID
    worker_id: str
    attempt: int
    lease_until: datetime

    @property
    def fencing_token(self) -> int:
        return self.attempt


def vector(**values: int) -> dict[str, int]:
    return {key: values.get(key, 0) for key in DIMENSIONS}


def validate_vector(value: dict[str, int]) -> None:
    if set(value) != set(DIMENSIONS) or any(type(v) is not int or v < 0 for v in value.values()):
        raise SessionError("BUDGET_VECTOR_INVALID")


def add(left: dict[str, int], right: dict[str, int]) -> dict[str, int]:
    return {key: left[key] + right[key] for key in DIMENSIONS}


class UsageDenied(SessionError):
    """Numeric snapshot taken under the ledger lock, before a rejected reservation."""

    def __init__(self, dimension: str, limit: int, used: int, requested: int | None) -> None:
        super().__init__(
            "ACTIVE_INTERVAL_EXPIRED" if dimension == "interval_ms" else "BUDGET_EXHAUSTED"
        )
        self.dimension = dimension
        self.limit = limit
        self.used = used
        self.requested = requested


def subtract_budget(
    left: dict[str, int], right: dict[str, int], *, limits: dict[str, int] | None = None
) -> dict[str, int]:
    # Tokens are telemetry. Only capacity dimensions participate in admission.
    value = vector(**{key: left[key] - right[key] for key in BUDGET_CAPS})
    for key in BUDGET_CAPS:
        if value[key] < 0:
            if limits is not None:
                raise UsageDenied(key, limits[key], limits[key] - left[key], right[key])
            raise SessionError("BUDGET_EXHAUSTED")
    return value


def limits_from_checkpoint(body: object) -> dict[str, int]:
    if not isinstance(body, dict):
        raise SessionError("BUDGET_LIMITS_INVALID")
    mapping = cast(dict[str, object], body)
    limits = mapping.get("limits")
    usage = mapping.get("usage")
    if (
        not isinstance(limits, dict)
        or not isinstance(usage, dict)
        or any(cast(dict[str, object], usage).values())
    ):
        raise SessionError("BUDGET_INITIAL_USAGE_INVALID")
    limits = cast(dict[str, object], limits)
    result = vector()
    for key, maximum in BUDGET_CAPS.items():
        raw = limits.get("active_seconds" if key == "active_milliseconds" else key)
        if type(raw) is not int:
            raise SessionError("BUDGET_LIMITS_INVALID")
        value = raw * 1000 if key == "active_milliseconds" else raw
        if not 0 <= value <= maximum:
            raise SessionError("BUDGET_LIMITS_INVALID")
        result[key] = value
    for key, maximum in (
        ("segment_seconds", 180),
        ("retry_per_invocation", 1),
        ("repair_per_response", 1),
    ):
        value = limits.get(key)
        if type(value) is not int or not 0 <= value <= maximum:
            raise SessionError("BUDGET_LIMITS_INVALID")
        result[key] = value
    if (
        result["segment_seconds"] == 0
        or result["root_model_requests"] > result["total_model_requests"]
    ):
        raise SessionError("BUDGET_LIMITS_INVALID")
    return result


@dataclass(frozen=True)
class UsageEntry:
    operation_id: UUID
    kind: str
    amount: dict[str, int]
    fingerprint: str
    fence: int
    started_at: datetime
    allocation_id: UUID | None = None
    interval_id: UUID | None = None
    attempt_parent: UUID | None = None
    attempt_kind: str | None = None
    settled: dict[str, int] | None = None
    settlement_fingerprint: str | None = None
    closed: bool = False
    job_owned: bool = False

    @property
    def charge(self) -> dict[str, int]:
        return self.settled if self.settled is not None else self.amount


def balances(entries: tuple[UsageEntry, ...]) -> tuple[dict[str, int], dict[str, int]]:
    pool = next((e for e in entries if e.kind == "POOL"), None)
    if pool is None:
        raise SessionError("BUDGET_NOT_INITIALIZED")
    consumed = vector()
    held = vector()
    for entry in entries:
        if entry.kind not in {"POOL", "ALLOCATION"}:
            consumed = add(consumed, entry.charge)
    for allocation in entries:
        if allocation.kind == "ALLOCATION" and not allocation.closed:
            spent = vector()
            for entry in entries:
                if entry.allocation_id == allocation.operation_id:
                    spent = add(spent, entry.charge)
            held = add(held, subtract_budget(allocation.amount, spent))
    available = subtract_budget(pool.amount, add(consumed, held))
    return consumed, available


@dataclass(frozen=True, slots=True)
class InvestigationLimits:
    min_models: int
    min_tools: int
    max_models: int
    max_tools: int


def investigation_allowances(
    available: dict[str, int], pool: dict[str, int], branches: tuple[InvestigationLimits, ...]
) -> tuple[dict[str, int], ...]:
    """Hold both parent calls, the final response and an affordable repair before splitting."""
    count = len(branches)
    if count != 2 or any(
        not (0 < b.min_models <= b.max_models and 0 < b.min_tools <= b.max_tools) for b in branches
    ):
        raise SessionError("CHILD_ALLOWANCE_INVALID")
    duration = pool["segment_seconds"] * 1000
    residual = subtract_budget(
        available,
        vector(
            root_model_requests=1,
            total_model_requests=1 + sum(b.min_models for b in branches),
            total_tool_calls=count + sum(b.min_tools for b in branches),
            handoffs=count,
            segments=count,
            active_milliseconds=count * duration,
        ),
    )
    if (
        pool["repair_per_response"]
        and residual["root_model_requests"]
        and residual["total_model_requests"]
    ):
        residual["total_model_requests"] -= 1
    grants = tuple(
        vector(
            total_model_requests=b.min_models,
            total_tool_calls=b.min_tools,
            segments=1,
            active_milliseconds=duration,
        )
        for b in branches
    )
    for key, caps in (
        ("total_model_requests", tuple(b.max_models for b in branches)),
        ("total_tool_calls", tuple(b.max_tools for b in branches)),
    ):
        # Small integer limits. A partial round favors the earlier call.
        while residual[key]:
            before = residual[key]
            for grant, cap in zip(grants, caps, strict=True):
                if residual[key] and grant[key] < cap:
                    grant[key] += 1
                    residual[key] -= 1
            if before == residual[key]:
                break
    return grants
