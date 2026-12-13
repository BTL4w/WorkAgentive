"""Optional cache settings cannot enable network access or override time budgets."""

import pytest
from pydantic import SecretStr, ValidationError

from app.core.config import Settings


def test_enabled_cache_requires_an_explicit_redis_url() -> None:
    with pytest.raises(ValidationError):
        Settings(read_cache_enabled=True)


@pytest.mark.parametrize(
    "url",
    [
        "redis://localhost:6379/0?socket_timeout=10",
        "http://localhost:6379",
        "redis://localhost:6379/0#fragment",
    ],
)
def test_redis_url_cannot_override_connection_policy(url: str) -> None:
    with pytest.raises(ValidationError):
        Settings(read_cache_enabled=True, redis_url=SecretStr(url))


@pytest.mark.asyncio
async def test_disabled_cache_works_without_a_redis_connection() -> None:
    from app.modules.optimization.adapters.redis_runtime import create_redis_runtime

    runtime = create_redis_runtime(Settings(read_cache_enabled=False))
    try:
        assert runtime.client is None
        assert await runtime.read_cache.get("wm:test:key") is None
        assert not await runtime.read_cache.put("wm:test:key", b"payload", ttl_ms=1_000)
    finally:
        await runtime.aclose()


def test_admission_requires_explicit_url_and_positive_trusted_limits() -> None:
    with pytest.raises(ValidationError):
        Settings(ai_admission_enabled=True)
    with pytest.raises(ValidationError):
        Settings(ai_admission_actor_limit=0)
    with pytest.raises(ValidationError):
        Settings(retrieval_admission_enabled=True)
    with pytest.raises(ValidationError):
        Settings(retrieval_admission_org_limit=0)
    assert not Settings().ai_admission_enabled
    assert not Settings().retrieval_admission_enabled
    assert not Settings().login_throttle_enabled
    with pytest.raises(ValidationError, match="RATE_LIMIT_HASH_KEY_REQUIRED"):
        Settings(login_throttle_enabled=True, redis_url=SecretStr("redis://localhost:1/0"))
    with pytest.raises(ValidationError):
        Settings(
            login_throttle_enabled=True,
            redis_url=SecretStr("redis://localhost:1/0"),
            rate_limit_hash_key=SecretStr("short"),
        )


@pytest.mark.asyncio
async def test_admission_can_run_with_read_cache_disabled() -> None:
    from app.modules.optimization.adapters.redis_runtime import create_redis_runtime

    runtime = create_redis_runtime(
        Settings(ai_admission_enabled=True, redis_url=SecretStr("redis://localhost:1/0"))
    )
    try:
        assert runtime.client is not None and runtime.limiter is not None
        assert runtime.leases is None
        assert await runtime.read_cache.get("wm:test:key") is None
    finally:
        await runtime.aclose()


def test_enabled_retrieval_admission_requires_runtime_injection() -> None:
    from typing import Any, cast

    from app.modules.retrieval.adapters.composition import build_retrieval_runtime

    with pytest.raises(ValueError, match="RETRIEVAL_LIMITER_REQUIRED"):
        build_retrieval_runtime(
            settings=Settings(
                retrieval_admission_enabled=True, redis_url=SecretStr("redis://localhost:1/0")
            ),
            sessions=cast(Any, None),
            actors=cast(Any, None),
            tools=cast(Any, None),
            transactions=cast(Any, None),
        )


@pytest.mark.asyncio
async def test_answer_preview_is_opt_in_and_requires_a_redis_url() -> None:
    from app.modules.optimization.adapters.redis_runtime import create_redis_runtime

    assert create_redis_runtime(Settings()).answer_preview is None
    with pytest.raises(ValidationError, match="REDIS_URL_REQUIRED"):
        Settings(assistant_answer_preview_enabled=True)

    runtime = create_redis_runtime(
        Settings(
            assistant_answer_preview_enabled=True, redis_url=SecretStr("redis://localhost:1/0")
        )
    )
    try:
        assert runtime.answer_preview is not None
        assert runtime.wakeup is None
    finally:
        await runtime.aclose()


def test_session_cache_requires_dedicated_key_and_redis(monkeypatch: pytest.MonkeyPatch) -> None:
    from cryptography.fernet import Fernet

    monkeypatch.setenv("APP_SESSION_CACHE_KEY", "")
    assert Settings().session_cache_key is None
    with pytest.raises(ValidationError, match="INVALID_SESSION_CACHE_KEY"):
        Settings(session_cache_key=SecretStr("invalid"))
    with pytest.raises(ValidationError, match="REDIS_URL_REQUIRED"):
        Settings(session_cache_key=SecretStr(Fernet.generate_key().decode()))
