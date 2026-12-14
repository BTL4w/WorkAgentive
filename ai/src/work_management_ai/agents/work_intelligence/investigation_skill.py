"""Run-local, read-only investigation guidance for the opt-in Work release."""

from functools import cache

from pydantic import BaseModel, ConfigDict, Field

from work_management_ai.runtime.manifests import GoalDirectedAgentManifest
from work_management_ai.runtime.skill_registry import SkillRegistry
from work_management_ai.runtime.specialist_skills import (
    SkillBinding,
    SkillBlock,
    bind_skills,
    load_verified,
)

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
        if self.blocks or manifest.agent.version != SKILL_WORK_VERSION:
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
