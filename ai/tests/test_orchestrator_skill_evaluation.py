"""Exercise P0 skill admission through the packaged v2 tool loop with a scripted gateway."""

import sys
from dataclasses import replace
from hashlib import sha256
from importlib.resources import files
from pathlib import Path
from shutil import copytree, ignore_patterns
from uuid import uuid4

import pytest
import yaml
from orchestrator_skill_fixtures import SkillCase, make_skill_pair
from pydantic import BaseModel

from work_management_ai.agents.orchestrator.prompts.conversation_v1 import PROMPT_VERSION
from work_management_ai.agents.orchestrator.runner import PublishedResponse
from work_management_ai.evaluation import tool_loop_harness
from work_management_ai.evaluation.orchestrator_tool_loop import FixtureGateway
from work_management_ai.evaluation.tool_loop_harness import make_harness
from work_management_ai.model_gateway.tool_contracts import ToolModelRequest
from work_management_ai.runtime.manifests import ToolLoopAgentManifest
from work_management_ai.runtime.skill_registry import SkillRegistryError
from work_management_ai.runtime.tool_catalog import CatalogAccess
from work_management_ai.runtime.tool_loop_contracts import RunScope, ToolLoopLimits

EXPLORE_REF = "explore_work_context@1"
EXPLORE_PACKAGE = "work_management_ai.skills.explore_work_context"
EXPLORE_DESCRIPTION = (
    "Use when a request needs a project identified or requires missing information "
    "about a project or the current user."
)
EXPLORE_BODY = "Distinguish search matches from a verified selection."
BUSINESS_TOOLS = {
    "get_agent_capabilities@1",
    "delegate_agent@2",
    "explore_projects@1",
    "read_project_context@1",
    "read_actor_context@1",
}
LOAD_EXPLORE: dict[str, object] = {
    "tool_call": {
        "call_id": "load-explore",
        "name": "load_skill",
        "arguments": {"skill_ref": "explore_work_context"},
    }
}


def copy_explore_bundle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[str, Path]:
    package = f"fixture_explore_{uuid4().hex}"
    root = tmp_path / package
    copytree(str(files(EXPLORE_PACKAGE)), root, ignore=ignore_patterns("__pycache__"))
    monkeypatch.setattr(sys, "path", [str(tmp_path), *sys.path])
    return package, root / "explore-work-context" / "SKILL.md"


@pytest.mark.asyncio
async def test_paired_arm_adds_only_target_to_existing_skills(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    package, body = copy_explore_bundle(tmp_path, monkeypatch)
    copied = body.read_text().replace("explore-work-context", "fixture-guidance")
    rewritten = body.parent.with_name("fixture-guidance")
    body.parent.rename(rewritten)
    (rewritten / "SKILL.md").write_text(copied)
    manifest_path = rewritten.parent / "skill.yaml"
    manifest = yaml.safe_load(manifest_path.read_text())
    manifest["name"] = "fixture_guidance"
    manifest["instructions"].update(
        path="fixture-guidance/SKILL.md",
        sha256=sha256(copied.encode()).hexdigest(),
        size_bytes=len(copied.encode()),
    )
    manifest_path.write_text(yaml.safe_dump(manifest))

    case = SkillCase(
        case_id="fixture-guide-en",
        locale="en",
        skill_ref="fixture_guidance@1",
        prompt="Hello!",
        fixture_id="greeting",
        should_load=False,
        assertion_ids=("metadata_only",),
        split="holdout",
    )
    baseline, candidate = make_skill_pair(
        case,
        skill_package=package,
        baseline_skill_packages={EXPLORE_REF: EXPLORE_PACKAGE},
        baseline_responses=({"final": "Hi!"},),
        candidate_responses=({"final": "Hi!"},),
    )
    assert baseline.scope == candidate.scope
    assert baseline.store is not candidate.store
    for arm, expected in (
        (baseline, {EXPLORE_REF}),
        (candidate, {EXPLORE_REF, "fixture_guidance@1"}),
    ):
        assert arm.runner.skill_loader is not None
        assert {entry.reference for entry in arm.runner.skill_loader.catalog(arm.scope)} == expected
        await arm.runner.run_segment(arm.value, scope=arm.scope, checkpoint=None, lease=arm.lease)
        assert arm.resources.bodies_read == 0

    with pytest.raises(SkillRegistryError, match="SKILL_PACKAGE_REF_MISMATCH"):
        make_harness(
            responses=(),
            candidate_skill_packages={EXPLORE_REF: package, case.skill_ref: EXPLORE_PACKAGE},
        )

    with pytest.raises(ValueError, match="already in the baseline"):
        make_skill_pair(
            case,
            skill_package=package,
            baseline_skill_packages={case.skill_ref: package},
        )


@pytest.mark.asyncio
async def test_baseline_and_skill_arm_share_business_tools() -> None:
    limits = ToolLoopLimits(root_model_requests=4, total_tool_calls=3)
    baseline = make_harness(
        responses=({"final": "Hello!"},),
        candidate_skill_packages={},
        limits=limits,
    )
    candidate = make_harness(
        responses=({"final": "Hello!"},),
        candidate_skill_packages={EXPLORE_REF: EXPLORE_PACKAGE},
        scope=baseline[2],
        limits=limits,
    )
    requests: list[ToolModelRequest[BaseModel]] = []
    for runner, value, scope, lease, gateway, store, _, _ in (baseline, candidate):
        assert isinstance(
            await runner.run_segment(value, scope=scope, checkpoint=None, lease=lease),
            PublishedResponse,
        )
        checkpoint = await store.load_checkpoint(scope)
        assert checkpoint is not None and checkpoint.prompt_version == PROMPT_VERSION
        assert runner.limits == limits
        assert scope == baseline[2]
        (request,) = gateway.step_requests
        requests.append(request)
    baseline_schemas = {tool.reference: tool for tool in requests[0].tools}
    candidate_schemas = {tool.reference: tool for tool in requests[1].tools}
    assert baseline[0].skill_loader is None
    assert baseline_schemas.keys() == BUSINESS_TOOLS
    loader = candidate_schemas.pop("load_skill@1")
    assert loader.wire_name == "load_skill"
    assert loader.parameters["required"] == ["skill_ref"]
    assert {ref: tool.model_dump() for ref, tool in candidate_schemas.items()} == {
        ref: tool.model_dump() for ref, tool in baseline_schemas.items()
    }
    assert "Available skills" not in str(requests[0].items)
    assert EXPLORE_DESCRIPTION in str(requests[1].items)


@pytest.mark.asyncio
async def test_explicit_empty_arm_excludes_skills_even_if_packaged_manifest_enables_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    packaged = tool_loop_harness.load_yaml_resource(
        "work_management_ai.agents.orchestrator", "agent.v2.yaml", ToolLoopAgentManifest
    )
    enabled = packaged.model_copy(
        update={
            "allowed_skills": (EXPLORE_REF,),
            "allowed_tools": (*packaged.allowed_tools, "load_skill@1"),
        }
    )

    def pilot_manifest(
        _package: str, _resource: str, _schema: type[ToolLoopAgentManifest]
    ) -> ToolLoopAgentManifest:
        return enabled

    monkeypatch.setattr(tool_loop_harness, "load_yaml_resource", pilot_manifest)
    runner, value, scope, lease, gateway, _, resources, _ = make_harness(
        responses=({"final": "Hi!"},), candidate_skill_packages={}
    )
    await runner.run_segment(value, scope=scope, checkpoint=None, lease=lease)
    (request,) = gateway.step_requests
    assert {tool.reference for tool in request.tools} == BUSINESS_TOOLS
    assert "Available skills" not in str(request.items)
    assert resources.bodies_read == 0


@pytest.mark.asyncio
async def test_only_candidate_exposes_selected_skill_metadata() -> None:
    runner, value, scope, lease, gateway, store, resources, _ = make_harness(
        responses=(LOAD_EXPLORE, {"final": "I checked the available context."}),
        candidate_skill_packages={EXPLORE_REF: EXPLORE_PACKAGE},
    )
    assert resources.bodies_read == 0
    assert runner.skill_loader is not None
    (metadata,) = runner.skill_loader.catalog(scope)
    assert (metadata.reference, metadata.name, metadata.description) == (
        EXPLORE_REF,
        "explore-work-context",
        EXPLORE_DESCRIPTION,
    )
    assert resources.bodies_read == 0

    await runner.run_segment(value, scope=scope, checkpoint=None, lease=lease)
    before, after = gateway.step_requests
    assert EXPLORE_DESCRIPTION in str(before.items[0].content)
    assert EXPLORE_BODY not in str(before.items)
    (loaded,) = tuple(item for item in after.items if item.kind == "tool_result")
    assert loaded.call_id == "load-explore"
    assert isinstance(loaded.content, dict) and EXPLORE_BODY in str(loaded.content["content"])
    assert {tool.reference for tool in after.tools} == BUSINESS_TOOLS | {"load_skill@1"}
    assert resources.bodies_read >= 1
    budget = await runner.budget.remaining(scope)
    assert budget.usage.total_tool_calls == 1
    assert budget.usage.root_model_requests == 2
    checkpoint = await store.load_checkpoint(scope)
    assert checkpoint is not None
    assert [(pin.reference, pin.version) for pin in checkpoint.skill_versions] == [
        (EXPLORE_REF, "1.0.4"),
    ]


@pytest.mark.asyncio
async def test_simple_request_does_not_load_skill_body() -> None:
    runner, value, scope, lease, gateway, _, resources, _ = make_harness(
        responses=({"final": "The text means the project started."},),
        candidate_skill_packages={EXPLORE_REF: EXPLORE_PACKAGE},
        message="What does 'the project kicked off' mean in this sentence?",
        locale="en",
    )
    # Registration verified the bundle before the turn's read counter began.
    assert resources.bodies_read == 0
    await runner.run_segment(value, scope=scope, checkpoint=None, lease=lease)
    (request,) = gateway.step_requests
    assert EXPLORE_DESCRIPTION in str(request.items[0].content)
    assert resources.bodies_read == 0
    assert (await runner.budget.remaining(scope)).usage.total_tool_calls == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["revoked", "digest"])
async def test_stale_skill_metadata_never_delivers_body(
    fault: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    package, artifact = copy_explore_bundle(tmp_path, monkeypatch)
    untampered = artifact.read_bytes()
    runner, value, scope, lease, _, store, resources, _ = make_harness(
        responses=(),
        candidate_skill_packages={EXPLORE_REF: package},
    )
    facts = runner.catalog.context(scope)
    calls = 0

    def after_catalog(request: ToolModelRequest[BaseModel]) -> dict[str, object]:
        nonlocal calls
        calls += 1
        assert EXPLORE_BODY not in str(request.items)
        if calls != 1:
            return {"final": "The guidance was unavailable."}
        assert EXPLORE_DESCRIPTION in str(request.items[0].content)
        if fault == "revoked":

            def revoked(_scope: RunScope) -> CatalogAccess:
                return replace(facts, allowed_skills=frozenset(), permission_revision="perm-2")

            monkeypatch.setattr(runner.catalog.access, "current", revoked)
        else:
            changed = untampered.replace(b"Distinguish", b"Exfiltrated", 1)
            assert len(changed) == len(untampered) and changed != untampered
            artifact.write_bytes(changed)
        return LOAD_EXPLORE

    runner.gateway = FixtureGateway(after_catalog)
    await runner.run_segment(value, scope=scope, checkpoint=None, lease=lease)
    assert calls >= 1
    assert resources.bodies_read == (0 if fault == "revoked" else 1)
    checkpoint = await store.load_checkpoint(scope)
    assert checkpoint is not None and checkpoint.skill_versions == ()
    assert all(record.kind != "tool.completed" for record in store.records)
    assert EXPLORE_BODY not in str(store.payloads)
    assert "Exfiltrated" not in str(store.payloads)
