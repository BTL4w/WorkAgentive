"""Bounded, process-local fan-out for the non-replayable Redis preview channel."""

import asyncio
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import cast

from pydantic import ValidationError
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.modules.assistant.application.answer_preview import (
    PREVIEW_LIFETIME_SECONDS,
    PREVIEW_WIRE_BYTES,
    AnswerPreviewFrame,
    AnswerPreviewScope,
)

_MAX_SUBSCRIPTIONS = 1000
_QUEUE_SIZE = 32


class RedisAnswerPreview:
    def __init__(self, commands: Redis, subscriber: Redis, namespace: str) -> None:
        self._commands, self._subscriber, self._namespace = commands, subscriber, namespace
        self._listeners: dict[str, set[asyncio.Queue[AnswerPreviewFrame]]] = {}
        self._subscriber_count = 0
        self._changed = asyncio.Event()
        self._reader: asyncio.Task[None] | None = None

    def channel(self, scope: AnswerPreviewScope) -> str:
        return (
            f"wm:{self._namespace}:draft:org:{scope.organization_id}:"
            f"membership:{scope.membership_id}:conversation:{scope.conversation_id}"
        )

    async def publish(self, frame: AnswerPreviewFrame) -> bool:
        try:
            await self._commands.publish(  # pyright: ignore[reportUnknownMemberType]
                self.channel(frame.scope), frame.model_dump_json(exclude_none=True)
            )
            return True
        except (RedisError, OSError, TimeoutError):
            return False

    @asynccontextmanager
    async def subscribe(
        self, scope: AnswerPreviewScope
    ) -> AsyncGenerator[AsyncIterator[AnswerPreviewFrame]]:
        async def frames(
            queue: asyncio.Queue[AnswerPreviewFrame] | None,
        ) -> AsyncIterator[AnswerPreviewFrame]:
            while queue is not None:
                yield await queue.get()

        if self._subscriber_count >= _MAX_SUBSCRIPTIONS:
            yield frames(None)
            return
        channel = self.channel(scope)
        queue: asyncio.Queue[AnswerPreviewFrame] = asyncio.Queue(maxsize=_QUEUE_SIZE)
        self._listeners.setdefault(channel, set()).add(queue)
        self._subscriber_count += 1
        self._changed.set()
        if self._reader is None:
            self._reader = asyncio.create_task(self._listen())
        try:
            yield frames(queue)
        finally:
            self._subscriber_count -= 1
            listeners = self._listeners[channel]
            listeners.remove(queue)
            if not listeners:
                del self._listeners[channel]
            self._changed.set()

    def _deliver(self, message: object) -> None:
        if not isinstance(message, dict):
            return
        record = cast(dict[str, object], message)
        channel, data = record.get("channel"), record.get("data")
        if (
            not isinstance(channel, bytes)
            or not isinstance(data, bytes)
            or len(data) > PREVIEW_WIRE_BYTES
        ):
            return
        try:
            subscribed = channel.decode("ascii")
            frame = AnswerPreviewFrame.model_validate_json(data)
        except (UnicodeDecodeError, ValidationError, ValueError):
            return
        ttl = (frame.expires_at - datetime.now(UTC)).total_seconds()
        if not 0 < ttl <= PREVIEW_LIFETIME_SECONDS or subscribed != self.channel(frame.scope):
            return
        for queue in self._listeners.get(subscribed, ()):
            if queue.full():
                # Clearing a backlog creates a detectable gap without replaying old text.
                while not queue.empty():
                    queue.get_nowait()
            queue.put_nowait(frame)

    async def _listen(self) -> None:
        while True:
            if not self._listeners:
                self._changed.clear()
                await self._changed.wait()
            try:
                async with self._subscriber.pubsub() as pubsub:  # pyright: ignore[reportUnknownMemberType]
                    active: set[str] = set()
                    while self._listeners:
                        desired = set(self._listeners)
                        async with asyncio.timeout(0.1):
                            if desired - active:
                                await pubsub.subscribe(*sorted(desired - active))
                            if active - desired:
                                await pubsub.unsubscribe(*sorted(active - desired))  # pyright: ignore[reportUnknownMemberType]
                        active = desired
                        message = cast(
                            object,
                            await pubsub.get_message(ignore_subscribe_messages=True, timeout=0.05),
                        )
                        self._deliver(message)
            except (RedisError, OSError, TimeoutError):
                for listeners in self._listeners.values():
                    for queue in listeners:
                        while not queue.empty():
                            queue.get_nowait()
                await asyncio.sleep(0.25)

    async def aclose(self) -> None:
        if self._reader is not None:
            self._reader.cancel()
            await asyncio.gather(self._reader, return_exceptions=True)
            self._reader = None
        await self._subscriber.aclose()
