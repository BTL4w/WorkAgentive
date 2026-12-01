"""Shared corpus and isolated A/B composition for scripted skill evaluations."""

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Literal, NamedTuple

from pydantic import BaseModel, ConfigDict, Field

from work_management_ai.agents.orchestrator.contracts import OrchestratorInput
from work_management_ai.agents.orchestrator.runner import OrchestratorRunner
from work_management_ai.evaluation.tool_loop_harness import (
    CountingApprovedResources,
    InMemorySessionLog,
    make_harness,
)
from work_management_ai.model_gateway.mock import MockModelGateway
from work_management_ai.runtime.context_exploration import ExplorationProjector
from work_management_ai.runtime.tool_loop_contracts import RunLease, RunScope

CORPUS = Path(__file__).resolve().parents[1] / "evaluations" / "orchestrator_skills.jsonl"


class SkillCase(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    case_id: str = Field(min_length=1)
    locale: Literal["vi", "en"]
    skill_ref: str = Field(pattern=r"^[a-z][a-z0-9_]*@[1-9][0-9]*$")
    prompt: str = Field(min_length=1)
    fixture_id: str = Field(min_length=1)
    should_load: bool
    assertion_ids: tuple[str, ...] = Field(min_length=1)
    split: Literal["development", "holdout"]


def load_skill_cases(skill_ref: str, path: Path = CORPUS) -> tuple[SkillCase, ...]:
    cases = tuple(SkillCase.model_validate_json(line) for line in path.read_text().splitlines())
    if len({case.case_id for case in cases}) != len(cases):
        raise ValueError("duplicate orchestrator skill case ID")
    selected = tuple(case for case in cases if case.skill_ref == skill_ref)
    if not selected:
        raise ValueError(f"no orchestrator skill cases for {skill_ref}")
    return selected


class SkillArm(NamedTuple):
    runner: OrchestratorRunner
    value: OrchestratorInput
    scope: RunScope
    lease: RunLease
    gateway: MockModelGateway
    store: InMemorySessionLog
    resources: CountingApprovedResources
    projector: ExplorationProjector


def make_skill_pair(
    case: SkillCase,
    *,
    skill_package: str,
    baseline_skill_packages: Mapping[str, str] | None = None,
    baseline_responses: tuple[object, ...] = (),
    candidate_responses: tuple[object, ...] = (),
    backends_factory: Callable[[], dict[str, Any]] | None = None,
    **harness_options: Any,
) -> tuple[SkillArm, SkillArm]:
    """Keep the scope and configuration fixed with separate state and one extra skill."""
    packages = dict(baseline_skill_packages or {})
    if case.skill_ref in packages:
        raise ValueError(f"comparison skill {case.skill_ref} is already in the baseline")
    baseline = SkillArm(
        *make_harness(
            responses=baseline_responses,
            candidate_skill_packages=packages,
            backends=backends_factory() if backends_factory is not None else None,
            message=case.prompt,
            locale=case.locale,
            **harness_options,
        )
    )
    candidate = SkillArm(
        *make_harness(
            responses=candidate_responses,
            candidate_skill_packages={**packages, case.skill_ref: skill_package},
            backends=backends_factory() if backends_factory is not None else None,
            message=case.prompt,
            locale=case.locale,
            scope=baseline.scope,
            **harness_options,
        )
    )
    return baseline, candidate
