"""Progressive Planning Skill loader."""

from functools import cached_property

from work_management_ai.runtime.manifests import SkillManifestV2
from work_management_ai.runtime.skill_bundle import read_skill_instructions
from work_management_ai.runtime.skill_registry import SkillRegistry

_PACKAGES = {
    "create_project_plan@1": "work_management_ai.skills.create_project_plan",
    "revise_project_plan@1": "work_management_ai.skills.revise_project_plan",
}


LEGACY_CONSTRUCT_PLAN = "construct_project_plan@1"
CONSTRUCT_PLAN = "construct_project_plan@2"
MAINTAIN_PLAN = "maintain_project_plan@1"
EVALUATE_PLAN = "evaluate_plan@1"
_ADAPTIVE_PACKAGES = {
    LEGACY_CONSTRUCT_PLAN: "work_management_ai.skills.construct_project_plan",
    CONSTRUCT_PLAN: "work_management_ai.skills.construct_project_plan.v2",
    MAINTAIN_PLAN: "work_management_ai.skills.maintain_project_plan",
    EVALUATE_PLAN: "work_management_ai.skills.evaluate_plan",
}
ADAPTIVE_SKILL_RESOURCES = tuple((package, "skill.yaml") for package in _ADAPTIVE_PACKAGES.values())


def load_adaptive_skill(reference: str, admitted: tuple[str, ...]) -> str | None:
    if reference not in admitted:
        return None
    package = _ADAPTIVE_PACKAGES.get(reference)
    if package is None:
        raise ValueError("PLANNING_SKILL_NOT_ALLOWED")
    _, instructions = PlanningSkillLoader({reference: package}).load(reference)
    return instructions


class PlanningSkillLoader:
    def __init__(self, packages: dict[str, str] | None = None) -> None:
        self._packages = _PACKAGES if packages is None else packages

    @cached_property
    def _skills(self) -> SkillRegistry:
        return SkillRegistry.from_resources(
            (package, "skill.yaml") for package in self._packages.values()
        )

    def catalog(self) -> tuple[tuple[str, str], ...]:
        catalog: list[tuple[str, str]] = []
        for reference in self._packages:
            entry = self._skills.resolve(reference)
            if entry.bundle is None:
                raise ValueError("SKILL_MANIFEST_INCOMPATIBLE")
            catalog.append((reference, entry.bundle.description))
        return tuple(catalog)

    def load(self, reference: str) -> tuple[SkillManifestV2, str]:
        package = self._packages.get(reference)
        if package is None:
            raise ValueError("PLANNING_SKILL_NOT_ALLOWED")
        manifest = self._skills.resolve(reference).manifest
        if not isinstance(manifest, SkillManifestV2):
            raise ValueError("SKILL_MANIFEST_INCOMPATIBLE")
        return manifest, read_skill_instructions(package, manifest)


__all__ = ["PlanningSkillLoader"]
