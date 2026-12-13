"""Shared, authenticated copies of immutable session payloads and their metadata."""

import hashlib
from datetime import UTC, datetime
from uuid import UUID

from cryptography.fernet import Fernet, InvalidToken
from pydantic import TypeAdapter, ValidationError

from app.modules.assistant.domain.session import SessionPayload, SessionScope
from app.modules.optimization.application.cache_ports import ReadCachePort

_PAYLOAD = TypeAdapter(SessionPayload)
_TTL = 300


class EncryptedSessionCache:
    def __init__(self, cache: ReadCachePort, namespace: str, key: str):
        self._cache = cache
        self._prefix = f"wm:{namespace}:redis-v1:session-v1:"
        self._cipher = Fernet(key)

    def _key(self, scope: SessionScope, payload_id: UUID) -> str:
        identity = (
            f"{scope.organization_id}:{scope.membership_id}:{scope.conversation_id}:"
            f"{scope.turn_id}:{scope.orchestration_run_id}:{payload_id}"
        )
        return self._prefix + hashlib.sha256(identity.encode()).hexdigest()

    async def get(self, scope: SessionScope, payload_id: UUID) -> SessionPayload | None:
        key = self._key(scope, payload_id)
        data = await self._cache.get(key)
        if data is None:
            return None
        try:
            raw = self._cipher.decrypt(data, ttl=_TTL)
            # Bind the ciphertext to this exact namespace and scope even on a copied entry.
            if not raw.startswith(key.encode()):
                return None
            value = _PAYLOAD.validate_json(raw[len(key) :])
        except (InvalidToken, ValidationError):
            return None
        if value.kind == "CHECKPOINT" or value.expires_at <= datetime.now(UTC):
            return None
        return value

    async def put(self, scope: SessionScope, value: SessionPayload) -> None:
        ttl = min(_TTL, (value.expires_at - datetime.now(UTC)).total_seconds())
        if value.kind == "CHECKPOINT" or ttl < 0.001:
            return
        key = self._key(scope, value.id)
        data = self._cipher.encrypt(key.encode() + _PAYLOAD.dump_json(value))
        await self._cache.put(key, data, ttl_ms=int(ttl * 1000))
