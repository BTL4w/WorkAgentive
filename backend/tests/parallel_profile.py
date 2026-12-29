"""Opt-in instrumentation for a single synthetic worker, never installed in the app."""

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

from app.modules.assistant.adapters.candidate_access import CandidateAccess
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


@contextmanager
def profile_worker(script: type[Any], *, detail: bool = False) -> Generator[dict[str, Any]]:
    spans: dict[str, list[Span]] = defaultdict(list)
    metrics: dict[str, Any] = {"sql": 0, "access_sql": 0}
    access = ContextVar("profiling_access", default="")
    statements: dict[str, int] = defaultdict(int)

    def query(*args: Any) -> None:
        metrics["sql"] += 1
        if label := access.get():
            metrics["access_sql"] += 1
            statements[label] += 1

    def instrument(owner: type[Any], name: str, *, within_access: bool = False) -> None:
        original: Callable[..., Awaitable[Any]] = getattr(owner, name)

        @wraps(original)
        async def timed(*args: Any, **kwargs: Any) -> Any:
            if within_access and not access.get():
                return await original(*args, **kwargs)
            token = access.set(name) if within_access or name == "assert_refs" else None
            start = perf_counter()
            try:
                return await original(*args, **kwargs)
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
        yield metrics
    if detail:
        metrics["sql_by_access_method"] = dict(statements)
    metrics["ms"] = {key: covered_ms(group) for key, group in spans.items()}
    metrics["calls"] = {key: len(group) for key, group in spans.items()}
    metrics["graph_ms"] = covered_ms([s for name in PHASES for s in spans[name]])
