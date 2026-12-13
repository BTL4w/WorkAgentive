"""P2: real session reads, opt-in timing and an isolated checkpoint experiment."""

import json
import os
from collections.abc import AsyncGenerator, Awaitable, Callable
from random import Random
from statistics import median, quantiles
from time import perf_counter
from uuid import uuid4

import pytest
import pytest_asyncio
from cryptography.fernet import Fernet
from pydantic import SecretStr

from app.core.config import Settings
from app.modules.assistant.adapters.session_cache import EncryptedSessionCache
from app.modules.assistant.adapters.session_repository import PostgreSQLSessionTransactionFactory
from app.modules.assistant.adapters.tool_loop_recorder import (
    PostgreSQLToolLoopRecorder,
    session_scope,
)
from app.modules.assistant.application.session_service import SessionService, canonical, fingerprint
from app.modules.optimization.adapters.redis_cache import RedisReadCache
from app.modules.optimization.adapters.redis_runtime import RedisRuntime, create_redis_runtime
from tests.test_orchestrator_session_log_integration import Journal
from tests.test_orchestrator_session_log_integration import journal as journal
from work_management_ai.runtime.session_log import EventDraft
from work_management_ai.runtime.tool_loop_contracts import ToolLoopCheckpoint

pytestmark = [
    pytest.mark.integration,
    pytest.mark.redis_integration,
    pytest.mark.asyncio,
    pytest.mark.skipif(
        os.getenv("RUN_POSTGRES_INTEGRATION") != "1" or os.getenv("RUN_REDIS_INTEGRATION") != "1",
        reason="requires test PostgreSQL and Redis",
    ),
]


def runtime_for(url: str) -> RedisRuntime:
    return create_redis_runtime(
        Settings(
            environment="test",
            redis_namespace="p2-" + uuid4().hex[:20],
            redis_url=SecretStr(url),
            session_cache_key=SecretStr(Fernet.generate_key().decode()),
        )
    )


@pytest_asyncio.fixture
async def redis_runtime() -> AsyncGenerator[RedisRuntime]:
    runtime = runtime_for(os.environ["REDIS_TEST_URL"])
    try:
        yield runtime
    finally:
        await runtime.aclose()


class MeasuredCache(RedisReadCache):
    hits = 0
    writes = 0

    async def get(self, key: str) -> bytes | None:
        data = await super().get(key)
        self.hits += int(data is not None)
        return data

    async def put(self, key: str, payload: bytes, *, ttl_ms: int) -> bool:
        written = await super().put(key, payload, ttl_ms=ttl_ms)
        self.writes += int(written)
        return written


def reader(data: Journal, cache: RedisReadCache, namespace: str) -> PostgreSQLToolLoopRecorder:
    _, sessions, actor, *_ = data
    encrypted = EncryptedSessionCache(cache, namespace, Fernet.generate_key().decode())
    return PostgreSQLToolLoopRecorder(
        service=SessionService(PostgreSQLSessionTransactionFactory(sessions), encrypted),
        actor=actor,
    )


async def test_redis_disconnect_and_recovery(journal: Journal, redis_runtime: RedisRuntime) -> None:
    _, _, _, source, scope, lease, initial, _ = journal
    client = redis_runtime.client
    assert client is not None
    now = [0.0]
    cache = MeasuredCache(client, redis_runtime.namespace, clock=lambda: now[0])
    worker = reader(journal, cache, redis_runtime.namespace)
    ref = await source.put_payload(
        scope, "before", classification="RAW_CONTEXT", kind="CONTEXT", lease=lease
    )
    assert await worker.get_payload(scope, ref) == "before"
    assert cache.writes == 1
    pool = client.connection_pool
    # Only this test client's pool changes. No other Redis consumers are interrupted.
    offline = runtime_for("redis://127.0.0.1:1/0")
    assert offline.client is not None
    try:
        await pool.disconnect()
        client.connection_pool = offline.client.connection_pool
        assert await worker.get_payload(scope, ref) == "before"
        new = await worker.put_payload(
            scope, "during", classification="RAW_CONTEXT", kind="CONTEXT", lease=lease
        )
        await worker.append(
            scope,
            EventDraft(event_id=uuid4(), kind="context.selected", payload_ref=new),
            expected_sequence=0,
            lease=lease,
        )
        updated = initial.model_copy(update={"sequence": 1, "payload_refs": (new,)})
        await worker.checkpoint(scope, updated, lease=lease)
        assert await worker.get_payload(scope, new) == "during"
        assert not cache.allow_leases()
        assert await worker.load_checkpoint(scope) == updated
        assert await source.load_checkpoint(scope) == updated
        assert await worker.get_payload(scope, ref) == "before"
    finally:
        client.connection_pool = pool
        await offline.aclose()
    assert cache.writes == 1 and cache.hits == 0
    now[0] += 5.1
    assert await worker.get_payload(scope, new) == "during"
    assert cache.allow_leases()
    assert await worker.get_payload(scope, new) == "during"
    assert await worker.load_checkpoint(scope) == updated
    assert cache.writes == 2 and cache.hits == 1
    assert len(await source.read(scope, after_sequence=0)) == 1


async def compare(
    label: str, expected: object, cases: dict[str, Callable[[], Awaitable[object]]]
) -> None:
    samples: dict[str, list[float]] = {name: [] for name in cases}
    order = list(cases)
    for _ in range(24):
        for name in order:
            start = perf_counter()
            result = await cases[name]()
            samples[name].append((perf_counter() - start) * 1000)
            assert result == expected
        order = order[1:] + order[:1]
    for name, times in samples.items():
        p95 = quantiles(times, n=20, method="inclusive")[18]
        print(f"P2,{label},{name},{len(times)},{median(times):.3f},{p95:.3f}")


@pytest.mark.skipif(os.getenv("RUN_SESSION_BENCHMARK") != "1", reason="timing opt-in")
async def test_session_read_benchmark(journal: Journal, redis_runtime: RedisRuntime) -> None:
    _, sessions, actor, source, scope, lease, initial, _ = journal
    client = redis_runtime.client
    assert client is not None
    namespace = redis_runtime.namespace
    cache = MeasuredCache(client, namespace)
    warm = reader(journal, cache, namespace)
    for size in (1024, 49152):
        body = Random(size).randbytes(size // 2).hex()
        ref = await source.put_payload(
            scope, body, classification="RAW_CONTEXT", kind="CONTEXT", lease=lease
        )
        assert await warm.get_payload(scope, ref) == body
        # Independent namespaces force misses without deleting existing entries.
        cold: list[PostgreSQLToolLoopRecorder] = []
        misses: list[MeasuredCache] = []
        for _ in range(24):
            ns = "test:p2-" + uuid4().hex[:20]
            misses.append(MeasuredCache(client, ns))
            cold.append(reader(journal, misses[-1], ns))
        hits = cache.hits
        await compare(
            str(size),
            body,
            {
                "postgres": lambda ref=ref: source.get_payload(scope, ref),
                "hit": lambda ref=ref: warm.get_payload(scope, ref),
                "miss": lambda cold=cold, ref=ref: cold.pop().get_payload(scope, ref),
            },
        )

        assert cache.hits - hits == 24
        assert all(c.writes == 1 and c.hits == 0 for c in misses)

    # Best case for an encrypted checkpoint hit. Never change the production cache policy.
    txs = PostgreSQLSessionTransactionFactory(sessions)
    db_scope = session_scope(scope)
    stored = await source.service.load_checkpoint(actor, db_scope)
    assert stored is not None and stored.kind == "CHECKPOINT"
    cipher = Fernet(Fernet.generate_key())
    key = f"wm:{namespace}:redis-v1:p2-bench:{stored.id}"
    encoded = canonical(stored.body).encode()
    assert await cache.put(key, cipher.encrypt(encoded), ttl_ms=60_000)

    async def checkpoint_hit() -> ToolLoopCheckpoint:
        async with txs(actor) as tx:
            repo = tx.repository
            assert await repo.authorize(db_scope, actor)
            state = await repo.state(db_scope)
            assert state is not None and state.checkpoint_payload_id == stored.id
            headers = await repo.payload_headers(db_scope, {stored.id}, live=True)
            data = await cache.get(key)
            assert data is not None
            decoded = json.loads(cipher.decrypt(data, ttl=60))
            assert fingerprint(decoded) == headers[stored.id].fingerprint
            await tx.commit()
        return ToolLoopCheckpoint.model_validate(decoded)

    cold_keys = [f"{key}:{i}" for i in range(24)]

    async def checkpoint_miss() -> ToolLoopCheckpoint:
        cold_key = cold_keys.pop()
        async with txs(actor) as tx:
            repo = tx.repository
            assert await repo.authorize(db_scope, actor)
            state = await repo.state(db_scope)
            assert state is not None and state.checkpoint_payload_id == stored.id
            assert await cache.get(cold_key) is None
            payload = await repo.payload(db_scope, stored.id)
            assert payload is not None and await repo.payload_live(db_scope, stored.id)
            await tx.commit()
        encrypted = cipher.encrypt(canonical(payload.body).encode())
        assert await cache.put(cold_key, encrypted, ttl_ms=60_000)
        return ToolLoopCheckpoint.model_validate(payload.body)

    assert await checkpoint_hit() == initial
    await compare(
        f"checkpoint-{len(encoded)}",
        initial,
        {
            "postgres": lambda: source.load_checkpoint(scope),
            "hit": checkpoint_hit,
            "miss": checkpoint_miss,
        },
    )
