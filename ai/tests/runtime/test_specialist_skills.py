"""Offline authorization, pinning and prompt accounting for specialist skills."""

import sys
from hashlib import sha256
from importlib.resources import files
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from work_management_ai.runtime.contracts import AgentId, RiskLevel
from work_management_ai.runtime.manifests import (
    GoalDirectedAgentManifest,
    SkillManifestV2,
    SkillResourceManifest,
    canonical_manifest_fingerprint,
    load_yaml_resource,
)
from work_management_ai.runtime.skill_bundle import read_skill_bundle, read_skill_instructions
from work_management_ai.runtime.skill_registry import SkillRegistry
from work_management_ai.runtime.specialist_skills import (
    SkillBinding,
    SkillBlock,
    SkillPin,
    bind_skills,
    load_reference,
    load_verified,
    render_skill_blocks,
    skill_units,
)

PACKAGE = "work_management_ai.skills.investigate_project_risk"
REF = "investigate_project_risk@1"
OTHER = "answer_work_question@1"
OP = "work.answer_question"
CATALOG = "a" * 64


@pytest.fixture
def work() -> GoalDirectedAgentManifest:
    manifest = load_yaml_resource(
        "work_management_ai.agents.work_intelligence", "agent.v1_3.yaml", GoalDirectedAgentManifest
    )
    return manifest.model_copy(update={"allowed_skills": (REF, OTHER)})


@pytest.fixture
def registry() -> SkillRegistry:
    return SkillRegistry.from_resources(
        ((PACKAGE, "skill.yaml"), ("work_management_ai.skills.answer_work_question", "skill.yaml"))
    )


@pytest.fixture
def binding(work: GoalDirectedAgentManifest, registry: SkillRegistry) -> SkillBinding:
    return bind_skills(work, registry, OP, (REF,), CATALOG)


def _block(ref: str, text: str) -> SkillBlock:
    return SkillBlock(ref=ref, text=text, digest=sha256(text.encode()).hexdigest())


def test_exact_bundle_and_rendered_body(binding: SkillBinding, registry: SkillRegistry) -> None:
    entry = registry.resolve(REF)
    assert entry.bundle is not None
    pin = SkillPin(
        ref=REF,
        version=entry.manifest.version,
        manifest_sha256=entry.fingerprint,
        bundle_sha256=canonical_manifest_fingerprint(entry.bundle),
    )
    assert binding == SkillBinding(
        agent_id=AgentId.WORK_INTELLIGENCE,
        agent_version="1.3.0",
        operation=OP,
        catalog_sha256=CATALOG,
        pins=(pin,),
    )
    assert isinstance(entry.manifest, SkillManifestV2)
    body = read_skill_instructions(PACKAGE, entry.manifest)
    assert load_verified(binding, (REF,), registry) == (_block(REF, body),)
    assert body not in binding.model_dump_json()


@pytest.mark.parametrize(
    "change",
    [
        {"runnable_by_agents": (AgentId.ORCHESTRATOR,)},
        {"allowed_tools": ("read_actor_context@1",)},
        {"evaluators": ("other@1",)},
        {"risk_level": RiskLevel.PROPOSAL_ONLY, "approval": "ALWAYS"},
    ],
)
def test_skill_must_fit_work(
    work: GoalDirectedAgentManifest, registry: SkillRegistry, change: dict[str, object]
) -> None:
    entry = registry.resolve(REF)
    assert entry.bundle is not None
    altered = SkillRegistry([entry.manifest.model_copy(update=change)], bundles={REF: entry.bundle})
    with pytest.raises(ValueError):
        bind_skills(work, altered, OP, (REF,), CATALOG)


def test_work_must_admit_operation_and_skill(
    work: GoalDirectedAgentManifest, registry: SkillRegistry
) -> None:
    with pytest.raises(ValueError):
        bind_skills(work, registry, "planning.create_project_plan", (REF,), CATALOG)
    with pytest.raises(ValueError):
        bind_skills(work.model_copy(update={"allowed_skills": ()}), registry, OP, (REF,), CATALOG)


def test_work_cannot_admit_planning(binding: SkillBinding, registry: SkillRegistry) -> None:
    with patch("work_management_ai.runtime.specialist_skills.read_skill_instructions") as read:
        with pytest.raises(ValueError, match="SKILL_NOT_AVAILABLE"):
            load_verified(binding, (REF, "construct_project_plan@2"), registry)
        read.assert_not_called()


@pytest.mark.parametrize(
    "change", [{"version": "1.0.9"}, {"manifest_sha256": "b" * 64}, {"bundle_sha256": "b" * 64}]
)
def test_all_pins_checked_before_any_read(
    work: GoalDirectedAgentManifest, registry: SkillRegistry, change: dict[str, str]
) -> None:
    binding = bind_skills(work, registry, OP, (OTHER, REF), CATALOG)
    pins = tuple(p.model_copy(update=change) if p.ref == REF else p for p in binding.pins)
    with patch("work_management_ai.runtime.specialist_skills.read_skill_instructions") as read:
        with pytest.raises(ValueError, match="SKILL_VERSION_CONFLICT"):
            load_verified(binding.model_copy(update={"pins": pins}), (OTHER, REF), registry)
        read.assert_not_called()


def test_render_counts_unicode_and_separator() -> None:
    first = _block(REF, "ế" * 666)
    assert skill_units(first.text) == 1998
    assert render_skill_blocks((_block(REF, first.text + "ab"),)) == first.text + "ab"
    with pytest.raises(ValueError, match="SKILL_BUDGET_EXCEEDED"):
        render_skill_blocks((first, _block(OTHER, "x")))
    assert render_skill_blocks((_block(REF, "a"), _block(OTHER, "b"))) == "a\n\nb"


def test_contracts_are_strict_frozen_and_closed(binding: SkillBinding) -> None:
    for model in (binding, binding.pins[0], _block(REF, "body")):
        assert model.model_config.get("strict")
        assert model.model_config.get("frozen")
        with pytest.raises(ValidationError, match="extra_forbidden"):
            model.model_validate({**model.model_dump(), "unexpected": True})


def test_reference_uses_pinned_id_and_rechecks_bytes(
    work: GoalDirectedAgentManifest,
    registry: SkillRegistry,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manifest = registry.resolve(REF).manifest
    assert isinstance(manifest, SkillManifestV2)
    package = "specialist_resource_fixture"
    root = tmp_path / package
    instructions = root / manifest.instructions.path
    instructions.parent.mkdir(parents=True)
    init = root / "__init__.py"
    init.touch()
    spec = spec_from_file_location(package, init)
    assert spec is not None
    monkeypatch.setitem(sys.modules, package, module_from_spec(spec))
    instructions.write_bytes(files(PACKAGE).joinpath(manifest.instructions.path).read_bytes())
    notes = instructions.with_name("notes.txt")
    notes.write_bytes(b"approved")
    resource = SkillResourceManifest(
        id="notes",
        path=notes.relative_to(root).as_posix(),
        sha256=sha256(notes.read_bytes()).hexdigest(),
        size_bytes=notes.stat().st_size,
        media_type="text/plain",
    )
    manifest = manifest.model_copy(update={"resources": (resource,)})
    descriptor = read_skill_bundle(
        package=package, instructions=manifest.instructions, resources=manifest.resources
    )
    local = SkillRegistry([manifest], bundles={REF: descriptor})
    pin = bind_skills(work, local, OP, (REF,), CATALOG).pins[0]
    block = load_reference(pin, "notes", local)
    assert block.text == "approved"
    assert block.digest == resource.sha256
    for invalid in (resource.path, "../notes.txt", "instructions"):
        with pytest.raises(ValueError):
            load_reference(pin, invalid, local)
    with pytest.raises(ValueError, match="SKILL_VERSION_CONFLICT"):
        load_reference(pin, "notes", registry)
    notes.write_bytes(b"tampered")
    with pytest.raises(ValueError):
        load_reference(pin, "notes", local)


def test_shared_unknown_evaluator_is_not_registration(
    work: GoalDirectedAgentManifest, registry: SkillRegistry
) -> None:
    entry = registry.resolve(REF)
    assert entry.bundle is not None
    change = {"evaluators": ("unregistered@1",)}
    altered = SkillRegistry([entry.manifest.model_copy(update=change)], bundles={REF: entry.bundle})
    with pytest.raises(ValueError, match="SKILL_NOT_AVAILABLE"):
        bind_skills(work.model_copy(update=change), altered, OP, (REF,), CATALOG)


def test_pin_round_trip_and_invalid_selection(
    binding: SkillBinding, registry: SkillRegistry
) -> None:
    assert SkillBinding.model_validate_json(binding.model_dump_json()) == binding
    with pytest.raises(ValueError, match="SKILL_NOT_AVAILABLE"):
        load_verified(binding, (REF, REF), registry)
    for change in ({"ref": "example@2"}, {"version": "1.x"}, {"manifest_sha256": "bad"}):
        with pytest.raises(ValidationError):
            SkillPin.model_validate(binding.pins[0].model_dump() | change)
