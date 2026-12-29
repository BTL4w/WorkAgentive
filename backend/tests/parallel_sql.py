"""T17. Trace only one synthetic run per process on an isolated PostgreSQL cluster."""

import asyncio
import hashlib
import re
from collections import Counter, defaultdict
from collections.abc import Generator, Iterable
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from functools import lru_cache, wraps
from pathlib import Path
from time import perf_counter
from typing import Any
from unittest.mock import patch

from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlalchemy.util.queue import AsyncAdaptedQueue

from app.core.database import Base
from app.modules.assistant.adapters.candidate_access import CandidateAccess
from app.modules.assistant.adapters.repository import PostgreSQLAssistantRepository
from app.modules.assistant.application.session_service import SessionService
from app.modules.assistant.application.session_usage_service import RunUsageService
from tests.parallel_profile import PHASES, Span, covered_ms
from work_management_ai.agents.orchestrator import runner

branch = ContextVar("sql_branch", default="root")


@lru_cache(maxsize=512)
def shape(statement: str) -> str:
    """Only expose a known verb, mapped table and opaque statement id. Never bind values."""
    sql = statement.upper().strip()
    verb = sql.partition(" ")[0]
    if verb not in {"SELECT", "SET", "UPDATE", "INSERT", "DELETE", "WITH"}:
        verb = "OTHER"
    match = re.search(r"\b(?:FROM|INTO|UPDATE)\s+([A-Z_0-9]+)", sql)
    table = match[1].lower() if match else ""
    if table not in Base.metadata.tables:
        table = "other"
    if "FOR UPDATE" in sql:
        verb += "_lock"
    return f"{verb}.{table}.{hashlib.sha256(statement.encode()).hexdigest()[:16]}"


def lock_waits(lines: Iterable[str], pids: set[int]) -> dict[str, list[float]]:
    """Only count completed waits. Match the next CONTEXT by backend, not file adjacency."""
    pending: dict[int, float] = {}
    waits: dict[str, list[float]] = defaultdict(list)
    for line in lines:
        entry = re.search(r"\[(\d+)\] (LOG|CONTEXT):\s+(.*)", line)
        if not entry or (pid := int(entry[1])) not in pids:
            continue
        if entry[2] == "LOG":
            if pid in pending:
                waits["other"].append(pending.pop(pid))
            acquired = re.fullmatch(r"process \d+ acquired .+ after ([0-9.]+) ms", entry[3])
            if acquired:
                pending[pid] = float(acquired[1])
        elif pid in pending:
            table = re.search(r'in relation "(assistant_jobs|memberships)"', entry[3])
            waits[table[1] if table else "other"].append(pending.pop(pid))
    if pending:
        waits["other"].extend(pending.values())
    return dict(waits)


@contextmanager
def trace_sql(log: Path) -> Generator[dict[str, Any]]:
    phase = ContextVar("phase", default="outside")
    operation = ContextVar("operation", default="other")
    result: dict[str, Any] = {}
    starts: dict[int, float] = {}
    transactions: dict[int, tuple[float, str]] = {}
    locks: dict[int, float] = {}
    pids: set[int] = set()
    counts: Counter[str] = Counter()
    durations: dict[str, float] = defaultdict(float)
    rows: Counter[str] = Counter()
    spans: list[Span] = []
    offset = log.stat().st_size
    started = perf_counter()

    def record(key: str, seconds: float) -> None:
        counts[key] += 1
        durations[key] += seconds

    def begin(conn: Any) -> None:
        transactions[id(conn)] = perf_counter(), operation.get()
        pids.add(conn.connection.driver_connection.info.backend_pid)

    def end(conn: Any) -> None:
        now = perf_counter()
        start, label = transactions.pop(id(conn))
        record("tx." + label, now - start)
        if id(conn) in locks:
            record("job_hold." + label, now - locks.pop(id(conn)))

    def before(conn: Any, cursor: Any, *args: Any) -> None:
        starts[id(cursor)] = perf_counter()

    def after(conn: Any, cursor: Any, statement: str, *args: Any) -> None:
        stop = perf_counter()
        start = starts.pop(id(cursor))
        spans.append((start, stop))
        key = shape(statement)
        if key.startswith("SELECT_lock.assistant_jobs.") and cursor.rowcount > 0:
            locks.setdefault(id(conn), stop)
        for label in (
            "sql." + key,
            "phase." + phase.get(),
            "branch." + branch.get(),
            "op." + operation.get(),
        ):
            record(label, stop - start)
            if cursor.rowcount >= 0:
                rows[label] += cursor.rowcount

    def tag(owner: type[Any], name: str, variable: ContextVar[str], label: str) -> None:
        original = getattr(owner, name)

        @wraps(original)
        async def tagged(*args: Any, **kwargs: Any) -> Any:
            token = variable.set(label)
            try:
                return await original(*args, **kwargs)
            finally:
                variable.reset(token)
                if label == "claim":
                    result["claim_ms"] = round((perf_counter() - started) * 1000, 2)

        stack.enter_context(patch.object(owner, name, tagged))

    get = AsyncAdaptedQueue[Any].get

    def acquire(
        queue: AsyncAdaptedQueue[Any], block: bool = True, timeout: float | None = None
    ) -> Any:
        start = perf_counter()
        try:
            return get(queue, block, timeout)
        finally:
            if block:
                record("pool_block", perf_counter() - start)

    loop = asyncio.get_running_loop()

    def sample(due: float) -> None:
        nonlocal handle
        now = loop.time()
        lag = max(0.0, now - due)
        record("loop_lag", lag)
        peak = max(result.get("peak_lag_ms", 0), lag * 1000)
        result["peak_lag_ms"] = round(peak, 2)
        handle = loop.call_at(now + 0.01, sample, now + 0.01)

    with ExitStack() as stack:
        for name in PHASES:
            tag(runner._GraphHandlers, name, phase, name)  # pyright: ignore[reportPrivateUsage]
        tag(PostgreSQLAssistantRepository, "claim_job", operation, "claim")
        tag(CandidateAccess, "assert_refs", operation, "verify")
        for name in (
            "remaining",
            "child_available",
            "reserve",
            "reserve_group",
            "reconcile_group",
            "allocate",
            "close_child",
            "settle",
            "settle_root_interval",
        ):
            tag(RunUsageService, name, operation, "budget." + name)
        for name in (
            "append",
            "start_invocation",
            "settle",
            "put_payload",
            "payload",
            "read_with_headers",
            "checkpoint",
            "header",
        ):
            tag(SessionService, name, operation, "session." + name)
        for key, fn in (
            ("begin", begin),
            ("commit", end),
            ("rollback", end),
            ("before_cursor_execute", before),
            ("after_cursor_execute", after),
        ):
            event.listen(Engine, key, fn)
            stack.callback(event.remove, Engine, key, fn)
        stack.enter_context(patch.object(AsyncAdaptedQueue, "get", acquire))
        due = loop.time() + 0.01
        handle = loop.call_at(due, sample, due)
        try:
            yield result
        finally:
            handle.cancel()
    assert not starts and not transactions and not locks
    result["cursor_union_ms"] = covered_ms(spans)
    result["stats"] = {
        k: [v, round(durations[k] * 1000, 3), rows.get(k)] for k, v in counts.items()
    }
    with log.open("rb") as stream:
        stream.seek(offset)
        result["waits_ms"] = lock_waits((line.decode(errors="replace") for line in stream), pids)


@contextmanager
def trace_waits(log: Path) -> Generator[dict[str, list[float]]]:
    """Lightweight lock-only measurement for the A/B/C comparison."""
    pids: set[int] = set()
    result: dict[str, list[float]] = {}
    offset = log.stat().st_size

    def begin(conn: Any) -> None:
        pids.add(conn.connection.driver_connection.info.backend_pid)

    event.listen(Engine, "begin", begin)
    try:
        yield result
    finally:
        event.remove(Engine, "begin", begin)
    assert pids
    with log.open("rb") as stream:
        stream.seek(offset)
        result.update(lock_waits((line.decode(errors="replace") for line in stream), pids))
