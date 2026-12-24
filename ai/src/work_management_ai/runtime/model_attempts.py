"""Opt-in, task-local measurements. No request data or operation IDs in exports."""

from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from uuid import UUID

from work_management_ai.model_gateway.contracts import ModelUsage
from work_management_ai.model_gateway.errors import (
    ModelInvalidOutputError,
    ModelRateLimitError,
    ModelTimeoutError,
    ModelUnavailableError,
)


@dataclass
class ModelAttempt:
    received: list[bool] = field(default_factory=list[bool])
    usage: ModelUsage | None = None
    outcome: str = "INTERRUPTED"

    def metrics(self) -> dict[str, int | str | tuple[bool, ...] | None]:
        return {
            "http_attempts": len(self.received) or None,
            "receipts": sum(self.received) if self.received else None,
            "receipt_by_attempt": tuple(self.received) or None,
            "outcome": self.outcome,
            "input_tokens": self.usage.input_tokens if self.usage else None,
            "output_tokens": self.usage.output_tokens if self.usage else None,
            "usage_gap": None if self.usage else "USAGE_UNAVAILABLE",
        }


@dataclass
class AttemptTrace:
    # The key exists only to reconcile local observations with the budget ledger.
    operations: dict[UUID, ModelAttempt] = field(
        default_factory=dict[UUID, ModelAttempt], repr=False
    )


_TRACE: ContextVar[AttemptTrace | None] = ContextVar("model_trace", default=None)
_ACTIVE: ContextVar[ModelAttempt | None] = ContextVar("model_attempt", default=None)


@contextmanager
def trace_attempts() -> Generator[AttemptTrace]:
    trace = AttemptTrace()
    token = _TRACE.set(trace)
    try:
        yield trace
    finally:
        _TRACE.reset(token)


@contextmanager
def http_attempt() -> Generator[None]:
    """Wrap one monitored transport send. A response can arrive without usage."""
    attempt = _ACTIVE.get()
    if attempt is None:
        yield
        return
    index = len(attempt.received)
    attempt.received.append(False)
    yield
    attempt.received[index] = True


@contextmanager
def model_attempt(operation_id: UUID) -> Generator[ModelAttempt | None]:
    trace = _TRACE.get()
    if trace is None:
        yield None
        return
    attempt = ModelAttempt()
    trace.operations[operation_id] = attempt
    token = _ACTIVE.set(attempt)
    try:
        yield attempt
        attempt.outcome = "RETURNED"
    except (ModelInvalidOutputError, ModelUnavailableError) as exc:
        attempt.outcome = (
            "INVALID_OUTPUT" if isinstance(exc, ModelInvalidOutputError) else "UNAVAILABLE"
        )
        attempt.usage = exc.usage
        raise
    except (ModelTimeoutError, TimeoutError):
        attempt.outcome = "TIMEOUT"
        raise
    except ModelRateLimitError:
        attempt.outcome = "RATE_LIMIT"
        raise
    finally:
        _ACTIVE.reset(token)
