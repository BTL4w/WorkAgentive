"""Admission boundary for durable Assistant driver pins."""

import json
from dataclasses import dataclass
from typing import Literal, Protocol, Self
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    ValidationError,
    field_validator,
    model_validator,
)

from app.modules.assistant.application.skill_policy import (
    SkillPolicyError,
    SkillPolicyPort,
    SkillPolicySnapshot,
)
from app.modules.assistant.domain.session import SessionError
from app.modules.identity.domain.auth import AuthenticatedActor
from work_management_ai.runtime.request_budget import ProfileVersion
from work_management_ai.runtime.specialist_skills import SkillBinding
from work_management_ai.runtime.tool_loop_contracts import VersionPin

_BINDINGS = TypeAdapter(tuple[SkillBinding, ...])


class SkillRelease(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, revalidate_instances="always")

    release_id: str = Field(min_length=1, max_length=100)
    mode: Literal["forced", "auto", "planning"]
    bindings: tuple[SkillBinding, ...] = Field(min_length=1)

    @field_validator("bindings", mode="before")
    @classmethod
    def parse_saved_bindings(cls, value: object) -> object:
        # JSONB returns lists and enum strings. Keep SkillBinding's strict JSON validation.
        if isinstance(value, list):
            return _BINDINGS.validate_json(json.dumps(value))
        return value

    @model_validator(mode="after")
    def check_bindings(self) -> Self:
        keys = {(item.agent_id, item.operation) for item in self.bindings}
        if len(keys) != len(self.bindings) or any(not item.pins for item in self.bindings):
            raise ValueError("DRIVER_PIN_MISMATCH")
        return self

    def check_policy(self, actor: AuthenticatedActor, policy: SkillPolicySnapshot | None) -> None:
        if policy is None:
            raise SkillPolicyError("SKILL_POLICY_UNAVAILABLE")
        for binding in self.bindings:
            policy.require_current(actor, binding, tuple(pin.ref for pin in binding.pins))

    async def require_current(
        self, actor: AuthenticatedActor, policy: SkillPolicyPort | None
    ) -> None:
        if policy is None:
            raise SkillPolicyError("SKILL_POLICY_UNAVAILABLE")
        for binding in self.bindings:
            await policy.require_current(actor, binding, tuple(pin.ref for pin in binding.pins))


class ContextRecoveryPin(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, revalidate_instances="always")

    policy: Literal["smaller-prompt-v1"]
    profile: ProfileVersion


class PinnedDriver(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, revalidate_instances="always")

    driver: Literal["tool_loop"] = "tool_loop"
    driver_version: str = Field(min_length=1, max_length=64)
    agent_version: str = Field(min_length=1, max_length=64)
    manifest_fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")
    prompt_version: str = Field(min_length=1, max_length=64)
    workflow_id: str = Field(min_length=1, max_length=100)
    contract_version: Literal["2.0", "2.1"] = "2.0"
    model_provider: Literal["mock", "openai", "openrouter", "codex_proxy"]
    model_ref: str = Field(min_length=1, max_length=200)
    tool_versions: tuple[VersionPin, ...]
    specialist_versions: tuple[VersionPin, ...]
    skill_versions: tuple[VersionPin, ...]
    skill_bundle_fingerprints: tuple[VersionPin, ...]
    context_recovery: ContextRecoveryPin | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    skill_release: SkillRelease | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def check_release_contract(self) -> Self:
        if self.context_recovery is None and "context_recovery" in self.model_fields_set:
            raise ValueError("DRIVER_PIN_MISMATCH")
        if self.contract_version == "2.0":
            if "skill_release" in self.model_fields_set:
                raise ValueError("DRIVER_PIN_MISMATCH")
        elif self.skill_release is None:
            raise ValueError("DRIVER_PIN_MISMATCH")
        return self

    @classmethod
    def from_saved(cls, raw: object) -> Self:
        try:
            return cls.model_validate(raw)
        except ValidationError:
            raise SessionError("DRIVER_PIN_MISMATCH") from None


@dataclass(frozen=True, slots=True)
class ContinuationAdmission:
    wait_id: UUID
    expected_version: int
    pin: PinnedDriver


class DriverAdmissionPort(Protocol):
    def select(
        self,
        actor: AuthenticatedActor,
        *,
        verified_action: bool,
        continuation_source: PinnedDriver | Literal["legacy"] | None,
        policy: SkillPolicySnapshot | None = None,
    ) -> PinnedDriver | None: ...
