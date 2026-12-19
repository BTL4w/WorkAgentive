"""Bind approved Specialist metadata and load selected content after caller authorization.

Persist only pins and decision metadata. The caller owns current actor, tenant, operation and
catalog checks, and must recheck the combined render before each model request.
"""

from hashlib import sha256
from typing import Annotated, Literal, Protocol, Self
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from work_management_ai.model_gateway.contracts import ModelUsage
from work_management_ai.runtime.agent_registry import DEFAULT_AGENT_EVALUATOR_IDS
from work_management_ai.runtime.contracts import AgentId
from work_management_ai.runtime.manifests import (
    AgentMetadata,
    GoalDirectedAgentManifest,
    SkillManifestV2,
    canonical_manifest_fingerprint,
)
from work_management_ai.runtime.policy_guard import risk_within_ceiling
from work_management_ai.runtime.skill_bundle import (
    SkillBundleDescriptor,
    read_skill_instructions,
    read_skill_reference,
)
from work_management_ai.runtime.skill_registry import SkillRegistry, SkillRegistryError

type _Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
type _Version = Annotated[str, AfterValidator(AgentMetadata.validate_version)]
type _Ref = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_.-]*@(0|[1-9]\d*)$")]


class _Contract(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")


class SkillPin(_Contract):
    ref: _Ref
    version: _Version
    manifest_sha256: _Digest
    bundle_sha256: _Digest

    @model_validator(mode="after")
    def check_major(self) -> Self:
        if self.ref.partition("@")[2] != self.version.partition(".")[0]:
            raise ValueError("SKILL_VERSION_CONFLICT")
        return self


class SkillBinding(_Contract):
    agent_id: AgentId
    agent_version: _Version
    operation: str = Field(min_length=1)
    catalog_sha256: _Digest
    pins: tuple[SkillPin, ...]

    @model_validator(mode="after")
    def unique_pins(self) -> Self:
        if len({pin.ref for pin in self.pins}) != len(self.pins):
            raise ValueError("SKILL_NOT_AVAILABLE")
        return self


class SkillBlock(_Contract):
    ref: _Ref
    text: str = Field(repr=False)
    digest: _Digest


def skill_units(text: str) -> int:
    """Conservative UTF-8 bound for supported models, separate from billed tokens."""
    return len(text.encode("utf-8"))


def render_skill_blocks(blocks: tuple[SkillBlock, ...]) -> str:
    text = "\n\n".join(block.text for block in blocks)
    if skill_units(text) > 2000:
        raise ValueError("SKILL_BUDGET_EXCEEDED")
    return text


def _resolve(
    ref: str, registry: SkillRegistry, error: str
) -> tuple[SkillPin, SkillManifestV2, SkillBundleDescriptor]:
    try:
        entry = registry.resolve(ref)
    except SkillRegistryError:
        raise ValueError(error) from None
    if not isinstance(entry.manifest, SkillManifestV2) or entry.bundle is None:
        raise ValueError(error)
    pin = SkillPin(
        ref=ref,
        version=entry.manifest.version,
        manifest_sha256=entry.fingerprint,
        bundle_sha256=canonical_manifest_fingerprint(entry.bundle),
    )
    return pin, entry.manifest, entry.bundle


def bind_skills(
    manifest: GoalDirectedAgentManifest,
    registry: SkillRegistry,
    operation: str,
    refs: tuple[str, ...],
    catalog_sha256: str,
) -> SkillBinding:
    """Bind a trusted release whose agent evaluators have passed AgentRegistry checks."""
    if (
        operation not in manifest.capabilities
        or not set(refs).issubset(manifest.allowed_skills)
        or not DEFAULT_AGENT_EVALUATOR_IDS.issuperset(manifest.evaluators)
    ):
        raise ValueError("SKILL_NOT_AVAILABLE")
    pins: list[SkillPin] = []
    for ref in refs:
        pin, skill, _ = _resolve(ref, registry, "SKILL_NOT_AVAILABLE")
        if (
            manifest.agent.id not in skill.runnable_by_agents
            or not set(skill.allowed_tools).issubset(manifest.allowed_tools)
            or not DEFAULT_AGENT_EVALUATOR_IDS.issuperset(skill.evaluators)
            or not risk_within_ceiling(skill.risk_level, manifest.permissions.risk_ceiling)
        ):
            raise ValueError("SKILL_NOT_AVAILABLE")
        pins.append(pin)
    return SkillBinding(
        agent_id=manifest.agent.id,
        agent_version=manifest.agent.version,
        operation=operation,
        catalog_sha256=catalog_sha256,
        pins=tuple(pins),
    )


def _verify(
    pin: SkillPin, registry: SkillRegistry
) -> tuple[SkillManifestV2, SkillBundleDescriptor]:
    current, manifest, bundle = _resolve(pin.ref, registry, "SKILL_VERSION_CONFLICT")
    if current != pin:
        raise ValueError("SKILL_VERSION_CONFLICT")
    return manifest, bundle


def _block(ref: str, text: str) -> SkillBlock:
    return SkillBlock(ref=ref, text=text, digest=sha256(text.encode()).hexdigest())


def load_verified(
    binding: SkillBinding, refs: tuple[str, ...], registry: SkillRegistry
) -> tuple[SkillBlock, ...]:
    """Preflight the entire selection before opening the first body."""
    pins = {pin.ref: pin for pin in binding.pins}
    if len(refs) > 3 or len(set(refs)) != len(refs) or not set(refs).issubset(pins):
        raise ValueError("SKILL_NOT_AVAILABLE")
    verified = [_verify(pins[ref], registry) for ref in refs]
    blocks = tuple(
        _block(ref, read_skill_instructions(bundle.package, manifest))
        for ref, (manifest, bundle) in zip(refs, verified, strict=True)
    )
    render_skill_blocks(blocks)
    return blocks


def load_reference(pin: SkillPin, resource_id: str, registry: SkillRegistry) -> SkillBlock:
    """Read one companion by ID using a pin from the authorized selection."""
    _, bundle = _verify(pin, registry)
    block = _block(pin.ref, read_skill_reference(bundle, resource_id))
    render_skill_blocks((block,))
    return block


class SkillDecision(_Contract):
    """Selection metadata only. Neither instructions nor the brief belong here."""

    operation: str = Field(pattern=r"^[a-z][a-z0-9_.-]{0,99}$")
    catalog_sha256: _Digest
    revision: int = Field(ge=1)
    visible_refs: tuple[_Ref, ...] = Field(max_length=8)
    proposed_refs: tuple[_Ref, ...] = Field(max_length=3)
    accepted_refs: tuple[_Ref, ...] = Field(max_length=3)
    reason: str = Field(pattern=r"^[A-Z][A-Z0-9_]{0,63}$")

    @model_validator(mode="after")
    def unique(self) -> Self:
        for refs in (self.visible_refs, self.proposed_refs, self.accepted_refs):
            if len(refs) != len(set(refs)):
                raise ValueError("SKILL_DECISION_INVALID")
        if not set(self.proposed_refs) <= set(self.visible_refs):
            raise ValueError("SKILL_DECISION_INVALID")
        return self


class DecisionClaim(_Contract):
    status: Literal["OWNED", "BUSY", "SETTLED", "FAILED"]
    reservation_id: UUID
    revision: int = Field(ge=1)
    decision: SkillDecision | None = None


class SkillDecisionPort(Protocol):
    """Bound by the runtime to one child, operation and fenced allocation."""

    async def claim(self, step: str, binding: SkillBinding) -> DecisionClaim: ...
    async def settle(self, claim: DecisionClaim, decision: SkillDecision) -> None: ...
    async def require_current(self, refs: tuple[str, ...]) -> None: ...
    async def begin_load(self, ref: str, resource_id: str) -> UUID: ...
    async def finish_load(
        self, receipt: UUID, status: Literal["SUCCEEDED", "REJECTED", "FAILED"], digest: str | None
    ) -> None: ...
    async def dispatch(self, operation_id: UUID, refs: tuple[str, ...]) -> None: ...
    async def finish_request(
        self, operation_id: UUID, usage: ModelUsage | None, safe_code: str | None
    ) -> None: ...
