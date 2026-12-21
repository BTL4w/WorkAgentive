"""Run-local, read-only investigation guidance for the opt-in Work release."""

from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from work_management_ai.runtime.manifests import GoalDirectedAgentManifest
from work_management_ai.runtime.skill_registry import SkillRegistry
from work_management_ai.runtime.specialist_skills import (
    SkillBinding,
    SkillBlock,
    SkillDecision,
    SkillDecisionPort,
    bind_skills,
    load_verified,
)
from work_management_ai.runtime.specialist_tool_loop import SpecialistLoopStop

GOAL_WORK_VERSION = "1.7.0"
GOAL_WORK_MANIFEST = "agent.v1_7.yaml"
ADAPTIVE_WORK_VERSION = "1.6.0"
ADAPTIVE_WORK_MANIFEST = "agent.v1_6.yaml"
LIVE_WORK_VERSION = "1.5.0"
LIVE_WORK_MANIFEST = "agent.v1_5.yaml"
SKILL_WORK_VERSION = "1.4.0"
SKILL_WORK_MANIFEST = "agent.v1_4.yaml"
WORK_SKILL_RESOURCES = (("work_management_ai.skills.investigate_project_risk", "skill.yaml"),)


@cache
def work_skill_registry() -> SkillRegistry:
    return SkillRegistry.from_resources(WORK_SKILL_RESOURCES)


class WorkSkillContext(BaseModel):
    """Only the trusted runtime supplies a binding. Never accept caller-provided text."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    binding: SkillBinding
    refs: tuple[str, ...]
    blocks: tuple[SkillBlock, ...] = Field(default=(), exclude=True, repr=False)

    def load(self, manifest: GoalDirectedAgentManifest) -> "WorkSkillContext":
        """Resolve the authorized selection against this release after the actor check."""
        if self.blocks or manifest.agent.version not in (
            SKILL_WORK_VERSION,
            LIVE_WORK_VERSION,
            ADAPTIVE_WORK_VERSION,
            GOAL_WORK_VERSION,
        ):
            raise ValueError("SKILL_NOT_AVAILABLE")
        registry = work_skill_registry()
        expected = bind_skills(
            manifest,
            registry,
            "work.answer_question",
            manifest.allowed_skills,
            self.binding.catalog_sha256,
        )
        if expected != self.binding:
            raise ValueError("SKILL_VERSION_CONFLICT")
        if not self.refs:
            return self
        blocks = load_verified(self.binding, self.refs, registry)
        return self.model_copy(update={"blocks": blocks})


@dataclass(frozen=True, slots=True)
class WorkSkillTrial:
    binding: SkillBinding
    forced: bool
    port: SkillDecisionPort

    async def select(self) -> WorkSkillContext:
        """P0 has no model selector. An auto pin stays empty until selection is enabled."""
        binding = self.binding
        claim = await self.port.claim(binding.operation, binding)
        if claim.status == "OWNED":
            decision = SkillDecision(
                operation=binding.operation,
                catalog_sha256=binding.catalog_sha256,
                revision=claim.revision,
                visible_refs=(),
                proposed_refs=(),
                accepted_refs=tuple(pin.ref for pin in binding.pins) if self.forced else (),
                reason="FORCED" if self.forced else "SELECTION_DISABLED",
            )
            await self.port.settle(claim, decision)
        elif claim.status == "SETTLED" and claim.decision is not None:
            decision = claim.decision
        elif claim.status == "FAILED":
            raise SpecialistLoopStop("SKILL_ATTEMPT_UNCERTAIN")
        else:
            raise ValueError("SKILL_DECISION_UNAVAILABLE")
        await self.port.require_current(decision.accepted_refs)
        return WorkSkillContext(binding=binding, refs=decision.accepted_refs)

    async def load(
        self, context: WorkSkillContext, manifest: GoalDirectedAgentManifest
    ) -> WorkSkillContext:
        if not context.refs:
            return context.load(manifest)
        # Work 1.4 has exactly one Universal resource. Re-read verified bytes on replay.
        (ref,) = context.refs
        receipt = await self.port.begin_load(ref, "SKILL.md")
        try:
            loaded = context.load(manifest)
        except ValueError:
            await self.port.finish_load(receipt, "REJECTED", None)
            raise SpecialistLoopStop("WORK_SKILL_UNAVAILABLE") from None
        except Exception:
            await self.port.finish_load(receipt, "FAILED", None)
            raise SpecialistLoopStop("WORK_SKILL_UNAVAILABLE") from None
        await self.port.finish_load(receipt, "SUCCEEDED", loaded.blocks[0].digest)
        return loaded


type WorkTrialFactory = Callable[[UUID], WorkSkillTrial]
