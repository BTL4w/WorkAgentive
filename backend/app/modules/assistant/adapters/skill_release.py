"""Approved, packaged Specialist releases shared by admission and recovery."""

import json
from hashlib import sha256
from typing import Literal

from yaml import YAMLError

from app.modules.assistant.application.driver_admission import SkillRelease
from app.modules.assistant.domain.session import SessionError
from work_management_ai.agents.work_intelligence.investigation_skill import (
    ADAPTIVE_WORK_MANIFEST,
    ADAPTIVE_WORK_VERSION,
    GOAL_WORK_MANIFEST,
    GOAL_WORK_VERSION,
    LIVE_WORK_MANIFEST,
    LIVE_WORK_VERSION,
    SKILL_WORK_MANIFEST,
    SKILL_WORK_VERSION,
    WORK_SKILL_RESOURCES,
)
from work_management_ai.runtime.contracts import AgentId
from work_management_ai.runtime.manifests import (
    GoalDirectedAgentManifest,
    canonical_manifest_fingerprint,
    load_yaml_resource,
)
from work_management_ai.runtime.skill_registry import SkillRegistry
from work_management_ai.runtime.specialist_skills import SkillBinding, SkillPin, bind_skills
from work_management_ai.runtime.tool_loop_contracts import VersionPin

WORK_GOAL_RELEASE = "work-investigation-v4"
WORK_GOAL_PIN = VersionPin(
    reference=AgentId.WORK_INTELLIGENCE.value,
    version=GOAL_WORK_VERSION,
    fingerprint="570b464e630797e88917473d21eb63b1891234bd07d75c4cf6021c25d6c3d3b5",
)
WORK_ADAPTIVE_RELEASE = "work-investigation-v3"
WORK_ADAPTIVE_PIN = VersionPin(
    reference=AgentId.WORK_INTELLIGENCE.value,
    version=ADAPTIVE_WORK_VERSION,
    fingerprint="8dd414a5d4ff5c0fce9c3ed310915f48c4e33f35debe96809e2925d7b9fd432b",
)
WORK_LIVE_RELEASE = "work-investigation-v2"
WORK_LIVE_PIN = VersionPin(
    reference=AgentId.WORK_INTELLIGENCE.value,
    version=LIVE_WORK_VERSION,
    fingerprint="45814ed522652014966aa4bcec3836972b42451742294d9352ddd40dc21e4786",
)
WORK_FORCED_RELEASE = "work-forced-v1"
WORK_AUTO_RELEASE = "work-auto-v1"
WORK_AGENT_RESOURCE = ("work_management_ai.agents.work_intelligence", SKILL_WORK_MANIFEST)
WORK_AGENT_PIN = VersionPin(
    reference=AgentId.WORK_INTELLIGENCE.value,
    version=SKILL_WORK_VERSION,
    fingerprint="2cda95799528fae5087ff4ab4ee992b9006433734cca015ed38d4d893b075bc2",
)
_WORK_OPERATION = "work.answer_question"
_WORK_SKILL = SkillPin(
    ref="investigate_project_risk@1",
    version="1.0.1",
    manifest_sha256="cfa57d10a44b197ebd206eb9eadeab9d8da258cb9cdfaef2cd710c562b745ec0",
    bundle_sha256="daf8218eaf93ae4fd97b259a3921e4a2d37f93cc667358dc21fd439020e0d2eb",
)


# Forced and auto differ in selection only. Their approved catalog is identical.
def release_pin(release_id: str) -> VersionPin:
    if release_id == WORK_GOAL_RELEASE:
        return WORK_GOAL_PIN
    if release_id == WORK_ADAPTIVE_RELEASE:
        return WORK_ADAPTIVE_PIN
    if release_id == WORK_LIVE_RELEASE:
        return WORK_LIVE_PIN
    if release_id in (WORK_AUTO_RELEASE, WORK_FORCED_RELEASE):
        return WORK_AGENT_PIN
    raise SessionError("DRIVER_PIN_MISMATCH")


def _catalog_digest(pin: VersionPin) -> str:
    return sha256(
        json.dumps(
            {
                "agent": pin.model_dump(mode="json"),
                "operation": _WORK_OPERATION,
                "pins": [_WORK_SKILL.model_dump(mode="json")],
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()


def approved_release(release_id: str) -> SkillRelease:
    """Return only trusted metadata so policy can be checked before reading package bytes."""
    mode: Literal["forced", "auto"]
    if release_id in (
        WORK_FORCED_RELEASE,
        WORK_LIVE_RELEASE,
        WORK_ADAPTIVE_RELEASE,
        WORK_GOAL_RELEASE,
    ):
        mode = "forced"
    elif release_id == WORK_AUTO_RELEASE:
        mode = "auto"
    else:
        raise SessionError("DRIVER_PIN_MISMATCH")
    binding = SkillBinding(
        agent_id=AgentId.WORK_INTELLIGENCE,
        agent_version=release_pin(release_id).version,
        operation=_WORK_OPERATION,
        catalog_sha256=_catalog_digest(release_pin(release_id)),
        pins=(_WORK_SKILL,),
    )
    return SkillRelease(release_id=release_id, mode=mode, bindings=(binding,))


def resolve_release(release_id: str) -> SkillRelease:
    """Verify installed bytes against the release, never paths or hashes from a job."""
    release = approved_release(release_id)
    try:
        resource = {
            WORK_ADAPTIVE_RELEASE: ADAPTIVE_WORK_MANIFEST,
            WORK_GOAL_RELEASE: GOAL_WORK_MANIFEST,
            WORK_LIVE_RELEASE: LIVE_WORK_MANIFEST,
        }.get(release_id, SKILL_WORK_MANIFEST)
        manifest = load_yaml_resource(WORK_AGENT_RESOURCE[0], resource, GoalDirectedAgentManifest)
        binding = bind_skills(
            manifest,
            SkillRegistry.from_resources(WORK_SKILL_RESOURCES),
            _WORK_OPERATION,
            (_WORK_SKILL.ref,),
            _catalog_digest(release_pin(release_id)),
        )
    except (ImportError, OSError, ValueError, YAMLError):
        raise SessionError("DRIVER_PIN_MISMATCH") from None
    if (
        canonical_manifest_fingerprint(manifest) != release_pin(release_id).fingerprint
        or (binding,) != release.bindings
    ):
        raise SessionError("DRIVER_PIN_MISMATCH")
    return release
