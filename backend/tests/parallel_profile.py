"""Opt-in instrumentation for a single synthetic worker, never installed in the app."""

import asyncio
from collections import defaultdict
from collections.abc import Awaitable, Callable, Generator
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from functools import wraps
from time import perf_counter
from typing import Any
from unittest.mock import patch

from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlalchemy.util.queue import AsyncAdaptedQueue

from app.modules.assistant.adapters.candidate_access import CandidateAccess
from app.modules.assistant.adapters.session_usage_repository import PostgreSQLUsageRepository
from app.modules.assistant.adapters.skill_policy import PostgreSQLSkillPolicy
from app.modules.assistant.adapters.tool_loop_recorder import PostgreSQLToolLoopRecorder
from app.modules.assistant.application.context_service import ContextReadService
from app.modules.risk.application.read_service import RiskReadService
from app.modules.work.application.task_service import TaskService
from work_management_ai.agents.orchestrator import runner

PHASES = ("prepare_step", "call_model", "execute_tool", "observe_result", "verify_final")
type Span = tuple[float, float]


def covered_ms(spans: list[Span]) -> float:
    """Elapsed wall time covered by at least one call, including overlapping siblings once."""
    total = end = 0.0
    for start, finish in sorted(spans):
        total += max(0.0, finish - max(start, end))
        end = max(end, finish)
    return round(total * 1000, 2)


def track_database(stack: ExitStack, access: ContextVar[str], spans: dict[str, list[Span]]) -> None:
    """Measure checkout, blocking pool requests and cursor time inside assert_refs."""
    starts: dict[int, float] = {}
    raw_connection = Engine.raw_connection
    get = AsyncAdaptedQueue[Any].get

    def record(label: str, start: float) -> None:
        span = (start, perf_counter())
        spans[label].append(span)
        if access.get() == "read_many":
            spans[f"risk_{label}"].append(span)

    def checkout(engine: Engine) -> Any:
        if not access.get():
            return raw_connection(engine)
        start = perf_counter()
        try:
            return raw_connection(engine)
        finally:
            record("checkout", start)

    def acquire(
        queue: AsyncAdaptedQueue[Any], block: bool = True, timeout: float | None = None
    ) -> Any:
        if not block or not access.get():
            return get(queue, block, timeout)
        start = perf_counter()
        try:
            return get(queue, block, timeout)
        finally:
            record("blocking_get", start)

    def before(conn: Any, cursor: Any, *args: Any) -> None:
        if access.get():
            starts[id(cursor)] = perf_counter()

    def after(conn: Any, cursor: Any, *args: Any) -> None:
        if (start := starts.pop(id(cursor), None)) is not None:
            record("cursor", start)

    for label in ("checkout", "blocking_get", "cursor"):
        spans[label] = []
        spans[f"risk_{label}"] = []
    stack.enter_context(patch.object(Engine, "raw_connection", checkout))
    stack.enter_context(patch.object(AsyncAdaptedQueue, "get", acquire))
    for name, listener in (("before_cursor_execute", before), ("after_cursor_execute", after)):
        event.listen(Engine, name, listener)
        stack.callback(event.remove, Engine, name, listener)


def latency_breakdown(
    spans: dict[str, list[Span]], children: list[Span], worker_ms: float
) -> dict[str, float]:
    """Partition wall time by precedence, counting overlapping waits only once."""
    groups = (
        ("model", spans["generate_step"]),
        ("sql_verification", spans["sql_verification"]),
        ("sql_other", spans["sql_other"]),
        ("verification", spans["assert_refs"]),
        ("specialist", children),
        ("orchestration", [s for phase in PHASES for s in spans[phase]]),
    )
    union: list[Span] = []
    result: dict[str, float] = {}
    counted = 0.0
    for label, intervals in groups:
        union.extend(intervals)
        elapsed = covered_ms(union)
        result[label] = round(elapsed - counted, 2)
        counted = elapsed
    result["outside_graph"] = round(worker_ms - counted, 2)
    return result


@contextmanager
def profile_worker(
    script: type[Any],
    *,
    detail: bool = False,
    model_delay_ms: int | None = None,
    timeline: dict[str, list[Span]] | None = None,
) -> Generator[dict[str, Any]]:
    spans: dict[str, list[Span]] = defaultdict(list)
    cursors: dict[int, tuple[float, str]] = {}
    metrics: dict[str, Any] = {"sql": 0, "access_sql": 0}
    access = ContextVar("profiling_access", default="")
    statements: dict[str, int] = defaultdict(int)

    def query(conn: Any, cursor: Any, *args: Any) -> None:
        if timeline is not None:
            label = "sql_verification" if access.get() else "sql_other"
            cursors[id(cursor)] = perf_counter(), label
        metrics["sql"] += 1
        if label := access.get():
            metrics["access_sql"] += 1
            statements[label] += 1

    def done(conn: Any, cursor: Any, *args: Any) -> None:
        start, label = cursors.pop(id(cursor))
        spans[label].append((start, perf_counter()))

    def instrument(owner: type[Any], name: str, *, within_access: bool = False) -> None:
        original: Callable[..., Awaitable[Any]] = getattr(owner, name)

        @wraps(original)
        async def timed(*args: Any, **kwargs: Any) -> Any:
            if within_access and not access.get():
                return await original(*args, **kwargs)
            token = access.set(name) if within_access or name == "assert_refs" else None
            start = perf_counter()
            try:
                if name == "generate_step" and model_delay_ms:
                    await asyncio.sleep(model_delay_ms / 1000)
                result = await original(*args, **kwargs)
                if name in {"usage_entries", "allocation_entries"}:
                    metrics["usage_rows"] += len(result)
                return result
            finally:
                spans[name].append((start, perf_counter()))
                if token is not None:
                    access.reset(token)

        stack.enter_context(patch.object(owner, name, timed))

    with ExitStack() as stack:
        for phase in PHASES:
            instrument(runner._GraphHandlers, phase)  # pyright: ignore[reportPrivateUsage]
        instrument(CandidateAccess, "assert_refs")
        if detail:
            track_database(stack, access, spans)
            metrics["usage_rows"] = 0
            instrument(PostgreSQLUsageRepository, "usage_entries")
            instrument(PostgreSQLUsageRepository, "allocation_entries")
            instrument(PostgreSQLUsageRepository, "settle_usage")
            instrument(CandidateAccess, "revalidate")
            instrument(ContextReadService, "read_project", within_access=True)
            instrument(ContextReadService, "read_project_overviews", within_access=True)
            instrument(TaskService, "get_task", within_access=True)
            instrument(TaskService, "get_tasks", within_access=True)
            instrument(RiskReadService, "read_many", within_access=True)
            instrument(PostgreSQLSkillPolicy, "read", within_access=True)
        instrument(PostgreSQLToolLoopRecorder, "get_payload")
        instrument(script, "generate_step")
        event.listen(Engine, "before_cursor_execute", query)
        stack.callback(event.remove, Engine, "before_cursor_execute", query)
        if timeline is not None:
            event.listen(Engine, "after_cursor_execute", done)
            stack.callback(event.remove, Engine, "after_cursor_execute", done)
        yield metrics
    if timeline is not None:
        assert not cursors
        timeline.update(spans)
        metrics["model_sum_ms"] = round(
            sum(end - start for start, end in spans["generate_step"]) * 1000, 2
        )
    if detail:
        metrics["sql_by_access_method"] = dict(statements)
    metrics["ms"] = {key: covered_ms(group) for key, group in spans.items()}
    metrics["calls"] = {key: len(group) for key, group in spans.items()}
    metrics["graph_ms"] = covered_ms([s for name in PHASES for s in spans[name]])
