"""Offline registration checks for Work's optional investigation guidance."""

from pathlib import Path

import pytest
from orchestrator_skill_fixtures import load_skill_cases

from work_management_ai.agents.work_intelligence.contracts import WorkIntelligenceOutput
from work_management_ai.runtime.contracts import AgentHandoffV2, AgentId
from work_management_ai.runtime.manifests import (
    GoalDirectedAgentManifest,
    SkillManifestV2,
    load_yaml_resource,
    resolve_contract,
)
from work_management_ai.runtime.skill_bundle import (
    SkillBundleError,
    read_skill_bundle,
    read_skill_instructions,
)
from work_management_ai.runtime.skill_registry import RegisteredSkill, SkillRegistry
from work_management_ai.runtime.specialist_skills import skill_units

PACKAGE = "work_management_ai.skills.investigate_project_risk"
REF = "investigate_project_risk@1"


@pytest.fixture
def work_13() -> GoalDirectedAgentManifest:
    return load_yaml_resource(
        "work_management_ai.agents.work_intelligence",
        "agent.v1_3.yaml",
        GoalDirectedAgentManifest,
    )


@pytest.fixture
def registered_work_skill() -> RegisteredSkill:
    return SkillRegistry.from_resources(((PACKAGE, "skill.yaml"),)).resolve(REF)


def test_work_bundle(
    registered_work_skill: RegisteredSkill, work_13: GoalDirectedAgentManifest
) -> None:
    m = registered_work_skill.manifest
    assert isinstance(m, SkillManifestV2)
    assert registered_work_skill.bundle is not None
    assert m.version == "1.0.1"
    assert m.runnable_by_agents == (AgentId.WORK_INTELLIGENCE,)
    assert (m.risk_level.value, m.approval) == ("READ_ONLY", "NONE")
    assert set(m.allowed_tools) == set(work_13.allowed_tools) - {"work.read_my_tasks@1"}
    assert REF not in work_13.allowed_skills
    assert resolve_contract(m.input_contract) is AgentHandoffV2
    assert resolve_contract(m.output_contract) is WorkIntelligenceOutput
    assert m.evaluators == ("work_grounding@1",)
    assert skill_units(read_skill_instructions(PACKAGE, m)) <= 2000


def test_investigation_review_cases(registered_work_skill: RegisteredSkill) -> None:
    corpus = Path(__file__).resolve().parents[1] / "evaluations/skills/investigation.jsonl"
    cases = load_skill_cases(REF, corpus)
    assert set(registered_work_skill.manifest.evaluation_cases) == {c.case_id for c in cases}
    expected = {
        "blocker": True,
        "impact": True,
        "reopened": True,
        "missing_history": True,
        "incomplete_path": True,
        "listing": False,
        "recorded_score": False,
        "reschedule": False,
        "blocker_list": False,
    }
    assert len(cases) == 2 * len(expected)
    for fixture, should_load in expected.items():
        pair = [case for case in cases if case.fixture_id == fixture]
        assert {case.locale for case in pair} == {"vi", "en"}
        assert all(case.should_load == should_load for case in pair)
        assert pair[0].assertion_ids == pair[1].assertion_ids


def test_reader_rejects_seventeenth_companion(registered_work_skill: RegisteredSkill) -> None:
    m = registered_work_skill.manifest
    assert isinstance(m, SkillManifestV2)
    resources = tuple(
        m.instructions.model_copy(
            update={"id": f"note{i}", "path": f"investigate-project-risk/references/{i}.md"}
        )
        for i in range(17)
    )
    with pytest.raises(SkillBundleError, match="SKILL_BUNDLE_LAYOUT_INVALID"):
        read_skill_bundle(package=PACKAGE, instructions=m.instructions, resources=resources)
