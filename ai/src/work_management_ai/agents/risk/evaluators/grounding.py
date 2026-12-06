"""Bind the model's evidence selection to authorized facts and render stored observations."""

from work_management_ai.agents.risk.contracts import (
    ObservationExplanation,
    RiskExplanation,
    RiskExplanationInput,
    RiskExplanationSelection,
)


def ground_explanation(
    context: RiskExplanationInput, result: RiskExplanationSelection
) -> RiskExplanation:
    sources = {s.id: s.values for s in context.permitted_sources}
    observations = {o.id: o for o in context.observations}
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
