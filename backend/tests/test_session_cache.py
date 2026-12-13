"""Encrypted session copies are short-lived and bound to a single reader and run."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet

from app.modules.assistant.adapters.session_cache import EncryptedSessionCache
from app.modules.assistant.application.session_service import fingerprint
from app.modules.assistant.domain.session import SessionPayload, SessionScope


class SingleSlot:
    """Return the same bytes for every key to simulate a misrouted cache hit."""

    data: bytes | None = None
    ttl_ms = 0

    async def get(self, key: str) -> bytes | None:
        return self.data

    async def put(self, key: str, payload: bytes, *, ttl_ms: int) -> bool:
        self.data, self.ttl_ms = payload, ttl_ms
        return True


@pytest.mark.asyncio
async def test_ciphertext_scope_expiry_and_key_rotation() -> None:
    slot = SingleSlot()
    key = Fernet.generate_key().decode()
    cache = EncryptedSessionCache(slot, "test:one", key)
    scope = SessionScope(uuid4(), uuid4(), uuid4(), uuid4(), uuid4())
    now = datetime.now(UTC)
    body = {"text": "private-example", "null": None}
    entry = SessionPayload(
        uuid4(),
        scope.organization_id,
        scope.orchestration_run_id,
        "CONTEXT",
        "RAW_CONTEXT",
        body,
        fingerprint(body),
        now,
        now + timedelta(hours=1),
    )
    await cache.put(scope, entry)
    assert slot.ttl_ms == 300_000
    assert slot.data is not None and b"private-example" not in slot.data
    assert await cache.get(scope, entry.id) == entry
    assert await cache.get(scope, uuid4()) is None
    for field in (
        "organization_id",
        "membership_id",
        "conversation_id",
        "turn_id",
        "orchestration_run_id",
    ):
        assert await cache.get(replace(scope, **{field: uuid4()}), entry.id) is None
    assert await EncryptedSessionCache(slot, "test:two", key).get(scope, entry.id) is None
    rotated = EncryptedSessionCache(slot, "test:one", Fernet.generate_key().decode())
    assert await rotated.get(scope, entry.id) is None
    slot.data = b"corrupt"
    assert await cache.get(scope, entry.id) is None
    await cache.put(scope, replace(entry, expires_at=now + timedelta(seconds=15)))
    assert 0 < slot.ttl_ms <= 15_000
    slot.data = None
    await cache.put(scope, replace(entry, expires_at=now))
    await cache.put(scope, replace(entry, kind="CHECKPOINT"))
    assert slot.data is None
