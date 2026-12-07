"""Existing evidence blocks are projected through current source access on every read."""

import json
from typing import Any, Literal, cast
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from app.modules.assistant.domain.models import MAX_PUBLIC_PAYLOAD_BYTES, json_payload_bytes
from app.modules.identity.domain.auth import AuthenticatedActor
from app.modules.retrieval.application.budget_service import RetrievalBudgetService
from app.modules.retrieval.domain.state import RetrievalSnapshot
from work_management_ai.agents.retrieve.contracts import SourceBinding
from work_management_ai.agents.retrieve.passages import select_page_passages
from work_management_ai.runtime.contracts import (
    RetrievalAnswerResponseBlock,
    RetrievalClaim,
    RetrievalSource,
)

_SHORT_EXCERPT_CHARS = 200


def _source(snapshot: RetrievalSnapshot) -> RetrievalSource:
    source = snapshot.source
    return RetrievalSource(
        evidence_id=snapshot.id,
        title=source.title,
        canonical_url=source.url.value,
        method=source.method,
        excerpt=source.text,
        published_at=source.published_at,
        source_fetched_at=source.source_fetched_at,
    )


def _display_source(source: RetrievalSource, claims: tuple[RetrievalClaim, ...]) -> RetrievalSource:
    # Keep full snapshots out of the size-limited conversation and event views.
    if (
        len(source.excerpt) <= 1000
        and len(json.dumps(source.excerpt, ensure_ascii=False).encode()) <= 1250
    ):
        return source
    query = " ".join(claim.text for claim in claims if source.evidence_id in claim.evidence_ids)
    passages = select_page_passages(
        source.excerpt, query or source.title, max_passages=1, max_chars=1000, max_text_bytes=1250
    )
    return source.model_copy(
        update={"excerpt": passages[0].text if passages else source.excerpt[:_SHORT_EXCERPT_CHARS]}
    )


def _fit_retrieval_cards(blocks: list[Any]) -> list[Any]:
    indexes = [
        index
        for index, block in enumerate(blocks)
        if isinstance(block, dict)
        and cast(dict[str, Any], block).get("kind") == "retrieval_answer"
        and cast(dict[str, Any], block).get("availability") == "AVAILABLE"
    ]
    if not indexes:
        return blocks
    # Ref-only storage can fit even when the same message expands past the public limit.
    excess = json_payload_bytes(blocks) - MAX_PUBLIC_PAYLOAD_BYTES
    if excess <= 0:
        return blocks
    for index in reversed(indexes):
        block = cast(dict[str, Any], blocks[index])
        sources = cast(list[dict[str, Any]], block["sources"])
        compact: dict[str, Any] = {
            **block,
            "sources": [
                {**source, "excerpt": source["excerpt"][:_SHORT_EXCERPT_CHARS]}
                for source in sources
            ],
        }
        blocks[index] = compact
        excess -= json_payload_bytes(block) - json_payload_bytes(compact)
        if excess <= 0:
            return blocks
    for index in reversed(indexes):
        block = cast(dict[str, Any], blocks[index])
        compact = {
            **block,
            "availability": "UNAVAILABLE",
            "claims": [],
            "sources": [],
            "limitations": [],
        }
        blocks[index] = compact
        excess -= json_payload_bytes(block) - json_payload_bytes(compact)
        if excess <= 0:
            break
    return blocks


class StoredRetrievalAnswer(BaseModel):
    """Private operational DTO. Excerpts, titles and URLs are never copied here."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    kind: Literal["retrieval_answer"] = "retrieval_answer"
    schema_version: Literal["1.0"] = "1.0"
    context_run_id: UUID
    outcome: str
    claims: tuple[RetrievalClaim, ...] = Field(default=(), max_length=12)
    source_refs: tuple[SourceBinding, ...] = Field(default=(), max_length=8)
    limitations: tuple[str, ...] = Field(default=(), max_length=16)
    observed_at: AwareDatetime

    @model_validator(mode="after")
    def validate_refs(self) -> "StoredRetrievalAnswer":
        ids = {ref.evidence_id for ref in self.source_refs}
        if len(ids) != len(self.source_refs) or any(
            not set(claim.evidence_ids).issubset(ids) for claim in self.claims
        ):
            raise ValueError("RETRIEVAL_CITATION_INVALID")
        return self


class RetrievalBlockProjector:
    def __init__(self, budgets: RetrievalBudgetService, previous: Any = None):
        self.budgets, self.previous = budgets, previous

    async def prepare_for_storage(self, actor: AuthenticatedActor, value: Any) -> Any:
        if isinstance(value, (list, tuple)):
            return [await self.prepare_for_storage(actor, item) for item in cast(list[Any], value)]
        if not isinstance(value, dict):
            return value
        value = cast(dict[str, Any], value)
        if value.get("kind") == "retrieval_answer":
            block = RetrievalAnswerResponseBlock.model_validate(value)
            try:
                snapshots = await self.budgets.projection_sources(
                    actor,
                    block.context_run_id,
                    tuple(source.evidence_id for source in block.sources),
                )
            except ValueError as error:
                # bind() checked membership/tenant/owner before this operational status.
                # A failed provider result with no evidence can retain its safe outage
                # outcome; no failed-run source or claim is reused.
                if (
                    str(error) != "RETRIEVAL_RUN_STOPPED"
                    or block.outcome != "SOURCE_UNAVAILABLE"
                    or block.sources
                    or block.claims
                ):
                    raise
                snapshots = ()
            sources = tuple(_source(snapshot) for snapshot in snapshots)
            if block.sources != sources:
                raise ValueError("RETRIEVAL_SOURCE_UNAVAILABLE")
            stored = StoredRetrievalAnswer(
                context_run_id=block.context_run_id,
                outcome=block.outcome,
                claims=block.claims,
                source_refs=tuple(
                    SourceBinding(evidence_id=snapshot.id, fingerprint=snapshot.source.fingerprint)
                    for snapshot in snapshots
                ),
                limitations=block.limitations,
                observed_at=block.observed_at,
            )
            return stored.model_dump(mode="json")
        prepared = {
            key: await self.prepare_for_storage(actor, item)
            if isinstance(item, (dict, list, tuple))
            else item
            for key, item in value.items()
        }
        if value.get("kind") == "work_evidence":
            return await self.project(actor, prepared)
        if "kind" in value and self.previous is not None:
            return await self.previous.project(actor, prepared)
        return prepared

    async def recover_retrieval_answer(
        self, actor: AuthenticatedActor, value: dict[str, Any], /
    ) -> dict[str, Any]:
        return await self._hydrate(actor, value, display=False)

    async def _hydrate(
        self, actor: AuthenticatedActor, value: dict[str, Any], *, display: bool
    ) -> dict[str, Any]:
        stored = StoredRetrievalAnswer.model_validate(value)
        try:
            snapshots = await self.budgets.projection_sources(
                actor,
                stored.context_run_id,
                tuple(ref.evidence_id for ref in stored.source_refs),
                expected_hashes=tuple(ref.fingerprint for ref in stored.source_refs),
            )
            sources = tuple(_source(snapshot) for snapshot in snapshots)
            if display:
                sources = tuple(_display_source(source, stored.claims) for source in sources)
            return RetrievalAnswerResponseBlock.model_validate(
                {**stored.model_dump(exclude={"source_refs"}), "sources": sources}
            ).model_dump(mode="json")
        except ValueError as error:
            availability = (
                "EXPIRED"
                if str(error) in {"RETRIEVAL_CONTEXT_EXPIRED", "RETRIEVAL_SOURCE_EXPIRED"}
                else "UNAVAILABLE"
            )
            return RetrievalAnswerResponseBlock.model_validate(
                dict(
                    context_run_id=stored.context_run_id,
                    outcome=stored.outcome,
                    claims=[],
                    sources=[],
                    limitations=[],
                    observed_at=stored.observed_at,
                    availability=availability,
                )
            ).model_dump(mode="json")

    async def project(self, actor: AuthenticatedActor, value: Any) -> Any:
        if isinstance(value, (list, tuple)):
            blocks = [await self.project(actor, item) for item in cast(list[Any], value)]
            return _fit_retrieval_cards(blocks)
        if not isinstance(value, dict):
            return value
        value = cast(dict[str, Any], value)
        if value.get("kind") == "retrieval_answer":
            try:
                if value.get("availability") in {"EXPIRED", "UNAVAILABLE"}:
                    # A scrubbed, metadata-only placeholder is already a public value.
                    # It cannot be rehydrated or promoted back to available evidence.
                    return RetrievalAnswerResponseBlock.model_validate(value).model_dump(
                        mode="json"
                    )
                stored = (
                    value
                    if "source_refs" in value
                    else await self.prepare_for_storage(actor, value)
                )
                return await self._hydrate(actor, stored, display=True)
            except ValueError:
                return {
                    "kind": "text",
                    "text": "Web evidence unavailable / Nguồn web không còn khả dụng.",
                }
        if value.get("kind") == "work_evidence" and any(
            ref.get("resource_type") == "WEB_SOURCE_SNAPSHOT" for ref in value.get("evidence", [])
        ):
            try:
                refs = value["evidence"]
                if any(
                    ref.get("resource_type") != "WEB_SOURCE_SNAPSHOT" or ref.get("version") != 1
                    for ref in refs
                ):
                    raise ValueError("RETRIEVAL_SOURCE_UNAVAILABLE")
                await self.budgets.validate_source_ids(
                    actor, tuple(UUID(ref["resource_id"]) for ref in refs)
                )
                return value
            except ValueError:
                return {
                    "kind": "text",
                    "text": "Web evidence unavailable / Nguồn web không còn khả dụng.",
                }
        nested = {
            key: await self.project(actor, item) if isinstance(item, (dict, list, tuple)) else item
            for key, item in value.items()
        }
        return await self.previous.project(actor, nested) if self.previous else nested
