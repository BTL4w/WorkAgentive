"""Bind the model's evidence selection to authorized facts and render stored observations."""

from collections.abc import Mapping
from itertools import pairwise
from uuid import UUID

from work_management_ai.agents.risk.contracts import (
    ObservationExplanation,
    PermittedSource,
    RiskExplanation,
    RiskExplanationInput,
    RiskExplanationSelection,
    RiskUpstreamBlocker,
    RiskUpstreamFinding,
)


def ground_explanation(
    context: RiskExplanationInput, result: RiskExplanationSelection
) -> RiskExplanation:
    sources = {s.id: s.values for s in context.permitted_sources}
    observations = {o.id: o for o in context.observations}
    if len(observations) != len(context.observations):
        raise ValueError("DUPLICATE_OBSERVATIONS")
    if len(sources) != len(context.permitted_sources):
        raise ValueError("DUPLICATE_SOURCES")
    if context.observations and not result.observation_explanations:
        raise ValueError("EXPLANATION_REQUIRED")
    assessment_id = f"assessment:{context.risk_assessment_id}"
    assessment = {"score": context.score, "band": context.band, "state": context.state}
    explanations: list[ObservationExplanation] = []
    for explanation in result.observation_explanations:
        if not set(explanation.observation_ids).issubset(observations):
            raise ValueError("UNSUPPORTED_OBSERVATION")
        selected = [observations[ref] for ref in explanation.observation_ids]
        permitted = {source for observation in selected for source in observation.source_ids}
        if not set(explanation.source_ids).issubset(sources.keys() & permitted):
            raise ValueError("UNSUPPORTED_SOURCE")
        if not explanation.assertions:
            raise ValueError("FACT_ASSERTIONS_REQUIRED")
        for claim in explanation.assertions:
            if claim.source_id == assessment_id and context.risk_assessment_id is not None:
                facts = assessment
            elif claim.source_id in explanation.source_ids:
                facts = sources[claim.source_id]
            else:
                raise ValueError("UNSUPPORTED_ASSERTION_SOURCE")
            if (
                claim.field not in facts
                or type(facts[claim.field]) is not type(claim.value)
                or facts[claim.field] != claim.value
            ):
                raise ValueError("CONTRADICTORY_ASSERTION")
        explanations.append(
            ObservationExplanation(
                text="\n".join(observation.text for observation in selected),
                observation_ids=explanation.observation_ids,
                source_ids=explanation.source_ids,
                assertions=explanation.assertions,
            )
        )
    return RiskExplanation(
        observation_explanations=tuple(explanations),
        limitations=result.limitations,
        recommendations=result.recommendations,
        replan_requested=result.replan_requested,
    )


def stored_explanation(context: RiskExplanationInput) -> RiskExplanation:
    return RiskExplanation(
        observation_explanations=tuple(
            ObservationExplanation(
                text=observation.text,
                observation_ids=(observation.id,),
                source_ids=observation.source_ids,
                assertions=(),
            )
            for observation in context.observations[:10]
            if not observation.id.startswith("fact:")
        ),
        limitations=context.limitations[:10],
        recommendations=context.recommendations[:5],
        replan_requested=False,
    )


def predecessor_versions(context: RiskExplanationInput) -> dict[UUID, int]:
    versions: dict[UUID, int] = {}
    for source in context.permitted_sources:
        task = source.values.get("predecessor_task_id")
        version = source.values.get("version")
        if source.kind == "DEPENDENCY" and isinstance(task, str) and type(version) is int:
            versions[UUID(task)] = version
    return versions


def materialize_upstream_finding(
    contexts: Mapping[UUID, RiskExplanationInput], path: tuple[UUID, ...]
) -> RiskUpstreamFinding:
    if len(path) < 2 or len(path) != len(set(path)):
        raise ValueError("RISK_DEPENDENCY_PATH_INVALID")
    edges: list[PermittedSource] = []
    for downstream, upstream in pairwise(path):
        edge = next(
            (
                source
                for source in contexts[downstream].permitted_sources
                if source.kind == "DEPENDENCY"
                and source.values.get("predecessor_task_id") == str(upstream)
                and source.values.get("version") == contexts[upstream].task_version
            ),
            None,
        )
        if edge is None:
            raise ValueError("RISK_DEPENDENCY_PATH_INVALID")
        edges.append(edge)
    return RiskUpstreamFinding.model_validate(
        {
            "task_path": path,
            "dependency_source_ids": tuple(edge.id for edge in edges),
            "task_title": edges[-1].values["title"],
            "task_status": edges[-1].values["status"],
            "overdue": edges[-1].values["overdue"],
            "blockers": tuple(
                RiskUpstreamBlocker.model_validate(
                    {
                        "source_id": source.id,
                        "text": source.values["text"],
                        "severity": source.values["severity"],
                        "status": source.values["status"],
                    }
                )
                for source in contexts[path[-1]].permitted_sources
                if source.kind == "BLOCKER" and source.values.get("status") != "RESOLVED"
            )[:5],
        }
    )
