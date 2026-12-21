"""Permission-scoped read snapshot independent of the Agent runtime."""

import hashlib
import json
from typing import Literal
from uuid import UUID

from pydantic import Field

from app.modules.risk.domain.assessments import Contract, RiskAssessment, RiskFact


class ReadObservation(Contract):
    id: str
    text: str
    source_ids: tuple[str, ...]


class RiskReadContext(Contract):
    task_id: UUID
    task_version: int
    risk_assessment_id: UUID | None
    version: int = 1
    fingerprint: str
    state: Literal["READY", "PENDING", "STALE", "UNAVAILABLE"]
    score: str | None
    band: Literal["LOW", "MEDIUM", "HIGH"] | None
    scope: Literal["MANAGER", "OWN_WORK"]
    permitted_sources: tuple[RiskFact, ...] = Field(max_length=100)
    observations: tuple[ReadObservation, ...]
    rationale: str
    limitations: tuple[str, ...]
    recommendations: tuple[str, ...]
    affected_week_ids: tuple[UUID, ...]


def build_read_context(
    *,
    task_id: UUID,
    task_version: int,
    week_id: UUID | None,
    manager: bool,
    facts: tuple[RiskFact, ...],
    result: RiskAssessment | None,
) -> RiskReadContext:
    """Project authorized facts only, then bind the fingerprint to the whole visible view."""
    if not manager:
        result = None
    if result is not None and result.task_id != task_id:
        raise ValueError("RISK_CONTEXT_MISMATCH")
    judgment = result.judgment if result and result.state == "READY" else None
    sources = {f.id for f in facts}
    observations = (
        tuple(
            ReadObservation(id=f"observation:{i}", text=o.text, source_ids=o.source_ids)
            for i, o in enumerate(judgment.observations)
            if set(o.source_ids).issubset(sources)
        )
        if judgment
        else ()
    )
    if not observations:
        observations = tuple(
            ReadObservation(
                id=f"fact:{fact.id}",
                text=json.dumps(fact.values, ensure_ascii=False, sort_keys=True),
                source_ids=(fact.id,),
            )
            for fact in facts[:10]
        )
    state = result.state if result else "UNAVAILABLE"
    value = RiskReadContext(
        task_id=task_id,
        task_version=task_version,
        risk_assessment_id=result.id if result else None,
        fingerprint="",
        state=state,
        score=str(judgment.score) if judgment and judgment.score is not None else None,
        band=result.band if judgment and result else None,
        scope="MANAGER" if manager else "OWN_WORK",
        permitted_sources=facts,
        observations=observations,
        rationale=judgment.rationale if judgment else "",
        limitations=judgment.limitations
        if judgment
        else (
            (result.limitation or "RISK_UNAVAILABLE",)
            if result
            else ("RISK_UNAVAILABLE" if manager else "MANAGER_ASSESSMENT_RESTRICTED",)
        ),
        recommendations=judgment.recommendations if judgment else (),
        affected_week_ids=(week_id,) if week_id else (),
    )
    fingerprint = hashlib.sha256(
        json.dumps(value.model_dump(mode="json"), sort_keys=True).encode()
    ).hexdigest()
    return value.model_copy(update={"fingerprint": fingerprint})
