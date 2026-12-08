"""A scoped read capability for a Specialist's own public evidence needs."""

from typing import Annotated, Literal, Protocol, Self
from uuid import UUID

from pydantic import Field, StringConstraints, model_validator

from work_management_ai.agents.retrieve.contracts import (
    GroundedSummary,
    RetrievalContract,
    RetrieveInput,
    RetrieveLimits,
    RetrieveRequirement,
    WebEvidence,
)
from work_management_ai.runtime.contracts import AgentBudget, AgentHandoffV2, ContextReference

PLANNING_RESEARCH_VERSION = "2.3.0"
PLANNING_RESEARCH_MANIFEST = "agent.adaptive-skills.v3.yaml"
RETRIEVE_EVIDENCE_TOOL = "retrieve_evidence@1"


class RetrieveEvidenceRequest(RetrievalContract):
    public_topic: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)
    ]


class SpecialistEvidenceResult(RetrievalContract):
    status: Literal["READY", "NOT_FOUND", "SCOPE_REQUIRED", "UNAVAILABLE"]
    run_id: UUID | None = None
    evidence: tuple[ContextReference, ...] = Field(default=(), max_length=3)
    sources: tuple[WebEvidence, ...] = Field(default=(), max_length=3)
    limitations: tuple[str, ...] = Field(default=(), max_length=16)
    tool_calls_used: int = Field(default=0, ge=0, le=2, strict=True)

    @model_validator(mode="after")
    def validate_bindings(self) -> Self:
        if self.status == "READY":
            if (
                self.run_id is None
                or not self.sources
                or tuple((ref.resource_id, ref.fingerprint) for ref in self.evidence)
                != tuple((source.evidence_id, source.fingerprint) for source in self.sources)
                or any(
                    ref.resource_type != "WEB_SOURCE_SNAPSHOT" or ref.version != 1
                    for ref in self.evidence
                )
            ):
                raise ValueError("RETRIEVAL_SOURCE_BINDING_INVALID")
        elif self.evidence or self.sources:
            raise ValueError("RETRIEVAL_SOURCE_BINDING_INVALID")
        return self


class SpecialistEvidencePort(Protocol):
    async def available(self, handoff: AgentHandoffV2) -> bool: ...

    async def retrieve_evidence(
        self, handoff: AgentHandoffV2, request: RetrieveEvidenceRequest
    ) -> SpecialistEvidenceResult: ...

    async def publish(
        self,
        handoff: AgentHandoffV2,
        result: SpecialistEvidenceResult,
        summary: GroundedSummary | None,
    ) -> None: ...


def specialist_evidence_budget() -> AgentBudget:
    return AgentBudget(
        max_model_attempts=0,
        max_input_tokens=0,
        max_output_tokens=0,
        max_iterations=12,
        max_tool_calls=2,
        timeout_seconds=25,
    )


def specialist_evidence_input(public_topic: str, locale: Literal["vi", "en"]) -> RetrieveInput:
    topic = RetrieveEvidenceRequest(public_topic=public_topic).public_topic
    budget = specialist_evidence_budget()
    return RetrieveInput(
        query=topic,
        locale=locale,
        answer_mode="EVIDENCE_ONLY",
        search_queries=(topic,),
        requirements=(RetrieveRequirement(requirement_id="public_topic", description=topic),),
        limits=RetrieveLimits(
            max_queries=1,
            max_page_reads=0,
            results_per_query=3,
            max_provider_requests=1,
            max_sources=3,
            max_evidence_tokens=2400,
            max_model_attempts=0,
            max_input_tokens=0,
            max_output_tokens=0,
            max_output_tokens_per_attempt=0,
            max_tool_calls=budget.max_tool_calls,
            max_iterations=budget.max_iterations,
            timeout_seconds=budget.timeout_seconds,
        ),
    )


def validate_specialist_evidence_input(value: RetrieveInput, original: str) -> None:
    # Verify the supplied quote against the authorized turn before any egress.
    if value.query not in original or value != specialist_evidence_input(value.query, value.locale):
        raise ValueError("PUBLIC_QUERY_PROVENANCE_REQUIRED")
