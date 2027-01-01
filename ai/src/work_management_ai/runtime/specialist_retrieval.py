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
    SourceBinding,
    WebEvidence,
)
from work_management_ai.agents.retrieve.versions import (
    RETRIEVE_LIVE_TIMEOUT_SECONDS,
    RETRIEVE_LIVE_VERSION,
    RETRIEVE_TOOL_LOOP_MANIFESTS,
)
from work_management_ai.runtime.contracts import AgentBudget, AgentHandoffV2, ContextReference

PLANNING_RESEARCH_VERSION = "2.3.0"
PLANNING_RESEARCH_MANIFEST = "agent.adaptive-skills.v3.yaml"
PLANNING_GROUNDED_VERSION = "2.4.0"
PLANNING_GROUNDED_MANIFEST = "agent.adaptive-skills.v4.yaml"
PLANNING_V5_VERSION = "2.5.0"
PLANNING_V6_VERSION = "2.6.0"
PLANNING_V7_VERSION = "2.7.0"
PLANNING_LIVE_VERSION = "2.8.0"
PLANNING_RESEARCH_MANIFESTS = {
    PLANNING_RESEARCH_VERSION: PLANNING_RESEARCH_MANIFEST,
    PLANNING_GROUNDED_VERSION: PLANNING_GROUNDED_MANIFEST,
    PLANNING_V5_VERSION: "agent.adaptive-skills.v5.yaml",
    PLANNING_V6_VERSION: "agent.adaptive-skills.v6.yaml",
    PLANNING_V7_VERSION: "agent.adaptive-skills.v7.yaml",
    PLANNING_LIVE_VERSION: "agent.adaptive-skills.v8.yaml",
}
NATIVE_RETRIEVE_VERSION = "1.2.0"
RETRIEVE_EVIDENCE_TOOL = "retrieve_evidence@1"


def specialist_retrieve_version(planning_version: str) -> str:
    if planning_version in (
        PLANNING_V5_VERSION,
        PLANNING_V6_VERSION,
        PLANNING_V7_VERSION,
        PLANNING_LIVE_VERSION,
    ):
        return RETRIEVE_LIVE_VERSION
    if planning_version == PLANNING_GROUNDED_VERSION:
        return NATIVE_RETRIEVE_VERSION
    return "1.0.0"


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
    tool_calls_used: int = Field(default=0, ge=0, le=4, strict=True)
    model_attempts_used: int = Field(default=0, ge=0, le=3, strict=True)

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


class PlanningResearchEvidence(RetrievalContract):
    """Verified findings and immutable source bindings for a queued plan."""

    run_id: UUID
    sources: tuple[SourceBinding, ...] = Field(min_length=1, max_length=3)
    summary: GroundedSummary

    @model_validator(mode="after")
    def require_bound_claims(self) -> Self:
        bound = {source.evidence_id for source in self.sources}
        cited = {source_id for claim in self.summary.claims for source_id in claim.evidence_ids}
        if len(bound) != len(self.sources) or not cited or bound != cited:
            raise ValueError("RETRIEVAL_SOURCE_BINDING_INVALID")
        return self

    @staticmethod
    def reference(evidence_id: UUID) -> str:
        return f"web:{evidence_id}"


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


def specialist_loop_limits(version: str = NATIVE_RETRIEVE_VERSION) -> RetrieveLimits:
    return RetrieveLimits(
        max_queries=2,
        max_page_reads=1,
        results_per_query=5,
        max_provider_requests=3,
        max_sources=3,
        max_evidence_tokens=2400,
        max_model_attempts=3,
        max_input_tokens=24000,
        max_output_tokens=3000,
        max_output_tokens_per_attempt=1000,
        max_tool_calls=4,
        max_iterations=12,
        timeout_seconds=RETRIEVE_LIVE_TIMEOUT_SECONDS if version == RETRIEVE_LIVE_VERSION else 35,
    )


def specialist_evidence_budget(version: str = "1.0.0") -> AgentBudget:
    if version in RETRIEVE_TOOL_LOOP_MANIFESTS:
        limits = specialist_loop_limits(version)
        return AgentBudget.model_validate(limits.model_dump(include=set(AgentBudget.model_fields)))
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
