"""Opt-in pytest plugin to count SQL during worker jobs, without statement data."""

import json
from collections import Counter
from collections.abc import Awaitable, Callable, Iterator
from contextvars import ContextVar
from functools import wraps
from time import perf_counter
from typing import Any

import pytest
from sqlalchemy import Engine, event

from app.modules.assistant.adapters.candidate_access import CandidateAccess
from app.modules.assistant.adapters.session_usage import PostgreSQLRunBudget
from app.modules.assistant.adapters.tool_loop_recorder import PostgreSQLToolLoopRecorder
from app.modules.assistant.application.job_service import AssistantJobService


@pytest.fixture(autouse=True)
def profile_worker(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    counts = ContextVar[Counter[str] | None]("counts", default=None)
    owner = ContextVar("owner", default="other")

    starts: dict[int, float] = {}

    def count(
        conn: object, cursor: object, statement: str, params: object, context: object, many: bool
    ) -> None:
        active = counts.get()
        if active is not None:
            active[owner.get()] += 1
            if statement.startswith("SET LOCAL ROLE"):
                active["#role"] += 1
            if "set_config(" in statement:
                active["#config"] += 1
            if statement.startswith("SELECT clock_timestamp() AS"):
                active["#clock"] += 1
            starts[id(context)] = perf_counter()

    def finish(
        conn: object, cursor: object, statement: str, params: object, context: object, many: bool
    ) -> None:
        active = counts.get()
        if active is not None:
            active["#sql_us"] += round((perf_counter() - starts.pop(id(context))) * 1_000_000)

    def measure(method: Callable[..., Awaitable[Any]], name: str) -> Callable[..., Awaitable[Any]]:
        @wraps(method)
        async def invoke(*args: Any, **kwargs: Any) -> Any:
            token = owner.set(name)
            try:
                return await method(*args, **kwargs)
            finally:
                owner.reset(token)

        return invoke

    original = AssistantJobService.run_once

    @wraps(original)
    async def job(*args: Any, **kwargs: Any) -> bool:
        active: Counter[str] = Counter()
        token = counts.set(active)
        start = perf_counter()
        try:
            return await original(*args, **kwargs)
        finally:
            counts.reset(token)
            total = sum(v for k, v in active.items() if not k.startswith("#"))
            print(
                "P3",
                json.dumps(dict(active, total=total, seconds=round(perf_counter() - start, 3))),
            )

    monkeypatch.setattr(AssistantJobService, "run_once", job)
    for cls, methods in (
        (
            PostgreSQLRunBudget,
            "remaining reserve settle allocate_child close_child "
            "resume_inline_child child_available",
        ),
        (
            PostgreSQLToolLoopRecorder,
            "read append get_payload put_payload checkpoint load_checkpoint initialize claim "
            "start_invocation settle_invocation get_invocation",
        ),
        (CandidateAccess, "assert_refs ensure_authorized"),
    ):
        for name in methods.split():
            monkeypatch.setattr(cls, name, measure(getattr(cls, name), name))
    event.listen(Engine, "before_cursor_execute", count)
    event.listen(Engine, "after_cursor_execute", finish)
    try:
        yield
    finally:
        event.remove(Engine, "before_cursor_execute", count)
        event.remove(Engine, "after_cursor_execute", finish)
