"""One lazy, bounded Redis command pool per API/worker process."""

from dataclasses import dataclass
from urllib.parse import unquote, urlsplit

from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff

from app.core.config import Settings
from app.modules.assistant.adapters.redis_answer_preview import RedisAnswerPreview
from app.modules.optimization.adapters.redis_cache import DisabledReadCache, RedisReadCache
from app.modules.optimization.adapters.redis_lease import RedisCacheLeases
from app.modules.optimization.adapters.redis_limiter import RedisRateLimiter
from app.modules.optimization.adapters.redis_wakeup import RedisWakeup
from app.modules.optimization.application.admission import RateLimitPort
from app.modules.optimization.application.cache_ports import ReadCachePort
from app.modules.optimization.application.single_flight import CacheLeasePort


@dataclass
class RedisRuntime:
    client: Redis | None
    namespace: str
    read_cache: ReadCachePort
    leases: CacheLeasePort | None = None
    limiter: RateLimitPort | None = None
    wakeup: RedisWakeup | None = None
    answer_preview: RedisAnswerPreview | None = None

    async def aclose(self) -> None:
        if self.answer_preview is not None:
            await self.answer_preview.aclose()
        if self.wakeup is not None:
            await self.wakeup.aclose()
        if self.client is not None:
            await self.client.aclose()


def create_redis_runtime(settings: Settings) -> RedisRuntime:
    namespace = f"{settings.environment}:{settings.redis_namespace}"
    if (
        not (
            settings.session_cache_key is not None
            or settings.read_cache_enabled
            or settings.ai_admission_enabled
            or settings.retrieval_admission_enabled
            or settings.login_throttle_enabled
            or settings.redis_wakeup_enabled
            or settings.assistant_answer_preview_enabled
        )
        or settings.redis_url is None
    ):
        return RedisRuntime(None, namespace, DisabledReadCache())
    url = urlsplit(settings.redis_url.get_secret_value())
    client = Redis(
        host=url.hostname or "localhost",
        port=url.port or 6379,
        db=0,
        username=unquote(url.username) if url.username is not None else None,
        password=unquote(url.password) if url.password is not None else None,
        ssl=url.scheme == "rediss",
        decode_responses=False,
        socket_timeout=0.025,
        socket_connect_timeout=0.025,
        max_connections=20,
        retry=Retry(NoBackoff(), 0),
        protocol=2,
    )
    cache = RedisReadCache(client, namespace)

    def subscriber() -> Redis:
        return Redis(
            host=url.hostname or "localhost",
            port=url.port or 6379,
            db=0,
            username=unquote(url.username) if url.username is not None else None,
            password=unquote(url.password) if url.password is not None else None,
            ssl=url.scheme == "rediss",
            decode_responses=False,
            socket_timeout=None,
            socket_connect_timeout=0.05,
            max_connections=2,
            retry=Retry(NoBackoff(), 0),
            protocol=2,
        )

    wakeup = RedisWakeup(client, subscriber(), namespace) if settings.redis_wakeup_enabled else None
    preview = (
        RedisAnswerPreview(client, subscriber(), namespace)
        if settings.assistant_answer_preview_enabled
        else None
    )
    return RedisRuntime(
        client,
        namespace,
        cache if settings.read_cache_enabled else DisabledReadCache(),
        RedisCacheLeases(client, namespace, available=cache.allow_leases)
        if settings.read_cache_enabled
        else None,
        RedisRateLimiter(client, namespace),
        wakeup,
        preview,
    )
