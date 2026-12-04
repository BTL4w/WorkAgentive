"""Ephemeral answer fragments. These frames do not belong to the durable event log."""

import asyncio
from collections.abc import AsyncIterator, Iterator
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal, Protocol, Self
from uuid import UUID, uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from work_management_ai.model_gateway.answer_preview import (
    MAX_PREVIEW_BLOCKS,
    MAX_PREVIEW_CHARACTERS,
)
from work_management_ai.runtime.tool_loop_contracts import RunLease

PREVIEW_LIFETIME_SECONDS = 60
PREVIEW_PART_BYTES = 4096
PREVIEW_WIRE_BYTES = 32 * 1024
_BATCH_SECONDS = 0.1


@dataclass(frozen=True, slots=True)
class AnswerPreviewScope:
    organization_id: UUID
    membership_id: UUID
    conversation_id: UUID


class AnswerPreviewFrame(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    organization_id: UUID
    membership_id: UUID
    conversation_id: UUID
    turn_id: UUID
    orchestration_run_id: UUID
    job_id: UUID
    job_attempt: int = Field(ge=1)
    fence: int = Field(ge=1)
    attempt_id: UUID
    offset: int = Field(ge=0, le=MAX_PREVIEW_CHARACTERS)
    expires_at: AwareDatetime
    kind: Literal["append", "abort"]
    block_index: int | None = Field(default=None, ge=0, lt=MAX_PREVIEW_BLOCKS)
    text: str | None = Field(default=None, min_length=1, max_length=PREVIEW_PART_BYTES)

    @property
    def scope(self) -> AnswerPreviewScope:
        return AnswerPreviewScope(self.organization_id, self.membership_id, self.conversation_id)

    @model_validator(mode="after")
    def valid_payload(self) -> Self:
        if self.kind == "append":
            if (
                self.block_index is None
                or self.text is None
                or len(self.text.encode()) > PREVIEW_PART_BYTES
            ):
                raise ValueError("invalid append frame")
        elif self.block_index is not None or self.text is not None:
            raise ValueError("invalid abort frame")
        return self

    def public_json(self, *, abort: bool = False) -> str:
        hidden = {
            "organization_id",
            "membership_id",
            "job_id",
            "job_attempt",
            "fence",
            "expires_at",
        }
        if abort:
            return self.model_copy(
                update={"kind": "abort", "block_index": None, "text": None}
            ).public_json()
        return self.model_dump_json(exclude=hidden, exclude_none=True)


class AnswerPreviewPort(Protocol):
    async def publish(self, frame: AnswerPreviewFrame) -> bool: ...

    def subscribe(
        self, scope: AnswerPreviewScope
    ) -> AbstractAsyncContextManager[AsyncIterator[AnswerPreviewFrame]]: ...


def _split_text(text: str) -> Iterator[str]:
    start = size = 0
    for index, character in enumerate(text):
        width = len(character.encode())
        if size + width > PREVIEW_PART_BYTES:
            yield text[start:index]
            start, size = index, 0
        size += width
    if start < len(text):
        yield text[start:]


class BufferedAnswerPreview:
    """Send the first text immediately, then publish at most one batch per interval."""

    def __init__(self, port: AnswerPreviewPort, lease: RunLease) -> None:
        if lease.job_attempt is None:
            raise ValueError("preview requires a job attempt")
        self._port = port
        self._lease = lease
        self._job_attempt = lease.job_attempt
        self._attempt_id = uuid4()
        self._offset = 0
        self._expires_at: datetime | None = None
        self._buffer: dict[int, list[str]] = {}
        self._published_text: list[str] = []
        self._closed = False
        self._lock = asyncio.Lock()
        self._timer: asyncio.Task[None] | None = None

    async def _publish(
        self,
        kind: Literal["append", "abort"],
        block_index: int | None = None,
        text: str | None = None,
    ) -> None:
        scope = self._lease.scope
        assert self._expires_at is not None
        sent = await self._port.publish(
            AnswerPreviewFrame(
                organization_id=scope.organization_id,
                membership_id=scope.membership_id,
                conversation_id=scope.conversation_id,
                turn_id=scope.turn_id,
                orchestration_run_id=scope.orchestration_run_id,
                job_id=self._lease.job_id,
                job_attempt=self._job_attempt,
                fence=self._lease.fencing_token,
                attempt_id=self._attempt_id,
                offset=self._offset,
                expires_at=self._expires_at,
                kind=kind,
                block_index=block_index,
                text=text,
            )
        )
        if sent:
            self._offset += 1
            if kind == "append" and block_index == 0 and text is not None:
                self._published_text.append(text)
        else:
            self._closed = True

    async def append(self, block_index: int, text: str) -> None:
        now = datetime.now(UTC)
        if self._closed:
            return
        if self._expires_at is None:
            self._expires_at = now + timedelta(seconds=PREVIEW_LIFETIME_SECONDS)
        elif self._expires_at <= now:
            return
        self._buffer.setdefault(block_index, []).append(text)
        if self._offset == 0:
            await self.flush()
        elif self._timer is None:
            self._timer = asyncio.create_task(self._flush_later())

    async def _flush_later(self) -> None:
        try:
            await asyncio.sleep(_BATCH_SECONDS)
            await self.flush()
        finally:
            self._timer = None
            # Chunks may have arrived while the previous batch was publishing.
            if self._buffer and not self._closed:
                self._timer = asyncio.create_task(self._flush_later())

    async def flush(self) -> None:
        async with self._lock:
            buffer, self._buffer = self._buffer, {}
            if self._expires_at is None:
                return
            for index, pieces in buffer.items():
                for part in _split_text("".join(pieces)):
                    if self._closed or self._expires_at <= datetime.now(UTC):
                        return
                    await self._publish("append", index, part)

    async def abort(self) -> None:
        async with self._lock:
            self._buffer.clear()
            self._published_text.clear()
            if self._timer is not None and self._timer is not asyncio.current_task():
                self._timer.cancel()
            previous, self._closed = self._closed, True
            if (
                not previous
                and self._offset
                and self._expires_at is not None
                and self._expires_at > datetime.now(UTC)
            ):
                await self._publish("abort")

    async def keep_text(self) -> str | None:
        await self.flush()
        async with self._lock:
            if self._closed:
                return None
            self._closed = True
            if self._timer is not None:
                self._timer.cancel()
            return "".join(self._published_text) or None
